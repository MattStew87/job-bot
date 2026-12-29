import time

import pytest
from factory import configured, queued
from test_contact_options import PROFILE, inspect, item
from test_delivery import ACCOUNT, activate
from test_inbox import letter
from test_network import candidate, query
from test_outreach import approved, consume, reserve

from jobbot import (
    activation,
    applications,
    delivery,
    gmail,
    graph,
    inbox,
    jobs,
    network,
    outcomes,
    outreach,
    system,
)
from jobbot.db import Problem, Store


def test_expired_research_cannot_be_claimed_while_worker_is_offline(store, monkeypatch):
    configured(store, referral_companies=["Example Works"])
    held = queued(store)
    ordinary = queued(store, 348, company="Another Employer")
    (search,) = network.get_networking_targets(store)
    assert search["job_id"] == held
    monkeypatch.setattr(time, "time", lambda: search["deadline"])
    store = Store(store.root)
    assert network.get_networking_targets(store, search["id"])["status"] == "exhausted"
    assert applications.inspect_application(store, held)["stage"] == "held"
    assert [task["subject"] for task in graph.get_work(store)] == [ordinary]
    with pytest.raises(Problem):
        graph.claim_task(store, search["node_id"], "fixture")
    jobs.release_hold(store, held)
    assert {task["subject"] for task in graph.get_work(store)} == {held, ordinary}


def opt_out(store, recipient):
    message = letter(1, "Please stop", "Do not contact me.", sender=recipient, recipient=ACCOUNT)
    with store.tx() as db:
        assert inbox.ingest(db, message)


@pytest.mark.parametrize("interrupted", [False, True])
def test_opt_out_replaces_unsent_candidate_without_releasing_hold(store, interrupted):
    configured(store, referral_companies=["Example Works"])
    network.save_networking(store, network.Networking(job_target=1, search_limit=2))
    job = queued(store)
    (search,) = network.get_networking_targets(store)
    person = candidate(1)
    person["relationship"] = "team_member"
    person["evidence"][0].update(kind="company", excerpt="Systems team at Example Works.")
    assert query(store, search, [person])["status"] == "target_reached"
    activate(store)
    (draft,) = outreach.get_outreach_review(store)
    attempt = reserve(store, approved(store, draft))
    if interrupted:
        consume(store, attempt)
    opt_out(store, draft["recipient"])
    store = Store(store.root)
    if interrupted:
        delivery.resolve_outreach(
            store, attempt["attempt_id"], "not_sent", "Provider rejected it.", True
        )
    with pytest.raises(Problem):
        consume(store, attempt)
    assert applications.inspect_application(store, job)["stage"] == "held"
    resumed = network.get_networking_targets(store, search["id"])
    assert resumed["status"] == "searching" and resumed["shortfall"] == 1
    assert resumed["node_id"] in {task["id"] for task in graph.get_work(store)}
    assert query(store, resumed, [])["status"] == "exhausted"


def test_contact_overlay_and_profile_share_opt_out_across_channels(store):
    overlay = PROFILE + "/overlay/contact-info/"
    address = "speaker@example.com"
    email = inspect(item(address, "text"), source_url=overlay, public=True)["routes"]
    first = {**candidate(1, routes=email), "profiles": [overlay]}
    assert query(store, network.start_networking_search(store, target=1), [first])["ready"] == 1
    opt_out(store, address)
    store = Store(store.root)
    direct = inspect(item("Message for free"))["routes"]
    assert direct[0]["channel"] == "linkedin_message"
    same = {**first, "profiles": [PROFILE], "routes": direct}
    repeat = query(store, network.start_networking_search(store, target=1), [same])
    assert repeat["ready"] == 0
    assert not outreach.get_outreach_review(store, state="review")


def test_an_email_from_a_different_contact_overlay_does_not_merge_profiles(store):
    overlay = PROFILE + "-other/overlay/contact-info/"
    email = inspect(item("another@example.com", "text"), source_url=overlay, public=True)["routes"]
    mixed = {**candidate(1, routes=email), "profiles": [PROFILE]}
    search = network.start_networking_search(store, target=1)
    result = query(store, search, [mixed])
    assert result["ready"] == 0 and result["losses"]["identity_conflict"] == 1
    corrected = {**mixed, "profiles": [overlay]}
    assert query(store, result, [corrected])["ready"] == 1


def test_disabling_linkedin_cannot_reenable_a_reconnected_gmail_sender(store, monkeypatch):
    activate(store)
    activation.authorize(store, "linkedin", confirm=lambda phrase: phrase)
    query(store, network.start_networking_search(store, target=1), [candidate(1)])
    (draft,) = outreach.get_outreach_review(store)
    attempt = reserve(store, approved(store, draft))
    from jobbot import vault

    def grant(client, scope, save, mailbox):
        save({"mailbox": ACCOUNT})
        return ACCOUNT

    monkeypatch.setattr(gmail, "authorize", grant)
    monkeypatch.setattr(vault, "put", lambda *_: None)
    inbox.authorize(store, None, gmail.SEND_SCOPE)
    assert system.system_status(store)["permissions"]["channels"] == ["linkedin"]
    with pytest.raises(Problem):
        consume(store, attempt)
    assert outreach.get_outreach_review(store, draft["id"])[0]["state"] == "review"
    store = Store(store.root)
    activation.disable_permission(store, "linkedin")
    assert not system.system_status(store)["permissions"]["channels"]


