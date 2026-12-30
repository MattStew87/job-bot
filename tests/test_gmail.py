import base64
import json
import logging
from collections import deque
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from types import SimpleNamespace

import pytest
import requests
from google_auth_oauthlib.flow import WSGITimeoutError

from jobbot import gmail

ACCOUNT = "candidate@example.test"
ME = "/gmail/v1/users/me"


def _body(text, mime_type="text/plain"):
    return {
        "mimeType": mime_type,
        "body": {"data": base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")},
    }


def _message(message_id, *, subject="Application received", body="Thank you for applying.", labels=None):
    payload = {
        **_body(body),
        "headers": [
            {"name": "Delivered-To", "value": ACCOUNT},
            {
                "name": "Received",
                "value": "from outbound.example.com by mx.google.com with ESMTPS; date",
            },
            {"name": "Received-SPF", "value": "pass"},
            {
                "name": "Authentication-Results",
                "value": "mx.google.com; dmarc=pass (p=REJECT) header.from=example.com",
            },
            {"name": "From", "value": "Recruitment <jobs@example.com>"},
            {"name": "To", "value": ACCOUNT},
            {"name": "Subject", "value": subject},
            {"name": "Message-ID", "value": "<message@example.com>"},
        ],
    }
    return {
        "id": message_id,
        "threadId": "thread-1",
        "internalDate": "102000",
        "labelIds": labels if labels is not None else ["INBOX"],
        "payload": payload,
    }


class FakeAPI:
    def __init__(self, *responses):
        self.responses = deque(responses)

    def __call__(self, method, path, *, params=None, json=None):
        assert method == "GET"
        expected_path, expected_params, result = self.responses.popleft()
        assert path == ME + expected_path
        assert (params or {}) == expected_params
        if isinstance(result, Exception):
            raise result
        return result


def _entry(*ids, checkpoint, token=None):
    response = {
        "historyId": checkpoint,
        "history": [{"messagesAdded": [{"message": {"id": message_id}} for message_id in ids]}],
    }
    if token:
        response["nextPageToken"] = token
    return response


def _profile(checkpoint="100"):
    return ("/profile", {}, {"emailAddress": ACCOUNT, "historyId": checkpoint})


def _get(message_id, **options):
    return ("/messages/" + message_id, {"format": "full"}, _message(message_id, **options))


def test_board_parent_authentication_only_counts_for_alert_labels(monkeypatch):
    monkeypatch.setattr(gmail, "_ALERT_PARENTS", {"notifications.example.test": "example.test"})
    raw = _message("abc", subject="Job alert", body="View more jobs")
    headers = {h["name"]: h for h in raw["payload"]["headers"]}
    headers["From"]["value"] = "jobs@notifications.example.test"
    headers["Received"]["value"] = "from example.test by mx.google.com with UTF8SMTPS id 1"
    result = headers["Authentication-Results"]
    result["value"] = "mx.google.com; dmarc=pass header.from=example.test"
    msg = gmail.parse_message(raw)
    assert not msg["sender_verified"] and msg["alert_verified"]
    result["value"] += ".invalid"
    assert not gmail.parse_message(raw).get("alert_verified")
    result["value"] = "mx.google.com; dmarc=fail header.from=example.test"
    assert not gmail.parse_message(raw).get("alert_verified")


def test_quoted_spf_mailbox_does_not_hide_board_dmarc(monkeypatch):
    monkeypatch.setattr(gmail, "_ALERT_PARENTS", {"hi.example.test": "example.test"})
    raw = _message("abc", subject="Job alert", body="View more jobs")
    headers = {h["name"]: h for h in raw["payload"]["headers"]}
    headers["From"]["value"] = "jobs@hi.example.test"
    result = headers["Authentication-Results"]
    result["value"] = (
        'mx.google.com; spf=pass smtp.mailfrom="bounce+team=123==@mailer.example.test"; '
        "dmarc=pass (p=REJECT) header.from=example.test"
    )
    parsed = gmail.parse_message(raw)
    assert not parsed["sender_verified"] and parsed.get("alert_verified")
    for invalid in (
        result["value"].replace("dmarc=pass", "dmarc=fail"),
        result["value"].replace("bounce+team", "junk; dmarc=pass header.from=example.test"),
        result["value"].replace("smtp.mailfrom", "unknown"),
        result["value"] + "; dmarc=fail header.from=example.test",
    ):
        result["value"] = invalid
        assert not gmail.parse_message(raw).get("alert_verified")


def test_recent_alert_lookup_is_scoped_and_read_only():
    transport = FakeAPI(
        _profile(),
        (
            "/messages",
            {
                "q": "after:100 in:inbox {from:linkedin.com from:wellfound.com from:indeed.com "
                'from:joinhandshake.com subject:"job alert" subject:"new jobs" subject:"recommended jobs"}',
                "maxResults": 50,
                "includeSpamTrash": False,
            },
            {"messages": [{"id": "abc"}, {"id": "abc"}, {"id": "archived"}]},
        ),
        ("/labels", {}, {"labels": [{"type": "user", "name": "Job Alerts", "id": "Label_55"}]}),
        _get("abc", subject="Job alert for data engineers", labels=["INBOX", "Label_55"]),
        _get("archived", labels=["UNREAD"]),
    )
    [message] = gmail.GmailClient(transport, ACCOUNT).recent_alert_candidates(100, "Job alerts")
    assert message["alert_labeled"] is True
    assert message["id"] == "abc" and not transport.responses


def test_full_scan_and_partial_history_resume_without_discarding_new_mail():
    transport = FakeAPI(
        _profile(),
        (
            "/messages",
            {"maxResults": 50, "includeSpamTrash": False},
            {
                "messages": [{"id": "old-1"}],
                "nextPageToken": "full-page",
            },
        ),
        _get("old-1"),
        (
            "/messages",
            {"maxResults": 50, "includeSpamTrash": False, "pageToken": "full-page"},
            {
                "messages": [{"id": "old-2"}],
            },
        ),
        _get("old-2"),
        (
            "/history",
            {"maxResults": 50, "startHistoryId": "100"},
            _entry("new-1", checkpoint="125", token="changes"),
        ),
        _get("new-1"),
        (
            "/history",
            {"maxResults": 50, "startHistoryId": "100", "pageToken": "changes"},
            _entry("new-2", "new-2", checkpoint="130"),
        ),
        _get("new-2"),
    )
    client = gmail.GmailClient(transport, mailbox=ACCOUNT)
    yielded = []
    cursor = None
    for _ in range(4):
        stream = client.sync(cursor)
        messages, cursor = next(stream)
        stream.close()
        cursor = json.loads(json.dumps(cursor))
        yielded.extend(message["id"] for message in messages)
    assert yielded == ["old-1", "old-2", "new-1", "new-2"]
    assert cursor == {"phase": "history", "history_id": "130", "page_token": None, "mailbox": ACCOUNT}
    assert not transport.responses


def test_expired_history_runs_new_full_scan_and_keeps_only_incoming():
    missing = gmail.GmailError("Missing", status=404)
    transport = FakeAPI(
        ("/history", {"maxResults": 50, "startHistoryId": "99"}, missing),
        _profile("150"),
        (
            "/messages",
            {"maxResults": 50, "includeSpamTrash": False},
            {
                "messages": [{"id": "restored"}, {"id": "sent"}, {"id": "gone"}],
            },
        ),
        _get("restored"),
        _get("sent", labels=["SENT", "INBOX"]),
        ("/messages/gone", {"format": "full"}, missing),
        ("/history", {"maxResults": 50, "startHistoryId": "150"}, _entry(checkpoint="151")),
    )
    client = gmail.GmailClient(transport, mailbox=ACCOUNT)
    pages = list(client.sync({"phase": "history", "history_id": "99", "mailbox": ACCOUNT}))
    assert [[m["id"] for m in messages] for messages, _ in pages] == [["restored"], []]
    assert pages[-1][1]["history_id"] == "151"


def test_failed_message_fetch_leaves_page_uncommitted():
    original = {"phase": "history", "history_id": "100", "mailbox": ACCOUNT, "page_token": None}
    page = (
        "/history",
        {"maxResults": 50, "startHistoryId": "100"},
        _entry("new-1", "new-2", checkpoint="105"),
    )
    transport = FakeAPI(
        page,
        _get("new-1"),
        ("/messages/new-2", {"format": "full"}, gmail.GmailError("Unavailable", status=503)),
        page,
        _get("new-1"),
        _get("new-2"),
    )
    client = gmail.GmailClient(transport, mailbox=ACCOUNT)
    with pytest.raises(gmail.GmailError) as error:
        next(client.sync(original))
    assert error.value.status == 503
    assert original["history_id"] == "100"
    messages, state = next(client.sync(original))
    assert [m["id"] for m in messages] == ["new-1", "new-2"]
    assert state["history_id"] == "105"


def test_verification_body_and_code_never_return_from_persistence_api():
    verification = {
        "subject": "Verify your email for Example Labs",
        "body": "Please enter this verification code: 123456",
    }
    transport = FakeAPI(_get("verification", **verification), _get("verification", **verification))
    client = gmail.GmailClient(transport, mailbox=ACCOUNT)
    message = client.get_message("verification")
    assert message["verification"] and message["sender_verified"]
    assert message["body"] == ""
    assert "123456" not in json.dumps(message)
    assert (
        client.verification_code(
            "verification",
            issuer="jobs@example.com",
            recipient=ACCOUNT,
            employer="Example Labs",
            attempted_at=100,
            now=120,
        )
        == "123456"
    )


@pytest.mark.parametrize("protocol", ["UTF8SMTPS", "SMTPS"])
def test_utf8_transport_and_quoted_signature_do_not_hide_aligned_gmail_results(protocol):
    message = _message("mail-1")
    headers = message["payload"]["headers"]
    headers[1]["value"] = f"from example.com by mx.google.com with {protocol} id 1"
    headers[3]["value"] = (
        'mx.google.com; dkim=pass header.b="m+Ab/cD1"; dmarc=pass header.from=example.com'
    )
    assert gmail.parse_message(message)["sender_verified"] is True
    for bad in [
        'dkim=pass header.b="x; dmarc=pass header.from=example.com;"',
        'dkim=pass header.b="x"; dmarc=fail header.from=example.com',
        'dkim=pass header.b="x"; dmarc=pass header.from=example.com.invalid',
        'dkim=pass header.b="x"; dmarc=pass header.from=example.com; dmarc=fail',
    ]:
        headers[3]["value"] = "mx.google.com; " + bad
        assert gmail.parse_message(message)["sender_verified"] is False


def test_sender_authentication_fails_closed_on_unaligned_or_injected_header():
    message = _message("mail-1")
    headers = message["payload"]["headers"]
    assert gmail.parse_message(message)["sender_verified"] is True
    headers[3]["value"] = "mx.google.com; dmarc=pass header.from=another.test"
    assert gmail.parse_message(message)["sender_verified"] is False
    headers[3]["value"] = (
        "mx.google.com; dmarc=fail (dmarc=pass header.from=example.com) header.from=example.com"
    )
    assert gmail.parse_message(message)["sender_verified"] is False
    headers[3]["value"] = "mx.google.com; dmarc=pass header.from=example.com"
    headers[1]["value"] = "from outbound.example.com by mx.google.com.untrusted.test with ESMTPS"
    assert gmail.parse_message(message)["sender_verified"] is False


def test_mime_alternatives_ignore_attachments_and_extract_clean_posting_links():
    message = _message("mail-1", subject="New jobs for you")
    payload = message["payload"]
    payload.update(
        {
            "mimeType": "multipart/mixed",
            "parts": [
                {
                    "mimeType": "multipart/alternative",
                    "parts": [
                        _body("Visit our careers page."),
                        _body(
                            '<a href="https://example.com/jobs/test?tracking=abc">Engineer</a>'
                            "<script>private text</script>",
                            "text/html",
                        ),
                    ],
                },
                {**_body("Sensitive attachment body"), "filename": "attachment.txt"},
            ],
        }
    )
    normalized = gmail.parse_message(message)
    assert normalized["body"] == "Visit our careers page."
    assert normalized["links"] == ["https://example.com/jobs/test"]
    assert normalized["received_at"] == 102


def test_send_writes_one_approved_mime_message_and_returns_acceptance_ids():
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs["json"]))
        return {"id": "mail-2", "threadId": "thread-2"}

    client = gmail.GmailClient(request, mailbox=ACCOUNT, scope=gmail.SEND_SCOPE)
    evidence = client.send(
        recipient="recruiter@example.com",
        subject="Re: Interview",
        body="Thanks for your time.",
        thread_id="thread-2",
        in_reply_to="<original@example.com>",
        references="<earlier@example.com>",
        attachments=[("sample.pdf", b"%PDF-1.6\n%%EOF")],
    )
    assert evidence == {"id": "mail-2", "thread_id": "thread-2"}
    method, path, resource = calls[0]
    assert len(calls) == 1 and method == "POST" and path == ME + "/messages/send"
    assert resource["threadId"] == "thread-2"
    mime = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(resource["raw"]))
    assert mime["To"] == "recruiter@example.com"
    assert mime["From"] == ACCOUNT
    assert mime["Subject"] == "Re: Interview"
    assert mime["In-Reply-To"] == "<original@example.com>"
    assert mime["References"] == "<earlier@example.com> <original@example.com>"
    assert mime["Bcc"] is None
    assert mime.get_body().get_content().strip() == "Thanks for your time."
    (attachment,) = mime.iter_attachments()
    assert attachment.get_filename() == "sample.pdf"
    assert attachment.get_payload(decode=True) == b"%PDF-1.6\n%%EOF"


