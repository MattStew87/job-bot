import pytest
from factory import configured, enable, queued
from test_contact_options import BIO, inspect, item
from test_delivery import ACCOUNT, activate
from test_inbox import letter, uncertain
from test_network import candidate, no_linkedin_profile, query
from test_outreach import approved

from jobbot import applications, delivery, gmail, inbox, jobs, network, outreach
from jobbot.db import Problem, Store


def sent_contact(store):
    person = candidate(1)
    person["routes"][0].update(recipient="lee@example.test", observation="Email lee@example.test")
    query(store, network.start_networking_search(store, target=1), [person])
    activate(store)
    (draft,) = outreach.get_outreach_review(store)
    approved(store, draft)
    client = gmail.GmailClient(
        lambda *a, **kw: {"id": "sent1", "threadId": "t1"}, mailbox=ACCOUNT, scope=gmail.SEND_SCOPE
    )
    delivery.deliver_email(store, draft["id"], client=client)
    return draft


def test_verified_late_receipt_inside_networking_reply_prevents_retry(store):
    configured(store)
    job = uncertain(store)
    applications.resolve_submission(store, job, "not_submitted", "Portal showed no record.", True)
    draft = sent_contact(store)
    enable(store)
    reply = letter(1, "Re: " + draft["subject"], sender=draft["recipient"], recipient=ACCOUNT)
    with store.tx() as db:
        assert inbox.ingest(db, reply)
    store = Store(store.root)
    assert outreach.get_networking_conversations(store)[0]["replies"][0]["id"] == reply["id"]
    assert applications.inspect_application(store, job)["stage"] == "applied"
    with pytest.raises(Problem):
        applications.claim_application(store, job, "retry")


def test_new_thread_from_contact_pauses_unanswered_reminder_for_review(store):
    draft = sent_contact(store)
    reminder = approved(
        store, outreach.prepare_followup(store, draft["conversation_id"], "Would Friday at noon work?")
    )
    reply = letter(
        1,
        "Re: " + draft["subject"],
        "Thanks for your note. Friday works.",
        sender=draft["recipient"],
        recipient=ACCOUNT,
        thread_id="newthread",
    )
    with store.tx() as db:
        assert not inbox.ingest(db, reply | {"subject": "Re: Another topic"})
    assert delivery.pending_email(store) == reminder["id"]
    with store.tx() as db:
        assert inbox.ingest(db, reply)
    assert delivery.pending_email(store) is None
    assert [m["id"] for m in inbox.list_mail(store, review=True)] == [reply["id"]]


def test_explicit_opt_out_with_signature_prevents_new_followup(store):
    draft = sent_contact(store)
    reply = letter(
        1,
        "Re: " + draft["subject"],
        "Please stop.\n\nLee",
        sender=draft["recipient"],
        recipient=ACCOUNT,
    )
    with store.tx() as db:
        assert inbox.ingest(db, reply)
    assert outreach.get_networking_conversations(store)[0]["opted_out"]


def test_skipping_held_opening_removes_its_unsent_pitch_from_dispatch(store):
    configured(store, referral_companies=["Example Works"])
    job = queued(store)
    (search,) = network.get_networking_targets(store)
    person = candidate(1)
    person["relationship"] = "team_member"
    person["evidence"][0].update(kind="company", excerpt="Systems team at Example Works.")
    query(store, search, [person])
    activate(store)
    (draft,) = outreach.get_outreach_review(store)
    approved(store, draft)
    assert delivery.pending_email(store) == draft["id"]
    jobs.skip_job(store, job)
    assert delivery.pending_email(store) is None
    with pytest.raises(Problem):
        outreach.reserve_outreach_dispatch(store, draft["id"], channel="email", recipient=ACCOUNT)


def test_different_requisition_at_same_employer_does_not_fill_manager_target(store):
    configured(store)
    job = queued(store, 347)
    search = network.start_networking_search(store, job_id=job, target=1)
    person = candidate(1)
    person["relationship"] = "hiring_manager"
    person["evidence"][0].update(
        kind="opening",
        scope=job,
        excerpt="I'm hiring a Systems Engineer at Example Works. Requisition: 348.",
    )
    assert query(store, search, [person])["ready"] == 0


def test_explicitly_retired_address_is_not_a_verified_route(store):
    person = candidate(1)
    person["routes"][0]["observation"] = "Do not use contact1@example.com. This address is retired."
    search = network.start_networking_search(store)
    with pytest.raises(Problem, match="LinkedIn check"):
        query(store, search, [person])
    result = query(store, search, [no_linkedin_profile(person)])
    assert result["ready"] == 0


def test_visible_email_in_contact_caption_must_match_link():
    link = item(
        "Email",
        "link",
        href="mailto:former@example.test",
        visible_text="Contact Lee at lee@example.test",
    )
    assert not inspect(link, source_url=BIO, public=True)["routes"]
