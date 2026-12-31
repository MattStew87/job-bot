import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest

from jobbot import graph, network, outreach
from jobbot.commands import dispatch
from jobbot.db import Problem, now, save_setting


def drafts(store, count=2):
    search = network.start_networking_search(store, target=count)
    candidates = [
        {
            "name": f"Contact {index}",
            "message": {
                "subject": "Data quality discussion",
                "body": "I saw your data quality talk. Could we discuss the topic?",
            },
            "profiles": [f"https://example.com/people/{index}"],
            "evidence": [
                {
                    "kind": "professional",
                    "topic": "Data quality",
                    "excerpt": "Speaker on data quality.",
                    "url": f"https://example.com/people/{index}",
                }
            ],
            "routes": [
                {
                    "channel": "email",
                    "recipient": f"contact{index}@example.com",
                    "verified": True,
                    "free": True,
                    "evidence_url": f"https://example.com/people/{index}",
                    "observation": f"Email contact{index}@example.com",
                },
                {
                    "channel": "linkedin_connect",
                    "recipient": f"https://www.linkedin.com/in/example-contact-{index}",
                    "verified": True,
                    "free": True,
                    "evidence_url": f"https://www.linkedin.com/in/example-contact-{index}",
                    "observation": "Connect from profile menu",
                },
            ],
        }
        for index in range(count)
    ]
    token = graph.claim_task(store, search["node_id"], "fixture")["token"]
    network.save_contact_research(
        store, search["id"], search["next_queries"][0]["id"], candidates, token
    )
    return sorted(outreach.get_outreach_review(store), key=lambda draft: draft["recipient"])


def permit(store, enabled=True):
    with store.tx() as db:
        save_setting(db, "permissions", {"outreach": enabled})


def approved(store, draft):
    from jobbot.system import system_status

    channel = "email" if draft["channel"] == "email" else "linkedin"
    live = channel in system_status(store)["permissions"]["channels"]
    return outreach.approve_outreach(store, draft["id"], draft["digest"], allow_delivery=live)


def test_offline_approval_cannot_turn_into_live_delivery(store):
    from jobbot import activation

    first = drafts(store)[0]
    draft = outreach.edit_outreach(
        store,
        first["id"],
        first["digest"],
        "A question",
        subject="",
        channel="linkedin_connection",
        recipient=first["routes"][1]["recipient"],
    )
    activation.authorize(store, "linkedin", confirm=lambda phrase: phrase)
    stale = {"draft_id": draft["id"], "digest": draft["digest"]}
    with pytest.raises(Problem, match="permission changed"):
        dispatch(store, "approve_outreach_batch", {"selections": [stale]}, owner=True)
    assert outreach.get_outreach_review(store, draft["id"])[0]["state"] == "review"
    approved(store, draft)
    activation.disable_permission(store, "linkedin")
    changed = outreach.get_outreach_review(store, draft["id"])[0]
    with pytest.raises(Problem, match="permission changed"):
        outreach.approve_outreach(store, changed["id"], changed["digest"], allow_delivery=True)


def reserve(store, draft):
    return outreach.reserve_outreach_dispatch(store, draft["id"])


def consume(store, reservation):
    return outreach.consume_outreach_dispatch(store, reservation["attempt_id"], reservation["token"])


def test_batch_selection_binds_each_draft_and_owner_only(store):
    first, second = drafts(store)
    selections = [{"draft_id": first["id"], "digest": first["digest"]}]
    with pytest.raises(Problem, match="restricted"):
        dispatch(store, "approve_outreach_batch", {"selections": selections})
    with pytest.raises(Problem, match="changed"):
        outreach.approve_outreach_batch(
            store, [*selections, {"draft_id": second["id"], "digest": "stale"}]
        )
    assert all(d["state"] == "review" for d in outreach.get_outreach_review(store))
    assert dispatch(store, "approve_outreach_batch", {"selections": selections}, owner=True)[0][
        "approval_valid"
    ]
    assert outreach.get_outreach_review(store, second["id"])[0]["state"] == "review"
    edited = outreach.edit_outreach(
        store, first["id"], first["digest"], "Hello, would you have time to chat?"
    )
    assert edited["state"] == "review" and edited["digest"] != first["digest"]
    permit(store)
    with pytest.raises(Problem, match="Approve"):
        reserve(store, first)
    assert outreach.decline_outreach(store, edited["id"], edited["digest"])["state"] == "declined"
    assert outreach.decline_outreach(store, second["id"], second["digest"])["state"] == "declined"
    search = network.get_networking_targets(store)[0]
    assert search["ready"] == 0 and search["status"] == "searching"