def test_send_scope_recipient_and_delivery_evidence_are_enforced():
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path))
        return {}

    kwargs = dict(recipient="recruiter@example.com", subject="Hello", body="Question.")
    with pytest.raises(gmail.GmailError):
        gmail.GmailClient(request).send(**kwargs)
    client = gmail.GmailClient(request, scope=gmail.SEND_SCOPE)
    with pytest.raises(ValueError):
        client.send(**(kwargs | {"recipient": "recruiter@example.com\r\nBcc: other@example.com"}))
    with pytest.raises(ValueError):
        client.send(**kwargs, thread_id="thread-1")
    assert calls == []
    with pytest.raises(gmail.GmailError) as error:
        client.send(**kwargs)
    assert error.value.delivery_uncertain
    assert calls == [("POST", ME + "/messages/send")]


def _credentials(scope):
    return {
        "token": "synthetic-access",
        "refresh_token": "fixture",
        "client_id": "synthetic-client",
        "client_secret": "fixture",
        "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": [scope, "openid", "https://www.googleapis.com/auth/userinfo.email"],
        "mailbox": ACCOUNT,
        "expiry": (datetime.now(UTC) + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
    }


def test_sender_setup_reuses_only_the_desktop_client_for_new_consent(store, monkeypatch):
    from jobbot import __main__ as cli
    from jobbot import inbox, vault

    args = cli.parser().parse_args(["--home", str(store.root), "connect-gmail", "send"])
    monkeypatch.setattr(vault, "get", lambda root, name: _credentials(gmail.READ_SCOPE))

    def consent(target, client, scope):
        assert target.root == store.root
        assert scope == gmail.SEND_SCOPE
        assert client["installed"] == {
            "client_id": "synthetic-client",
            "client_secret": "fixture",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
        return "new-consent"

    monkeypatch.setattr(inbox, "authorize", consent)
    assert cli.run(args) == "new-consent"
    monkeypatch.setattr(vault, "get", lambda root, name: None)
    with pytest.raises(cli.Problem, match="desktop OAuth"):
        cli.run(args)


@pytest.mark.parametrize(
    ("reason", "status"),
    [("rateLimitExceeded", 429), ("userRateLimitExceeded", 429), ("insufficientPermissions", 403)],
)
def test_read_quota_exhaustion_is_retryable_without_renewing_consent(monkeypatch, reason, status):
    response = SimpleNamespace(status_code=403, json=lambda: {"error": {"errors": [{"reason": reason}]}})
    monkeypatch.setattr(gmail.requests, "request", lambda *args, **kwargs: response)
    client = gmail.connect(gmail.READ_SCOPE, lambda: _credentials(gmail.READ_SCOPE), lambda _: None)
    with pytest.raises(gmail.GmailError) as error:
        next(client.sync())
    assert error.value.status == status


def test_connected_send_timeout_cannot_retry_or_expose_transport_details(monkeypatch):
    calls = []

    def request(*args, **kwargs):
        calls.append((args, kwargs))
        raise requests.Timeout("synthetic-access")

    monkeypatch.setattr(gmail.requests, "request", request)
    client = gmail.connect(gmail.SEND_SCOPE, lambda: _credentials(gmail.SEND_SCOPE), lambda _: None)
    with pytest.raises(gmail.GmailError) as error:
        client.send(recipient="recruiter@example.com", subject="Hello", body="Question.")
    assert error.value.delivery_uncertain and error.value.status == 504
    assert "synthetic-access" not in str(error.value)
    assert len(calls) == 1 and calls[0][1]["allow_redirects"] is False


def test_stored_authorization_scope_and_account_must_match():
    with pytest.raises(gmail.GmailError, match="permission"):
        gmail.connect(gmail.READ_SCOPE, lambda: _credentials(gmail.SEND_SCOPE), lambda _: None)
    with pytest.raises(gmail.GmailError, match="account"):
        gmail.connect(
            gmail.READ_SCOPE,
            lambda: _credentials(gmail.READ_SCOPE),
            lambda _: None,
            mailbox="other@example.test",
        )


def test_desktop_authorization_keeps_callback_and_token_logs_private(monkeypatch, caplog):
    def run_local_server(self, **options):
        logging.getLogger("google_auth_oauthlib.flow").info("synthetic-code")
        logging.getLogger("requests_oauthlib.oauth2_session").debug("synthetic-token")

    monkeypatch.setattr(gmail.InstalledAppFlow, "run_local_server", run_local_server)
    with caplog.at_level(logging.DEBUG):
        flow = object.__new__(gmail._DesktopFlow)
        flow.run_local_server()
        logging.getLogger("google_auth_oauthlib.flow").info("Filter removed")
    assert caplog.messages == ["Filter removed"]


def test_desktop_authorization_binds_scope_nonce_and_verified_account(monkeypatch):
    config = {
        "installed": {
            "client_id": "synthetic-client",
            "client_secret": "fixture",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    flow_options = {}

    def run_local_server(**options):
        flow_options.update(options)
        return SimpleNamespace(
            granted_scopes=_credentials(gmail.READ_SCOPE)["scopes"],
            refresh_token="fixture",
            id_token="synthetic-id-token",
            to_json=lambda strip: json.dumps(_credentials(gmail.READ_SCOPE)),
        )

    def from_client_config(received_config, *, scopes, autogenerate_code_verifier):
        assert received_config == config
        assert autogenerate_code_verifier is True and gmail.SEND_SCOPE not in scopes
        return SimpleNamespace(run_local_server=run_local_server)

    monkeypatch.setattr(gmail._DesktopFlow, "from_client_config", from_client_config)
    monkeypatch.setattr(
        gmail.id_token,
        "verify_oauth2_token",
        lambda *_: {
            "email": ACCOUNT,
            "email_verified": True,
            "nonce": flow_options["nonce"],
        },
    )
    saved = []
    assert gmail.authorize(config, gmail.READ_SCOPE, saved.append, mailbox=ACCOUNT) == ACCOUNT
    assert flow_options["host"] == "127.0.0.1" and flow_options["port"] == 0
    assert saved[0]["mailbox"] == ACCOUNT
    with pytest.raises(gmail.GmailError, match="does not match"):
        gmail.authorize(config, gmail.READ_SCOPE, saved.append, mailbox="other@example.test")
    assert len(saved) == 1

    def timeout(*args, **kwargs):
        return SimpleNamespace(
            run_local_server=lambda **options: (_ for _ in ()).throw(WSGITimeoutError())
        )

    monkeypatch.setattr(gmail._DesktopFlow, "from_client_config", timeout)
    with pytest.raises(gmail.GmailError, match="authorization could not complete"):
        gmail.authorize(config, gmail.READ_SCOPE, saved.append)