def test_subject_only_opt_out_stops_an_approved_email(store):
    query(store, network.start_networking_search(store, target=1), [candidate(1)])
    activate(store)
    (draft,) = outreach.get_outreach_review(store)
    approved(store, draft)
    assert delivery.pending_email(store) == draft["id"]
    request = letter(1, "Please do not contact me.", "", sender=draft["recipient"], recipient=ACCOUNT)
    with store.tx() as db:
        inbox.ingest(db, request)
    assert delivery.pending_email(store) is None
    with pytest.raises(Problem):
        approved(store, draft)


def test_offer_to_introduce_the_hiring_manager_is_not_evidence_of_ownership(store):
    configured(store)
    job = queued(store)
    search = network.start_networking_search(store, job_id=job)
    person = candidate(1)
    person["relationship"] = "hiring_manager"
    person["evidence"][0].update(
        kind="opening",
        scope=job,
        url=search["criteria"]["job"]["url"],
        excerpt="I can introduce you to the hiring manager for this opening.",
    )
    assert query(store, search, [person])["ready"] == 0


def test_reply_before_manual_gmail_confirmation_survives_restart(store):
    query(store, network.start_networking_search(store, target=1), [candidate(1)])
    activate(store)
    (draft,) = outreach.get_outreach_review(store)
    pending = consume(store, reserve(store, approved(store, draft)))
    original = f"<{pending['attempt_id']}@example.test>"
    reply = letter(
        1,
        "Re: " + draft["subject"],
        "Friday works for me.",
        sender=draft["recipient"],
        recipient=ACCOUNT,
        in_reply_to=original,
    )
    with store.tx() as db:
        assert not inbox.ingest(db, reply | {"sender_verified": False})
        assert not inbox.ingest(db, reply | {"recipient": "unrelated@example.test"})
        assert inbox.ingest(db, reply | {"id": "conflict", "thread_id": "another"})
        assert inbox.ingest(db, reply | {"id": "filed"})
        assert inbox.ingest(db, reply)
    outcomes.link_message(store, "filed", None, "other")
    store = Store(store.root)
    assert delivery.pending_email(store) is None
    assert not outreach.get_networking_conversations(store)[0]["replies"]
    with pytest.raises(Problem):
        delivery.resolve_outreach(
            store,
            pending["attempt_id"],
            "sent",
            "provider001",
            True,
            thread_id="not a thread ID",
            internet_message_id=original,
        )
    delivery.resolve_outreach(
        store,
        pending["attempt_id"],
        "sent",
        "provider001",
        True,
        thread_id=reply["thread_id"],
        internet_message_id=original,
    )
    (conversation,) = outreach.get_networking_conversations(store)
    assert [message["id"] for message in conversation["replies"]] == [reply["id"]]
    assert [message["id"] for message in inbox.list_mail(store, review=True)] == ["conflict"]
    assert [task["subject"] for task in graph.get_work(store)] == ["conflict"]


def test_edited_linkedin_followup_cannot_reuse_previous_delivery_proof(store):
    direct = inspect(item("Message for free"))["routes"]
    query(store, network.start_networking_search(store, target=1), [candidate(1, routes=direct)])
    activate(store, "linkedin")
    (initial,) = outreach.get_outreach_review(store)
    approved(store, initial)
    dispatch = delivery.begin_outreach(store, initial["id"], PROFILE, "initial")
    delivery.record_outreach_result(store, dispatch["attempt_id"], dispatch["token"], "message-01")
    followup = approved(
        store, outreach.prepare_followup(store, initial["conversation_id"], "Would Friday at noon work?")
    )
    edited = outreach.edit_outreach(store, followup["id"], followup["digest"], "Does Friday work?")
    with pytest.raises(Problem):
        delivery.begin_outreach(store, edited["id"], PROFILE, "followup")
    approved(store, edited)
    attempt = delivery.begin_outreach(store, edited["id"], PROFILE, "followup")
    assert attempt["body"] == edited["body"]
    store = Store(store.root)
    with pytest.raises(Problem):
        delivery.record_outreach_result(store, attempt["attempt_id"], attempt["token"], " message-01 ")
    assert not delivery.get_approved_outreach(store)
    proof = delivery.record_outreach_result(store, attempt["attempt_id"], attempt["token"], "message-02")
    assert proof["state"] == "sent"


def test_reconnecting_gmail_disables_sending_before_replacing_credentials(store, monkeypatch):
    from jobbot import vault

    activate(store)

    def authorization(client, scope, save, mailbox):
        save({"mailbox": ACCOUNT})
        return ACCOUNT

    def save_failed(root, name, value):
        assert name == "gmail-send"
        assert not system.system_status(store)["permissions"]["outreach"]
        raise OSError("Could not save credentials")

    monkeypatch.setattr(gmail, "authorize", authorization)
    monkeypatch.setattr(vault, "put", save_failed)
    with pytest.raises(OSError, match="save credentials"):
        inbox.authorize(store, None, gmail.SEND_SCOPE)
    assert not system.system_status(store)["permissions"]["outreach"]
