import pytest
from factory import configured
from test_delivery import ACCOUNT, activate
from test_inbox import Mailbox, letter, uncertain
from test_network import candidate, query
from test_outreach import approved, consume, drafts, reserve

from jobbot import applications, delivery, inbox, network, outreach
from jobbot.db import Problem, Store, now


@pytest.mark.parametrize(
    "text",
    [
        "We have not received your application.",
        "Your application has not been submitted.",
        "We are unable to offer you the position.",
        "We can't offer you the role.",
        "Thank you for applying. Your application is incomplete.",
        "Your job offer has been withdrawn.",
        "The interview invitation was cancelled.",
        "We never received your application.",
        "Your application wasn't successfully submitted.",
    ],
)
def test_negative_updates_do_not_prove_receipt_or_offer(store, text):
    configured(store)
    job = uncertain(store)
    message = letter(1, "Application update", text + " Requisition: 347")
    assert inbox.sync_once(store, client=Mailbox([([message], "41")]))["state"] == "ok"
    assert applications.inspect_application(store, job)["stage"] == "awaiting_confirmation"
    assert inbox.list_mail(store, review=True)[0]["job_id"] is None


@pytest.mark.parametrize("role", ["application for Product Manager", "application (Req ID: 348)"])
def test_different_role_in_same_thread_does_not_reject_an_existing_application(store, role):
    configured(store)
    job = uncertain(store)
    message = letter(2, "Re: Application", f"We have decided not to proceed with your {role}.")
    assert inbox.sync_once(store, client=Mailbox([([letter(1), message], "42")]))["state"] == "ok"
    assert applications.inspect_application(store, job)["stage"] == "applied"
    assert inbox.list_mail(store, review=True)[0]["id"] == "m2"


def conversation_with_followup(store):
    draft = approved(store, drafts(store)[0])
    activate(store)
    sent = consume(store, reserve(store, draft))
    outreach.reconcile_outreach_delivery(
        store,
        sent["attempt_id"],
        {
            "message_id": "sent1",
            "internet_message_id": "<sent1@example.test>",
            "thread_id": "t1",
            "payload_digest": sent["payload_digest"],
        },
    )
    first = {
        "id": "incoming1",
        "sender": draft["recipient"],
        "recipient": ACCOUNT,
        "sender_verified": True,
        "received_at": now() + 1,
        "thread_id": "t1",
        "subject": "Re: A question",
        "body": "Try Friday at noon.",
        "internet_message_id": "<incoming1@example.com>",
        "in_reply_to": "<sent1@example.test>",
    }
    with store.tx() as db:
        assert inbox.ingest(db, first)
    followup = approved(store, outreach.prepare_followup(store, draft["conversation_id"]))
    assert delivery.pending_email(store) == followup["id"]
    return first, followup


def test_reply_to_earlier_inbound_message_blocks_pending_and_future_followup(store):
    first, followup = conversation_with_followup(store)
    reserved = reserve(store, followup)
    next_reply = {
        **first,
        "id": "incoming2",
        "received_at": now() + 2,
        "body": "Correction, please don't contact me again.",
        "in_reply_to": first["internet_message_id"],
        "internet_message_id": "<incoming2@example.com>",
    }
    with store.tx() as db:
        assert inbox.ingest(db, next_reply)
    store = Store(store.root)
    with pytest.raises(Problem):
        consume(store, reserved)
    with pytest.raises(Problem):
        approved(store, followup)
    with pytest.raises(Problem, match="no further outreach"):
        outreach.prepare_followup(store, followup["conversation_id"])
    assert delivery.pending_email(store) is None
    (conversation,) = outreach.get_networking_conversations(store, followup["conversation_id"])
    assert len(conversation["replies"]) == 2
    assert conversation["opted_out"]


def test_uncertain_delivery_does_not_reopen_after_a_separate_opt_out(store):
    first, followup = conversation_with_followup(store)
    attempt = reserve(store, followup)
    consume(store, attempt)
    with store.tx() as db:
        assert inbox.ingest(
            db,
            {
                **first,
                "id": "stop",
                "thread_id": "different",
                "in_reply_to": None,
                "body": "Please remove me from your contact list.",
            },
        )
    assert inbox.list_mail(store, review=True)[0]["id"] == "stop"
    result = outreach.record_outreach_nondelivery(
        store, attempt["attempt_id"], attempt["token"], "Provider rejected this attempt."
    )
    assert result["state"] == "declined"
    with pytest.raises(Problem):
        approved(store, result)


def test_ambiguous_reference_goes_to_review_and_only_direct_verified_opt_out_blocks(store):
    first, followup = conversation_with_followup(store)
    message = {**first, "id": "second", "in_reply_to": "<unknown@example.test>"}
    with store.tx() as db:
        assert not inbox.ingest(db, {**message, "sender_verified": False, "body": "Do not contact me."})
    assert delivery.pending_email(store) == followup["id"]
    with store.tx() as db:
        assert inbox.ingest(db, {**message, "body": "Friday works.\n> Do not contact me."})
    assert delivery.pending_email(store) is None
    assert inbox.list_mail(store, review=True)[0]["id"] == "second"
    reviewed = outreach.prepare_followup(store, followup["conversation_id"])
    assert reviewed["state"] == "review"
    assert reviewed["digest"] != followup["digest"]
    assert approved(store, reviewed)["approval_valid"]


@pytest.mark.parametrize(
    ("recipient", "observation"),
    [
        ("neil@example.com", "Email o'neil@example.com"),
        ("jobs@example.com", "Email jobs@example.com"),
        ("no-reply+team@example.com", "Email no-reply+team@example.com"),
    ],
)
def test_manual_route_requires_exact_individual_email(store, recipient, observation):
    person = candidate(1)
    person["routes"][0].update(recipient=recipient, observation=observation)
    search = network.start_networking_search(store, target=1)
    assert query(store, search, [person])["ready"] == 0


def test_full_individual_email_preserves_punctuation(store):
    person = candidate(1)
    address = "o'neil@example.com"
    person["routes"][0].update(recipient=address, observation=f"Email {address}.")
    search = network.start_networking_search(store, target=1)
    assert query(store, search, [person])["ready"] == 1
    assert outreach.get_outreach_review(store)[0]["recipient"] == address
