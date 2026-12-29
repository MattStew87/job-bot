import pytest
from factory import configured
from test_delivery import ACCOUNT, activate
from test_inbox import Mailbox, letter, uncertain
from test_network import candidate, no_linkedin_profile, query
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
    followup = approved(
        store, outreach.prepare_followup(store, draft["conversation_id"], "Would Friday at noon work?")
    )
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
        outreach.prepare_followup(store, followup["conversation_id"], "Would Friday at noon work?")
    assert delivery.pending_email(store) is None
    (conversation,) = outreach.get_networking_conversations(store, followup["conversation_id"])
    assert len(conversation["replies"]) == 2
    assert conversation["opted_out"]
    with pytest.raises(Problem, match="no further outreach"):
        outreach.get_followup_context(store, followup["conversation_id"])


def test_followup_context_exposes_bounded_redacted_reply_text(store):
    first, followup = conversation_with_followup(store)
    with store.tx() as db:
        assert inbox.ingest(
            db,
            {
                **first,
                "id": "second-reply",
                "body": "Email me at alternate@example.test or see https://example.test/details. "
                + "Long note. " * 100,
                "received_at": first["received_at"] + 1,
                "internet_message_id": "<second-reply@example.test>",
                "in_reply_to": first["internet_message_id"],
            },
        )
    context = outreach.get_followup_context(store, followup["conversation_id"])
    assert context["truncated"] and context["replies"][-1]["truncated"]
    assert "Try Friday at noon." in context["replies"][0]["excerpt"]
    assert all(len(reply["excerpt"]) <= 600 for reply in context["replies"])
    assert "alternate@example.test" not in str(context)
    assert "https://example.test/details" not in str(context)
    assert "second-reply" not in str(context)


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
    reviewed = outreach.prepare_followup(
        store, followup["conversation_id"], "Would Friday at noon work?"
    )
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
    with pytest.raises(Problem, match="LinkedIn check"):
        query(store, search, [person])
    assert query(store, search, [no_linkedin_profile(person)])["ready"] == 0


def test_full_individual_email_preserves_punctuation(store):
    person = candidate(1)
    address = "o'neil@example.com"
    person["routes"][0].update(recipient=address, observation=f"Email {address}.")
    search = network.start_networking_search(store, target=1)
    assert query(store, search, [person])["ready"] == 1
    assert outreach.get_outreach_review(store)[0]["recipient"] == address


@pytest.mark.parametrize(
    "changes",
    [
        {"sender_verified": False},
        {"sender": "jobs@other.example"},
        {"recipient": "different@example.test"},
        {"subject": "Application received: Analyst (347)", "body": "Thank you for applying."},
        {"body": "We have not received your application. Requisition 347"},
        {"received_at": 12345},
        {
            "subject": "Application received: Software Engineer (REQ-471)",
            "body": "Thank you for applying. Requisition 347",
        },
    ],
)
def test_filing_a_message_never_manufactures_evidence(store, changes):
    from jobbot import outcomes

    configured(store)
    job = uncertain(store)
    message = letter(11, **changes)
    assert inbox.sync_once(store, client=Mailbox([([message], "20")]))["state"] == "ok"
    outcomes.link_message(store, "m11", job, "receipt")
    app = applications.inspect_application(store, job)
    assert app["stage"] == "awaiting_confirmation" and not app["proofs"]
    outcomes.link_message(store, "m11", None, "other")
    assert applications.inspect_application(store, job)["stage"] == "awaiting_confirmation"


def test_historical_receipt_correction_does_not_create_or_erase_an_attempt(store):
    from factory import queued

    from jobbot import outcomes

    configured(store)
    job = queued(store, 347, employer_domain="example.test")
    message = letter(1, received_at=12345)
    with store.tx() as db:
        assert inbox.ingest(db, message)
    outcomes.link_message(store, "m1", job, "receipt")
    outcomes.link_message(store, "m1", None, "other")
    app = applications.inspect_application(store, job)
    assert not app["proofs"] and app["attempt"] is None
    assert app["stage"] == "ready"


def test_recruiter_cannot_reassign_the_current_application_via_role_substring(store):
    from factory import posting

    from jobbot import jobs

    configured(store)
    old = uncertain(store)
    new = jobs.import_job(store, posting(348, title="Data Architect", employer_domain="example.test"))[
        "job_id"
    ]
    invite = letter(
        2, "Another opening: Data Architect", "Are you interested in a role? Requisition 348."
    )
    mixed = letter(3, "Re: Screening", "We have decided not to proceed with your application.")
    inbox.sync_once(store, client=Mailbox([([letter(1), invite, mixed], "33")]))
    links = {row["id"]: row["job_id"] for row in inbox.list_mail(store)}
    assert links == {"m1": old, "m2": new, "m3": None}
    assert applications.inspect_application(store, old)["stage"] == "applied"
    assert not applications.inspect_application(store, new)["applied_at"]


def test_reassigned_receipt_cannot_anchor_later_confirmation(store):
    from jobbot import outcomes

    configured(store)
    first, second = uncertain(store), uncertain(store, 348)
    with store.tx() as db:
        assert inbox.ingest(db, letter(1))
    outcomes.link_message(store, "m1", second, "receipt")
    with store.tx() as db:
        assert inbox.ingest(db, letter(2, body="We received your application."))
    for job in (first, second):
        assert applications.inspect_application(store, job)["stage"] == "awaiting_confirmation"


def test_verified_correspondence_about_a_queued_job_requires_review(store):
    from factory import queued

    from jobbot import outcomes

    configured(store)
    job = queued(store, employer_domain="example.test")
    with store.tx() as db:
        assert inbox.ingest(db, letter(1))
    [entry] = inbox.list_mail(store, review=True)
    assert entry["job_id"] == job and not entry["receipt_proven"]
    with pytest.raises(Problem, match="correspondence"):
        applications.claim_application(store, job, "worker")
    outcomes.link_message(store, "m1", None, "other")
    assert applications.claim_application(store, job, "worker")["subject"] == job
