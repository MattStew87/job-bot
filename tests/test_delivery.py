import base64
from email import policy
from email.parser import BytesParser

import pytest
from factory import configured
from test_outreach import approved, drafts, permit

from jobbot import delivery, gmail, inbox, outreach
from jobbot.commands import dispatch
from jobbot.db import Problem, Store, now, one, save_setting

ACCOUNT = "owner@example.test"


def activate(store, channel="email"):
    with store.tx() as db:
        save_setting(db, "permissions", {"outreach": True, "channels": [channel]})
        save_setting(db, "mailbox", ACCOUNT)


def test_sends_approved_revision_once_only_via_injected_transport_then_links_reply(store):
    doc = configured(store, active=False)
    first, second = drafts(store)
    first = outreach.edit_outreach(
        store, first["id"], first["digest"], first["body"], document_ids=[doc]
    )
    first = approved(store, first)
    accepted = []

    def request(method, path, *, json):
        mime = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(json["raw"]))
        assert method == "POST" and path.endswith("/messages/send")
        accepted.append((mime, json))
        return {"id": f"proof{len(accepted)}", "threadId": "t0001"}

    client = gmail.GmailClient(request, mailbox=ACCOUNT, scope=gmail.SEND_SCOPE)
    assert not delivery.pending_email(store)
    with pytest.raises(Problem):
        delivery.deliver_email(store, first["id"], client=client)
    assert not accepted
    activate(store)
    assert not delivery.get_approved_outreach(store)

    assert delivery.pending_email(store) == first["id"]
    assert delivery.deliver_email(store, first["id"], client=client)["state"] == "sent"
    mime = accepted[0][0]
    assert str(mime["To"]) == first["recipient"]
    assert str(mime["Subject"]) == first["subject"]
    assert mime.get_body().get_content().splitlines() == first["body"].splitlines()
    assert next(mime.iter_attachments()).get_filename() == "Resume.pdf"
    assert str(mime["Message-ID"]).endswith("@example.test>")
    store = Store(store.root)
    assert not delivery.pending_email(store)
    for draft in [first, second]:
        with pytest.raises(Problem):
            delivery.deliver_email(store, draft["id"], client=client)
    assert len(accepted) == 1
    reply = {
        "id": "reply1",
        "sender_verified": True,
        "received_at": now() + 1,
        "sender": first["recipient"],
        "recipient": ACCOUNT,
        "subject": "Re: Your question",
        "body": "Try Friday at noon.",
        "thread_id": "t0001",
        "in_reply_to": str(mime["Message-ID"]),
    }
    with store.tx() as db:
        for changes in [
            {"recipient": "wrong@example.test"},
            {"sender_verified": False},
            {"sender": second["recipient"]},
        ]:
            assert not inbox.ingest(db, reply | changes)
        assert inbox.ingest(db, reply)
        assert not inbox.ingest(db, reply)
        row = one(db, "SELECT * FROM mail_messages WHERE id='reply1'")
        assert (
            row["category"] == "networking"
            and not row["job_id"]
            and row["conversation_id"] == first["conversation_id"]
        )
    followup = outreach.prepare_followup(store, first["conversation_id"], "Would Friday at noon work?")
    assert not delivery.pending_email(store)
    approved(store, followup)
    delivery.deliver_email(store, followup["id"], client=client)
    second_mime, envelope = accepted[1]
    assert envelope["threadId"] == "t0001" and second_mime["In-Reply-To"] == mime["Message-ID"]


@pytest.mark.parametrize("uncertain", [True, False])
def test_timeout_or_rejection_never_retries_outbound(store, uncertain):
    first = approved(store, drafts(store)[0])
    activate(store)

    def request(*args, **kwargs):
        raise gmail.GmailError("Error", status=504 if uncertain else 400, delivery_uncertain=uncertain)

    client = gmail.GmailClient(request, mailbox=ACCOUNT, scope=gmail.SEND_SCOPE)
    result = delivery.deliver_email(store, first["id"], client=client)
    assert result["state"] == ("uncertain" if uncertain else "review")
    store = Store(store.root)
    assert not delivery.pending_email(store)
    with pytest.raises(Problem):
        delivery.deliver_email(store, first["id"], client=client)
    if uncertain:
        with pytest.raises(Problem):
            dispatch(store, "resolve_outreach", {})
        with pytest.raises(Problem):
            delivery.resolve_outreach(store, result["attempt_id"], "not_sent", "", False)
        assert (
            delivery.resolve_outreach(
                store, result["attempt_id"], "not_sent", "Provider confirmed permanent rejection.", True
            )["state"]
            == "review"
        )
    assert not delivery.pending_email(store)


def test_linkedin_requires_specific_channel_reservation_recipient_and_positive_evidence(store):
    first, _ = drafts(store)
    route = first["routes"][1]
    draft = approved(
        store,
        outreach.edit_outreach(
            store,
            first["id"],
            first["digest"],
            "Hi, could we chat about data quality?",
            subject="",
            channel=route["channel"],
            recipient=route["recipient"],
        ),
    )
    permit(store)
    assert not delivery.get_approved_outreach(store)
    activate(store, "linkedin")
    (item,) = delivery.get_approved_outreach(store)
    assert item["id"] == draft["id"] and "body" not in item
    with pytest.raises(Problem):
        delivery.begin_outreach(
            store, item["id"], "https://www.linkedin.com/in/example-unknown", item["action"]
        )
    result = delivery.begin_outreach(store, item["id"], item["recipient"], item["action"])
    assert result["body"] == draft["body"]
    store = Store(store.root)
    assert not delivery.get_approved_outreach(store)
    with pytest.raises(Problem):
        delivery.begin_outreach(store, item["id"], item["recipient"], item["action"])
    with pytest.raises(Problem):
        delivery.record_outreach_result(store, result["attempt_id"], "invalid", "proof-001")
    proof = delivery.record_outreach_result(store, result["attempt_id"], result["token"], "proof-001")
    assert proof["state"] == "sent"
    assert not delivery.get_approved_outreach(store)


def test_worker_skips_unauthorized_drafts_and_pauses_on_sender_auth_loss(store, monkeypatch):
    from jobbot.worker import Worker

    first, second = drafts(store)
    approved(store, first)
    approved(store, second)
    calls = []

    def unavailable(store, scope):
        calls.append(scope)
        raise gmail.GmailError("Authorization lost.", status=401)

    monkeypatch.setattr(inbox, "connect", unavailable)
    worker = Worker(store)
    try:
        worker.tick()
        assert not calls and worker.sending is None
        activate(store)
        worker.tick()
        worker.sending.result(timeout=5)
        worker.tick()
        assert calls == [gmail.SEND_SCOPE]
        with store.tx(write=False) as db:
            assert not one(db, "SELECT 1 FROM outreach_attempts")
            assert one(db, "SELECT count(*) FROM outreach_drafts WHERE state='approved'")[0] == 2
    finally:
        worker.stop()


def test_withdrawing_and_restoring_a_document_does_not_revive_an_approval(store):
    from jobbot.config import approve_document

    doc = configured(store, active=False)
    first = drafts(store)[0]
    first = approved(
        store,
        outreach.edit_outreach(store, first["id"], first["digest"], first["body"], document_ids=[doc]),
    )
    activate(store)
    assert delivery.pending_email(store)
    approve_document(store, doc, False)
    approve_document(store, doc, True)
    assert not delivery.pending_email(store)
    with pytest.raises(Problem, match="changed"):
        approved(store, first)
