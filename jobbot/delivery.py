"""Dispatch through the connected Gmail sender or a one-use LinkedIn handoff."""

from typing import Literal

from . import gmail, inbox, outreach
from .commands import tool
from .db import Problem, event, now, one, require, rows, save_setting, setting

_PENDING = f"""FROM outreach_drafts d WHERE d.state='approved'
    AND (d.action='followup' OR d.conversation_id NOT IN ({outreach.INACTIVE_OPENINGS}))
    AND NOT EXISTS (SELECT 1 FROM outreach_attempts a WHERE a.conversation_id=d.conversation_id
    AND (a.state='uncertain' OR (a.state='reserved' AND a.expires>?)))"""


def enabled(db, channel):
    try:
        outreach._delivery_permitted(db)
    except Problem:
        return False
    return channel in setting(db, "permissions", {}).get("channels", [])


def pending_email(store):
    with store.tx(write=False) as db:
        if not enabled(db, "email") or setting(db, "send_due", 0) > now():
            return None
        row = one(
            db,
            "SELECT d.id " + _PENDING + " AND d.channel='email' ORDER BY d.approved_at,d.rowid LIMIT 1",
            (now(),),
        )
        return row[0] if row else None


def deliver_email(store, draft_id, *, client=None):
    with store.tx(write=False) as db:
        require(enabled(db, "email"), "Mail delivery is disabled.")
    sender = client or inbox.connect(store, gmail.SEND_SCOPE)
    require(outreach.email_address(sender.mailbox), "No authorized sender.")
    channel = {"channel": "email", "recipient": sender.mailbox}
    reservation = outreach.reserve_outreach_dispatch(store, draft_id, **channel)
    attempt_id, token = reservation["attempt_id"], reservation["token"]
    payload = outreach.consume_outreach_dispatch(store, attempt_id, token, **channel)
    internet_id = outreach.email_message_id(attempt_id, sender.mailbox)
    try:
        proof = sender.send(
            recipient=payload["recipient"],
            subject=payload["subject"],
            body=payload["body"],
            thread_id=payload["thread_id"],
            in_reply_to=payload["reply_to"],
            internet_message_id=internet_id,
            attachments=[(x["name"], x["content"]) for x in payload["attachments"]],
        )
    except gmail.GmailError as exc:
        if not exc.delivery_uncertain:
            outreach.record_outreach_nondelivery(
                store, attempt_id, token, "Gmail rejected delivery before acceptance."
            )
            if exc.status in {401, 403}:
                raise
            return {"state": "review", "attempt_id": attempt_id}
        return {"state": "uncertain", "attempt_id": attempt_id}
    outreach.reconcile_outreach_delivery(
        store,
        attempt_id,
        {
            "message_id": proof["id"],
            "thread_id": proof["thread_id"],
            "internet_message_id": internet_id,
            "payload_digest": payload["payload_digest"],
        },
    )
    return {"state": "sent", "attempt_id": attempt_id}


def process_email(store, draft_id):
    try:
        result = deliver_email(store, draft_id)
        state = result["state"]
    except gmail.GmailError:
        state = "authorization_required"
    except Problem:
        state = "check_approval"
    except Exception:
        state = "interrupted"
    with store.tx() as db:
        blocked = state in {"authorization_required", "check_approval", "interrupted"}
        save_setting(db, "send_due", now() + (900 if blocked else 1))
        save_setting(db, "delivery_status", {"state": state, "at": now()})
        event(db, "mail_dispatch_checked", draft_id, state=state)


@tool()
def get_approved_outreach(store):
    """Return LinkedIn recipients awaiting the approved action. Gmail is handled locally."""
    with store.tx(write=False) as db:
        if not enabled(db, "linkedin"):
            return []
        return rows(
            db,
            "SELECT d.id,d.action,d.recipient "
            + _PENDING
            + " AND d.channel<>'email' ORDER BY d.approved_at,d.rowid LIMIT 50",
            (now(),),
        )


@tool()
def begin_outreach(
    store, draft_id: str, profile_url: str, action: Literal["initial", "connection_request", "followup"]
):
    """Verify the visible profile and action. Use the returned text once, immediately."""
    channel = {"channel": "linkedin", "recipient": profile_url, "action": action}
    reservation = outreach.reserve_outreach_dispatch(store, draft_id, **channel)
    payload = outreach.consume_outreach_dispatch(
        store, reservation["attempt_id"], reservation["token"], **channel
    )
    return {
        **reservation,
        "body": payload["body"],
        "recipient": payload["recipient"],
        "action": payload["action"],
    }


@tool()
def record_outreach_result(store, attempt_id: str, token: str, provider_reference: str):
    """Record a verified LinkedIn message or invitation reference. Leave missing proof unresolved."""
    with store.tx(write=False) as db:
        attempt = one(
            db,
            "SELECT * FROM outreach_attempts WHERE id=? AND token=? AND channel<>'email'",
            (attempt_id, token),
        )
        require(attempt, "Unknown outreach handoff.")
        digest = attempt["payload_digest"]
    outreach.reconcile_outreach_delivery(
        store, attempt_id, {"message_id": provider_reference, "payload_digest": digest}
    )
    return {"state": "sent"}


@tool(owner=True)
def resolve_outreach(
    store,
    attempt_id: str,
    outcome: Literal["sent", "not_sent"],
    proof: str,
    dispatcher_stopped: bool,
    thread_id: str | None = None,
    internet_message_id: str | None = None,
):
    """Reconcile an uncertain outcome after checking the provider and stopping the sender."""
    require(
        dispatcher_stopped and 8 <= len(proof.strip()) <= 1000,
        "Stop the dispatcher and provide a provider reference or positive nondelivery evidence.",
    )
    with store.tx(write=False) as db:
        attempt = one(
            db, "SELECT * FROM outreach_attempts WHERE id=? AND state='uncertain'", (attempt_id,)
        )
        require(attempt, "No uncertain delivery.")
    if outcome == "not_sent":
        return outreach.record_outreach_nondelivery(store, attempt_id, attempt["token"], proof)
    receipt = {"payload_digest": attempt["payload_digest"], "message_id": proof}
    if attempt["channel"] == "email":
        require(
            thread_id
            and gmail._ID.fullmatch(thread_id)
            and internet_message_id
            and gmail._MESSAGE_ID.fullmatch(internet_message_id),
            "Include the Gmail thread and original Message-ID.",
        )
        receipt.update(thread_id=thread_id, internet_message_id=internet_message_id)
    return outreach.reconcile_outreach_delivery(store, attempt_id, receipt)