def test_channel_recipient_and_connection_request_need_separate_approval(store):
    first, _ = drafts(store)
    approved(store, first)
    permit(store)
    alternate = first["routes"][1]
    changed = outreach.edit_outreach(
        store,
        first["id"],
        first["digest"],
        "Hi, glad to connect.",
        subject="",
        channel=alternate["channel"],
        recipient=alternate["recipient"],
    )
    assert changed["action"] == "connection_request"
    with pytest.raises(Problem, match="Approve"):
        reserve(store, changed)
    with pytest.raises(Problem, match="verified route"):
        outreach.edit_outreach(
            store,
            changed["id"],
            changed["digest"],
            changed["body"],
            recipient="https://www.linkedin.com/in/unrelated-example",
        )
    approved(store, changed)
    payload = consume(store, reserve(store, changed))
    assert payload["action"] == "connection_request"
    assert payload["recipient"] == alternate["recipient"]


def test_approval_binds_approved_attachment_bytes_not_just_document_ids(store):
    first, _ = drafts(store)
    original, replacement = b"example document version 1", b"example document version 2"
    digest = hashlib.sha256(original).hexdigest()
    with store.tx() as db:
        db.execute(
            "INSERT INTO documents VALUES(?,?,?,?,?,?,?)",
            ("example-doc", "Example.pdf", "resume", original, digest, 1, now()),
        )
    first = outreach.edit_outreach(
        store, first["id"], first["digest"], first["body"], document_ids=["example-doc"]
    )
    assert first["attachments"][0]["digest"] == digest
    assert "content" not in first["attachments"][0]
    approved(store, first)
    permit(store)
    reservation = reserve(store, first)
    with store.tx() as db:
        db.execute(
            "UPDATE documents SET content=?,digest=? WHERE id='example-doc'",
            (replacement, hashlib.sha256(replacement).hexdigest()),
        )
    with pytest.raises(Problem, match="changed"):
        consume(store, reservation)
    assert outreach.get_outreach_review(store, first["id"])[0]["approval_valid"] is False


