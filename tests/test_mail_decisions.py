import pytest
from factory import configured
from test_correspondence import conversation_with_followup
from test_gmail import _body, _message
from test_inbox import ACCOUNT, Mailbox, letter, uncertain

from jobbot import applications, delivery, gmail, inbox, jobs, outcomes
from jobbot.db import Store, now


@pytest.fixture
def pending(store):
    configured(store)
    return uncertain(store)


def receive(store, *messages):
    assert inbox.sync_once(store, client=Mailbox([(messages, "42")]))["state"] == "ok"


def parsed(subject, body, mime="text/plain", *, to=ACCOUNT):
    raw = _message("m1", subject=subject)
    raw["internalDate"] = str(now() * 1000)
    raw["payload"].update(_body(body, mime))
    for header in raw["payload"]["headers"]:
        value = header["value"].replace("example.com", "example.test")
        header["value"] = to if header["name"] == "To" else value
    message = gmail.parse_message(raw, mailbox=ACCOUNT)
    assert message["sender_verified"]
    return message


def test_final_submission_instructions_are_not_receipts(store, pending):
    receive(
        store,
        parsed(
            "One last step",
            "Thank you for applying. To submit your application, click Submit. Requisition 347.",
        ),
    )
    app = applications.inspect_application(store, pending)
    assert not app["proofs"] and app["stage"] == "awaiting_confirmation"
    assert inbox.list_mail(store, review=True)


@pytest.mark.parametrize(
    "quote",
    [
        "<blockquote>Application received. Requisition 347.</blockquote>",
        '<div class="gmail_quote"><div>Earlier:</div>Application received. Requisition 347.</div>',
    ],
)
def test_html_quotation_cannot_prove_current_attempt(store, pending, quote):
    message = parsed("Re: Application", f"<p>Can you try again?</p>{quote}", "text/html")
    receive(store, message)
    assert not applications.inspect_application(store, pending)["proofs"]


def test_group_recipient_cannot_prove_individual_submission(store, pending):
    message = parsed("Application received", "Requisition 347.", to=f"{ACCOUNT}, colleague@example.test")
    receive(store, message)
    outcomes.link_message(store, message["id"], pending, "receipt")
    assert not applications.inspect_application(store, pending)["proofs"]


def test_decision_to_move_forward_with_others_is_not_a_receipt(store, pending):
    message = parsed(
        "Application update",
        "Thank you for applying. We have decided to move forward with other candidates. Requisition 347.",
    )
    receive(store, message)
    app = applications.inspect_application(store, pending)
    assert app["stage"] == "rejected" and not app["proofs"]


def test_different_position_in_a_reply_does_not_reject_original_role(store, pending):
    reply = letter(
        2,
        "Re: Application",
        "We will not be moving forward with your candidacy for the Analyst position.",
    )
    receive(store, letter(1), reply)
    assert applications.inspect_application(store, pending)["stage"] == "applied"
    assert [m["id"] for m in inbox.list_mail(store, review=True)] == ["m2"]


@pytest.mark.parametrize(
    ("subject", "text"),
    [
        ("Interview request", "Are you available for an interview next week?"),
        ("Interview invitation", "Please join the video meeting on Friday. Passcode: 847310"),
    ],
)
def test_interview_reaches_application_or_review_without_saving_passcode(store, pending, subject, text):
    receive(store, parsed(subject, f"Requisition 347. {text}"))
    with store.tx(write=False) as db:
        assert "847310" not in "\n".join(db.iterdump())
    assert applications.inspect_application(store, pending)["stage"] == "interview" or inbox.list_mail(
        store, review=True
    )


def test_next_round_invitation_surfaces_after_awaiting_outcome(store, pending):
    receive(store, letter(1), letter(2, "Interview invitation", "Please schedule an interview."))
    outcomes.set_interview(store, pending, "awaiting_outcome")
    receive(store, letter(3, "Re: Interview", "Please schedule a second interview."))
    with store.tx(write=False) as db:
        stage = jobs.application(db, pending)["interview_stage"]
    assert stage == "needs_scheduling" or inbox.list_mail(store, review=True)


def test_interview_in_networking_thread_stays_actionable(store, pending):
    first, followup = conversation_with_followup(store)
    reply = {
        **first,
        "id": "incoming2",
        "internet_message_id": "<incoming2@example.com>",
        "received_at": now() + 2,
        "body": "Please schedule an interview for Systems Engineer at Example Works. Requisition 347.",
    }
    with store.tx() as db:
        assert inbox.ingest(db, reply)
    assert delivery.pending_email(store) is None
    latest = inbox.list_mail(store)[0]
    assert latest["conversation_id"] == followup["conversation_id"]
    assert latest["review"] or applications.inspect_application(store, pending)["stage"] == "interview"
    outcomes.link_message(store, reply["id"], pending, "interview")
    assert applications.inspect_application(store, pending)["stage"] == "interview"
    outcomes.link_message(store, reply["id"], None, "other")
    assert applications.inspect_application(store, pending)["stage"] == "awaiting_confirmation"
    assert inbox.list_mail(store)[0]["conversation_id"] == followup["conversation_id"]


def test_verified_reply_all_opt_out_stops_pending_followup(store):
    first, _ = conversation_with_followup(store)
    raw = _message("incoming2", subject=first["subject"], body="Please do not contact me again.")
    raw.update(threadId=first["thread_id"], internalDate=str((now() + 2) * 1000))
    headers = raw["payload"]["headers"]
    fields = {
        "From": first["sender"],
        "To": f"{first['recipient']}, colleague@example.test",
        "Delivered-To": first["recipient"],
    }
    for header in headers:
        if header["name"] in fields:
            header["value"] = fields[header["name"]]
    headers.append({"name": "In-Reply-To", "value": first["internet_message_id"]})
    message = gmail.parse_message(raw, mailbox=first["recipient"])
    assert message["sender_verified"] and message["delivered_to"] == first["recipient"]
    with store.tx() as db:
        inbox.ingest(db, message)
    assert delivery.pending_email(store) is None


def test_initial_page_limit_does_not_mark_history_caught_up(store):
    history_reads = []

    def request(method, path, *, params):
        if path.endswith("/profile"):
            return {"emailAddress": ACCOUNT, "historyId": "10"}
        if path.endswith("/messages"):
            page = int(params.get("pageToken", 1))
            return {"nextPageToken": str(page + 1)} if page < 5 else {}
        assert path.endswith("/history")
        history_reads.append(params["startHistoryId"])
        return {"historyId": "13"}

    client = gmail.GmailClient(request, mailbox=ACCOUNT)
    first = inbox.sync_once(store, client=client)
    if not history_reads:
        assert first["state"] == "catching_up"
        assert inbox.inbox_status(store)["last_success"] is None
        assert inbox.sync_once(Store(store.root), client=client)["state"] == "ok"
    assert history_reads == ["10"]