def test_pause_restored_one_use_frozen_send_and_positive_delivery(store):
    first, _ = drafts(store)
    approved(store, first)
    permit(store, enabled=1)
    with pytest.raises(Problem, match="disabled"):
        reserve(store, first)
    permit(store)
    reservation = reserve(store, first)
    with store.tx() as db:
        save_setting(db, "paused", True)
    with pytest.raises(Problem, match="paused"):
        consume(store, reservation)
    with store.tx() as db:
        save_setting(db, "paused", False)
        save_setting(db, "restored", True)
    with pytest.raises(Problem, match="paused"):
        consume(store, reservation)
    with store.tx() as db:
        save_setting(db, "restored", False)
    with pytest.raises(Problem, match="outstanding"):
        reserve(store, first)
    with pytest.raises(Problem, match="outstanding"):
        outreach.edit_outreach(store, first["id"], first["digest"], "New body")

    def compete(_):
        try:
            return consume(store, reservation)
        except Problem:
            return None

    with ThreadPoolExecutor(max_workers=2) as callers:
        results = [payload for payload in callers.map(compete, range(2)) if payload]
    assert len(results) == 1
    payload = results[0]
    assert (payload["recipient"], payload["subject"], payload["body"]) == (
        first["recipient"],
        first["subject"],
        first["body"],
    )
    assert payload["payload_digest"] == first["digest"]
    receipt = {
        "payload_digest": payload["payload_digest"],
        "message_id": "provider-1",
        "thread_id": "thread-1",
        "internet_message_id": "<example-outgoing@example.com>",
    }
    with pytest.raises(Problem, match="match"):
        outreach.reconcile_outreach_delivery(
            store, reservation["attempt_id"], {**receipt, "payload_digest": "other"}
        )
    with store.tx() as db:
        save_setting(db, "paused", True)
    assert (
        outreach.reconcile_outreach_delivery(store, reservation["attempt_id"], receipt)["state"]
        == "sent"
    )
    assert (
        outreach.reconcile_outreach_delivery(store, reservation["attempt_id"], receipt)["state"]
        == "sent"
    )
    with pytest.raises(Problem, match="another receipt"):
        outreach.reconcile_outreach_delivery(
            store, reservation["attempt_id"], {**receipt, "message_id": "other"}
        )

    inbound = {
        "id": "provider-reply",
        "thread_id": "thread-1",
        "sender": "Contact <contact0@example.com>",
        "received_at": now() + 1,
        "in_reply_to": "<example-outgoing@example.com>",
        "subject": "Re: Example",
    }
    with store.tx() as db:
        assert outreach.match_reply(db, {**inbound, "thread_id": "unrelated"}) is None
        assert outreach.match_reply(db, {**inbound, "sender": "other@example.com"}) is None
        assert outreach.match_reply(db, {**inbound, "in_reply_to": "<unrelated@example.com>"}) is None
        assert outreach.match_reply(db, {**inbound, "received_at": now() - 100}) is None
        assert outreach.match_reply(db, {**inbound, "id": receipt["message_id"]}) is None
        assert outreach.match_reply(db, inbound) == outreach.match_reply(db, inbound)
    conversation = outreach.get_networking_conversations(store, first["conversation_id"])[0]
    assert len(conversation["replies"]) == 1
    text = "Thanks for your suggestion. Would Friday at noon work for a quick call?"
    context = dispatch(store, "get_followup_context", {"conversation_id": first["conversation_id"]})
    assert context["name"] == first["name"]
    assert context["messages"][0]["excerpt"].endswith(first["body"])
    assert not context["truncated"]
    assert "provider-reply" not in str(context)
    with pytest.raises(Problem, match="body"):
        dispatch(store, "prepare_followup", {"conversation_id": first["conversation_id"]})
    with pytest.raises(Problem, match="valid message"):
        dispatch(store, "prepare_followup", {"conversation_id": first["conversation_id"], "body": " "})
    followup = outreach.prepare_followup(store, first["conversation_id"], text)
    assert followup["body"] == text
    assert followup["thread_id"] == "thread-1" and followup["action"] == "followup"
    assert followup["reply_to"] == receipt["internet_message_id"]
    assert outreach.prepare_followup(store, first["conversation_id"], text)["id"] == followup["id"]
    with store.tx() as db:
        save_setting(db, "paused", False)
    with pytest.raises(Problem, match="Approve"):
        reserve(store, followup)
    approved(store, followup)
    assert consume(store, reserve(store, followup))["action"] == "followup"


def test_expired_reservation_and_known_nondelivery_reapproval(store, monkeypatch):
    first, _ = drafts(store)
    approved(store, first)
    permit(store)
    expired = reserve(store, first)
    monkeypatch.setattr(outreach, "now", lambda: expired["expires"])
    with pytest.raises(Problem, match="expired"):
        consume(store, expired)
    attempt = reserve(store, first)
    payload = consume(store, attempt)
    assert payload["body"] == first["body"]
    draft = outreach.record_outreach_nondelivery(
        store, attempt["attempt_id"], attempt["token"], "Provider rejected credentials before sending."
    )
    assert draft["state"] == "review"
    with pytest.raises(Problem, match="changed"):
        approved(store, first)
    with pytest.raises(Problem, match="Approve"):
        reserve(store, draft)
    assert approved(store, draft)["approval_valid"]
