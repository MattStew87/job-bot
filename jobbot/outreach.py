"""Reviewed messages, single-use dispatch, and conversation history."""

import hashlib
import json
import re
import sqlite3
from email.utils import parseaddr
from typing import NotRequired

from typing_extensions import TypedDict

from . import graph, mail_rules
from .commands import tool
from .config import active_channels
from .db import dump, event, key, now, one, require, rows, setting

RESERVATION_SECONDS = 300
MAX_REVIEW_BATCH = 1000
INACTIVE_OPENINGS = """SELECT n.id FROM networking_conversations n
    JOIN applications a ON a.job_id=n.job_id
    WHERE a.stage IN ('skipped','closed','rejected') OR (a.stopped AND a.applied_at IS NULL)"""
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


class ReviewSelection(TypedDict):
    draft_id: str
    digest: str
    allow_delivery: NotRequired[bool]


class DeliveryReceipt(TypedDict):
    payload_digest: str
    message_id: str
    thread_id: NotRequired[str]
    internet_message_id: NotRequired[str]


class OutreachMessage(TypedDict):
    subject: NotRequired[str]
    body: str


def email_address(value):
    if not isinstance(value, str) or len(value) > 254 or not EMAIL.fullmatch(value):
        return ""
    local, domain = value.rsplit("@", 1)
    if (
        len(local) > 64
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or any(
            len(label) > 63 or label.startswith("-") or label.endswith("-")
            for label in domain.split(".")
        )
    ):
        return ""
    return value.casefold()


def create_initial_draft(db, candidate_id, contact_id, job, route, message: OutreachMessage):
    channel = route["channel"]
    action = "connection_request" if channel == "linkedin_connection" else "initial"
    subject, body = message.get("subject", ""), message["body"]
    _validate_payload(
        {
            "channel": channel,
            "recipient": route["recipient"],
            "action": action,
            "subject": subject,
            "body": body,
            "attachments": [],
        }
    )
    stamp = now()
    conversation_id = key()
    db.execute(
        "INSERT INTO networking_conversations VALUES(?,?,?,?)",
        (conversation_id, contact_id, job["id"] if job else None, stamp),
    )
    draft_id = key()
    db.execute(
        """INSERT INTO outreach_drafts(
            id,conversation_id,candidate_id,action,channel,recipient,subject,body,document_ids,state,created,updated
        ) VALUES(?,?,?,?,?,?,?,?,?,'review',?,?)""",
        (
            draft_id,
            conversation_id,
            candidate_id,
            action,
            channel,
            route["recipient"],
            subject,
            body,
            "[]",
            stamp,
            stamp,
        ),
    )
    event(db, "outreach_drafted", draft_id, conversation_id=conversation_id)
    return draft_id


def _draft(db, draft_id):
    draft = one(db, "SELECT * FROM outreach_drafts WHERE id=?", (draft_id,))
    require(draft is not None, "Unknown outreach draft.")
    return dict(draft)


def _attachments(db, draft, *, include_bytes=False):
    available = []
    content = []
    for identifier in json.loads(draft["document_ids"]):
        doc = one(
            db, "SELECT id,name,kind,content,approved,digest FROM documents WHERE id=?", (identifier,)
        )
        if doc is None:
            available.append({"id": identifier, "available": False})
            continue
        digest = hashlib.sha256(doc["content"]).hexdigest()
        available.append(
            {
                "id": identifier,
                "name": doc["name"],
                "kind": doc["kind"],
                "digest": digest,
                "size": len(doc["content"]),
                "available": doc["approved"] == 1 and doc["digest"] == digest,
            }
        )
        if include_bytes:
            content.append(
                {"id": identifier, "name": doc["name"], "kind": doc["kind"], "content": doc["content"]}
            )
    return available, content


def _payload(db, draft, *, include_bytes=False):
    documents, contents = _attachments(db, draft, include_bytes=include_bytes)
    payload = {
        k: draft[k]
        for k in (
            "id",
            "conversation_id",
            "channel",
            "action",
            "recipient",
            "subject",
            "body",
            "thread_id",
            "reply_to",
            "revision",
        )
    }
    payload["attachments"] = documents
    digest = hashlib.sha256(dump(payload).encode()).hexdigest()
    if include_bytes:
        payload["attachments"] = contents
    return digest, payload


def _review(db, draft):
    digest, payload = _payload(db, draft)
    research = one(
        db,
        """SELECT c.name,c.evidence,c.routes,c.company,c.relationship,s.job_id,j.title
             FROM networking_candidates c JOIN networking_queries q ON q.id=c.query_id
             JOIN networking_searches s ON s.id=q.search_id LEFT JOIN jobs j ON s.job_id=j.id
             WHERE c.id=?""",
        (draft["candidate_id"],),
    )
    opted_out = _opted_out(db, draft["conversation_id"])
    current = _current_opening(db, draft)
    selectable = (
        draft["state"] == "review"
        and not opted_out
        and current
        and all(doc["available"] for doc in payload["attachments"])
        and not one(
            db,
            """SELECT 1 FROM outreach_attempts WHERE conversation_id=?
            AND (state='uncertain' OR (state='reserved' AND expires>?))""",
            (draft["conversation_id"], now()),
        )
    )
    return {
        **payload,
        "candidate_id": draft["candidate_id"],
        "opted_out": opted_out,
        "selectable": selectable,
        "state": draft["state"],
        "approved_at": draft["approved_at"],
        "digest": digest,
        "approval_valid": draft["state"] == "approved" and draft["approval"] == digest and current,
        "name": research["name"],
        "company": research["company"],
        "relationship": research["relationship"],
        "job_id": research["job_id"],
        "title": research["title"],
        "created": draft["created"],
        "evidence": json.loads(research["evidence"]),
        "routes": json.loads(research["routes"]),
        "delivery": rows(
            db,
            "SELECT id,state,message_id,thread_id,created,resolved FROM outreach_attempts WHERE draft_id=? ORDER BY created DESC,id",
            (draft["id"],),
        ),
    }


@tool()
def prepare_outreach(store, candidate_id: str):
    """Retrieve the initial draft prepared from this candidate's verified research."""
    with store.tx(write=False) as db:
        draft = one(
            db,
            "SELECT * FROM outreach_drafts WHERE candidate_id=? AND action<>'followup'",
            (candidate_id,),
        )
        require(draft is not None, "This candidate has no usable outreach draft.")
        return _review(db, draft)


@tool(owner=True)
def get_outreach_review(
    store, draft_id: str | None = None, state: str | None = None, limit: int = 100, offset: int = 0
):
    """Return the exact message and documents the user is reviewing."""
    require(state in {None, "review", "approved", "sent", "declined"}, "Unknown draft state.")
    require(1 <= limit <= 100, "Review up to 100 drafts at a time.")
    require(0 <= offset <= 1_000_000, "Use a valid review offset.")
    with store.tx(write=False) as db:
        drafts = (
            [_draft(db, draft_id)]
            if draft_id
            else rows(
                db,
                """SELECT d.* FROM outreach_drafts d JOIN networking_candidates c ON c.id=d.candidate_id
                WHERE (? IS NULL OR d.state=?) ORDER BY c.score DESC,d.updated DESC,d.id LIMIT ? OFFSET ?""",
                (state, state, limit, offset),
            )
        )
        return [_review(db, draft) for draft in drafts]


def _ensure_no_attempt(db, draft):
    db.execute(
        "UPDATE outreach_attempts SET state='expired',resolved=? WHERE conversation_id=? AND state='reserved' AND expires<=?",
        (now(), draft["conversation_id"], now()),
    )
    require(
        one(
            db,
            """SELECT 1 FROM outreach_attempts WHERE conversation_id=? AND state IN ('reserved','uncertain')""",
            (draft["conversation_id"],),
        )
        is None,
        "Resolve the outstanding delivery before changing or sending this message.",
    )


def _check_review(db, draft, expected):
    require(not _opted_out(db, draft["conversation_id"]), "This contact requested no further outreach.")
    require(draft["state"] in {"review", "approved"}, "This message is already closed.")
    digest, payload = _payload(db, draft)
    require(digest == expected, "This draft changed. Review the current message and attachments.")
    _ensure_no_attempt(db, draft)
    return digest, payload


def _current_opening(db, draft):
    return draft["action"] == "followup" or not one(
        db, f"SELECT 1 FROM ({INACTIVE_OPENINGS}) WHERE id=?", (draft["conversation_id"],)
    )


def _validate_payload(payload):
    body, subject = payload["body"], payload["subject"]
    require(
        body.strip()
        and len(body) <= 10_000
        and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069]", body),
        "Enter a valid message.",
    )
    require(len(subject) <= 250 and not re.search(r"[\x00-\x1f]", subject), "Enter a valid subject.")
    if payload["channel"] == "email":
        require(
            email_address(payload["recipient"]) == payload["recipient"] and bool(subject.strip()),
            "Email requires a professional recipient and a subject.",
        )
    else:
        require(not subject and not payload["attachments"], "LinkedIn outreach uses message text.")
    if payload["channel"] == "linkedin_connection":
        require(
            payload["action"] == "connection_request" and len(body.encode("utf-16-le")) <= 380,
            "Use a connection request of up to 190 characters.",
        )
    require(
        all(doc["available"] for doc in payload["attachments"]),
        "Review and approve every attachment first.",
    )
    require(
        sum(doc["size"] for doc in payload["attachments"]) <= 24_000_000, "Select smaller attachments."
    )


@tool(owner=True)
def edit_outreach(
    store,
    draft_id: str,
    expected_digest: str,
    body: str,
    subject: str | None = None,
    channel: str | None = None,
    recipient: str | None = None,
    document_ids: list[str] | None = None,
):
    with store.tx() as db:
        draft = _draft(db, draft_id)
        _check_review(db, draft, expected_digest)
        default_route = (draft["channel"], draft["recipient"])
        route = (
            channel if channel is not None else default_route[0],
            recipient if recipient is not None else default_route[1],
        )
        if route != default_route:
            require(draft["action"] != "followup", "Follow-ups use the original conversation route.")
            candidate = one(
                db, "SELECT routes FROM networking_candidates WHERE id=?", (draft["candidate_id"],)
            )
            require(
                any(route == (r["channel"], r["recipient"]) for r in json.loads(candidate["routes"])),
                "Choose a verified route for this recipient.",
            )
        action = draft["action"]
        if action != "followup":
            action = "connection_request" if route[0] == "linkedin_connection" else "initial"
        docs = document_ids if document_ids is not None else json.loads(draft["document_ids"])
        require(
            len(docs) <= 10 and len(set(docs)) == len(docs), "Select up to ten distinct attachments."
        )
        updated = {
            **draft,
            "action": action,
            "channel": route[0],
            "recipient": route[1],
            "body": body,
            "subject": subject if subject is not None else draft["subject"],
            "document_ids": dump(docs),
        }
        digest, payload = _payload(db, updated)
        _validate_payload(payload)
        if digest == expected_digest:
            return _review(db, draft)
        db.execute(
            """UPDATE outreach_drafts SET action=?,channel=?,recipient=?,subject=?,body=?,document_ids=?,
            state='review',approval=NULL,approved_at=NULL,revision=revision+1,updated=? WHERE id=?""",
            (action, *route, updated["subject"], body, updated["document_ids"], now(), draft_id),
        )
        event(db, "outreach_edited", draft_id)
        return _review(db, _draft(db, draft_id))


@tool(owner=True)
def approve_outreach_batch(store, selections: list[ReviewSelection]):
    require(
        0 < len(selections) <= MAX_REVIEW_BATCH, f"Select up to {MAX_REVIEW_BATCH} messages to approve."
    )
    identifiers = [item["draft_id"] for item in selections]
    require(len(set(identifiers)) == len(identifiers), "Select each message once.")
    with store.tx() as db:
        permissions = setting(db, "permissions", {})
        live = active_channels(permissions)
        for item in selections:
            draft = _draft(db, item["draft_id"])
            digest, payload = _check_review(db, draft, item["digest"])
            require(_current_opening(db, draft), "This opening is no longer active.")
            channel = "email" if draft["channel"] == "email" else "linkedin"
            require(
                (channel in live) == item.get("allow_delivery", False),
                "Delivery permission changed. Refresh and review these messages again.",
            )
            _validate_payload(payload)
            if draft["state"] == "approved" and draft["approval"] == digest:
                continue
            stamp = now()
            db.execute(
                "UPDATE outreach_drafts SET state='approved',approval=?,approved_at=?,updated=? WHERE id=?",
                (digest, stamp, stamp, draft["id"]),
            )
            event(db, "outreach_approved", draft["id"], digest=digest)
        return [_review(db, _draft(db, identifier)) for identifier in identifiers]


@tool(owner=True)
def approve_outreach(store, draft_id: str, expected_digest: str, allow_delivery: bool = False):
    selection = ReviewSelection(draft_id=draft_id, digest=expected_digest, allow_delivery=allow_delivery)
    return approve_outreach_batch(store, [selection])[0]


@tool(owner=True)
def decline_outreach(store, draft_id: str, expected_digest: str):
    from .network import replenish

    with store.tx() as db:
        draft = _draft(db, draft_id)
        if draft["state"] == "declined":
            return _review(db, draft)
        _check_review(db, draft, expected_digest)
        db.execute(
            "UPDATE outreach_drafts SET state='declined',approval=NULL,approved_at=NULL,updated=? WHERE id=?",
            (now(), draft_id),
        )
        event(db, "outreach_declined", draft_id)
        replenish(db, draft["candidate_id"])
        return _review(db, _draft(db, draft_id))


def _delivery_permitted(db):
    permissions = setting(db, "permissions", {})
    require(
        isinstance(permissions, dict) and permissions.get("outreach") is True, "Outreach is disabled."
    )
    graph.active(db)


def revoke_pending(db, *, document_id=None, channel=None, job_id=None):
    pending = rows(
        db,
        """SELECT d.id FROM outreach_drafts d WHERE d.state='approved'
        AND (? IS NULL OR d.channel=?)
        AND (? IS NULL OR d.conversation_id IN (SELECT id FROM networking_conversations WHERE job_id=?))
        AND (? IS NULL OR ? IN (SELECT value FROM json_each(d.document_ids)))
        AND NOT EXISTS (SELECT 1 FROM outreach_attempts a WHERE a.draft_id=d.id AND a.state='uncertain')""",
        (channel, channel, job_id, job_id, document_id, document_id),
    )
    for draft in pending:
        db.execute(
            "UPDATE outreach_attempts SET state='expired',resolved=? WHERE draft_id=? AND state='reserved'",
            (now(), draft["id"]),
        )
        db.execute(
            """UPDATE outreach_drafts SET state='review',approval=NULL,approved_at=NULL,
                    revision=revision+1,updated=? WHERE id=?""",
            (now(), draft["id"]),
        )
        event(db, "outreach_approval_withdrawn", draft["id"])


def _approved_payload(db, draft):
    require(_current_opening(db, draft), "This opening is no longer active.")
    require(not _opted_out(db, draft["conversation_id"]), "This contact requested no further outreach.")
    require(
        draft["state"] == "approved" and draft["approved_at"] is not None,
        "Approve this exact outreach message.",
    )
    digest, payload = _payload(db, draft)
    require(draft["approval"] == digest, "The approved message or attachments changed.")
    _validate_payload(payload)
    return digest


def check_channel(db, draft, channel, recipient, action):
    if channel:
        route = "email" if draft["channel"] == "email" else "linkedin"
        require(
            route == channel and channel in setting(db, "permissions", {}).get("channels", []),
            "Channel disabled or changed.",
        )
        if route == "linkedin":
            require(
                draft["recipient"] == recipient and draft["action"] == action,
                "Recheck recipient and action.",
            )
        else:
            require(recipient and recipient == setting(db, "mailbox"), "Gmail account changed.")


def reserve_outreach_dispatch(
    store, draft_id: str, *, channel=None, recipient=None, action=None
) -> dict:
    """Reserve an approved draft for one trusted dispatcher. Does not send."""
    with store.tx() as db:
        _delivery_permitted(db)
        draft = _draft(db, draft_id)
        check_channel(db, draft, channel, recipient, action)
        digest = _approved_payload(db, draft)
        _ensure_no_attempt(db, draft)
        attempt_id, token = key(), key()
        created = now()
        expires = created + RESERVATION_SECONDS
        db.execute(
            """INSERT INTO outreach_attempts(
                id,draft_id,conversation_id,channel,payload_digest,token,state,created,expires
            ) VALUES(?,?,?,?,?,?,'reserved',?,?)""",
            (
                attempt_id,
                draft_id,
                draft["conversation_id"],
                draft["channel"],
                digest,
                token,
                created,
                expires,
            ),
        )
        event(db, "outreach_reserved", draft_id, attempt_id=attempt_id)
        return {
            "attempt_id": attempt_id,
            "token": token,
            "channel": draft["channel"],
            "expires": expires,
        }


def consume_outreach_dispatch(
    store, attempt_id: str, token: str, *, channel=None, recipient=None, action=None
) -> dict:
    """Transition a reservation to uncertain before returning the frozen send payload."""
    with store.tx() as db:
        _delivery_permitted(db)
        attempt = one(db, "SELECT * FROM outreach_attempts WHERE id=? AND token=?", (attempt_id, token))
        stamp = now()
        require(
            attempt and attempt["state"] == "reserved" and attempt["expires"] > stamp,
            "Unknown, expired or consumed outreach reservation.",
        )
        draft = _draft(db, attempt["draft_id"])
        check_channel(db, draft, channel, recipient, action)
        digest = _approved_payload(db, draft)
        require(digest == attempt["payload_digest"], "The reserved payload changed.")
        _, payload = _payload(db, draft, include_bytes=True)
        db.execute(
            "UPDATE outreach_attempts SET state='uncertain',dispatched=? WHERE id=?", (stamp, attempt_id)
        )
        event(db, "outreach_dispatch_consumed", draft["id"], attempt_id=attempt_id)
        return {**payload, "attempt_id": attempt_id, "payload_digest": digest}


def reconcile_outreach_delivery(store, attempt_id: str, receipt: DeliveryReceipt) -> dict:
    """Record a trusted provider's positive receipt, including while paused."""
    with store.tx() as db:
        attempt = one(db, "SELECT * FROM outreach_attempts WHERE id=?", (attempt_id,))
        require(
            attempt and attempt["state"] in {"uncertain", "sent"},
            "The outreach attempt was not dispatched.",
        )
        require(
            receipt.get("payload_digest") == attempt["payload_digest"],
            "Delivery does not match the approved payload.",
        )
        message_id = receipt.get("message_id")
        thread_id = receipt.get("thread_id")
        internet_message_id = receipt.get("internet_message_id")
        require(
            isinstance(message_id, str)
            and message_id == message_id.strip()
            and 0 < len(message_id) <= 1000,
            "A provider message ID is required.",
        )
        require(
            all(
                value is None
                or (isinstance(value, str) and value == value.strip() and 0 < len(value) <= 1000)
                for value in (thread_id, internet_message_id)
            ),
            "Invalid delivery references.",
        )
        if attempt["state"] == "sent":
            require(
                (attempt["message_id"], attempt["thread_id"], attempt["internet_message_id"])
                == (message_id, thread_id, internet_message_id),
                "Delivery was recorded with another receipt.",
            )
            return _review(db, _draft(db, attempt["draft_id"]))
        require(
            not one(
                db,
                "SELECT 1 FROM outreach_attempts WHERE channel=? AND message_id=?",
                (attempt["channel"], message_id),
            ),
            "That provider message already confirms another delivery.",
        )
        stamp = now()
        db.execute(
            """UPDATE outreach_attempts SET state='sent',resolved=?,message_id=?,thread_id=?,internet_message_id=?
            WHERE id=?""",
            (stamp, message_id, thread_id, internet_message_id, attempt_id),
        )
        db.execute(
            "UPDATE outreach_drafts SET state='sent',updated=? WHERE id=?", (stamp, attempt["draft_id"])
        )
        event(db, "outreach_sent", attempt["draft_id"], attempt_id=attempt_id, message_id=message_id)
        if attempt["channel"] == "email" and thread_id and internet_message_id:
            _link_pending_replies(db, attempt_id, thread_id, internet_message_id)
        return _review(db, _draft(db, attempt["draft_id"]))


def _opted_out(db, conversation_id):
    return bool(
        one(db, "SELECT 1 FROM events WHERE subject=? AND kind='outreach_opt_out'", (conversation_id,))
    )


def record_outreach_nondelivery(store, attempt_id: str, token: str, evidence: str) -> dict:
    """Resolve a dispatch only on positive proof it did not send. Unknown outcomes stay uncertain."""
    require(
        isinstance(evidence, str) and 0 < len(evidence.strip()) <= 1000,
        "Verified nondelivery evidence is required.",
    )
    with store.tx() as db:
        attempt = one(db, "SELECT * FROM outreach_attempts WHERE id=? AND token=?", (attempt_id, token))
        require(
            attempt and attempt["state"] in {"uncertain", "failed"},
            "The outreach attempt was not dispatched.",
        )
        if attempt["state"] == "uncertain":
            stamp = now()
            db.execute(
                "UPDATE outreach_attempts SET state='failed',resolved=?,delivery_evidence=? WHERE id=?",
                (stamp, evidence, attempt_id),
            )
            state = "declined" if _opted_out(db, attempt["conversation_id"]) else "review"
            db.execute(
                """UPDATE outreach_drafts SET state=?,approval=NULL,approved_at=NULL,
                       revision=revision+1,updated=? WHERE id=?""",
                (state, stamp, attempt["draft_id"]),
            )
            event(db, "outreach_not_delivered", attempt["draft_id"], attempt_id=attempt_id)
            if state == "declined":
                from .network import replenish

                replenish(db, _draft(db, attempt["draft_id"])["candidate_id"])
        return _review(db, _draft(db, attempt["draft_id"]))


def _followup_prior(db, conversation_id):
    require(not _opted_out(db, conversation_id), "This contact requested no further outreach.")
    prior = one(
        db,
        """SELECT d.*,a.internet_message_id,a.thread_id AS provider_thread_id FROM outreach_drafts d
        JOIN outreach_attempts a ON a.draft_id=d.id AND a.state='sent'
        WHERE d.conversation_id=? ORDER BY a.resolved DESC,a.rowid DESC LIMIT 1""",
        (conversation_id,),
    )
    require(
        prior and prior["channel"] != "linkedin_connection",
        "A confirmed email or direct message is required for a follow-up.",
    )
    return prior


@tool()
def get_followup_context(store, conversation_id: str):
    """Read bounded research and conversation excerpts for one confirmed contact."""
    from .inbox import review_excerpt

    with store.tx(write=False) as db:
        prior = _followup_prior(db, conversation_id)
        research = one(
            db,
            "SELECT name,company,relationship,evidence FROM networking_candidates WHERE id=?",
            (prior["candidate_id"],),
        )
        messages = rows(
            db,
            """SELECT subject,body,created AS at FROM outreach_drafts
            WHERE conversation_id=? AND state='sent' ORDER BY created DESC,rowid DESC LIMIT 11""",
            (conversation_id,),
        )
        replies = rows(
            db,
            """SELECT r.subject,COALESCE(m.body,'') AS body,r.received AS at
            FROM networking_replies r LEFT JOIN mail_messages m ON m.id=r.id
            WHERE r.conversation_id=? ORDER BY r.received DESC,r.rowid DESC LIMIT 11""",
            (conversation_id,),
        )
        sent = [{"at": row["at"], **review_excerpt(row)} for row in reversed(messages[:10])]
        received = [{"at": row["at"], **review_excerpt(row)} for row in reversed(replies[:10])]
        return {
            "name": research["name"],
            "company": research["company"],
            "relationship": research["relationship"],
            "evidence": json.loads(research["evidence"]),
            "channel": prior["channel"],
            "messages": sent,
            "replies": received,
            "truncated": len(messages) > 10
            or len(replies) > 10
            or any(row["truncated"] for row in sent + received),
        }


@tool()
def prepare_followup(store, conversation_id: str, body: str):
    """Save Dot's follow-up copy in the confirmed conversation for a separate owner review."""
    with store.tx() as db:
        prior = _followup_prior(db, conversation_id)
        active = one(
            db,
            "SELECT * FROM outreach_drafts WHERE conversation_id=? AND state IN ('review','approved')",
            (conversation_id,),
        )
        if active and active["action"] == "followup":
            return _review(db, active)
        subject = prior["subject"]
        if subject and not subject.casefold().startswith("re:"):
            subject = f"Re: {subject}"[:250]
        _validate_payload(
            {
                "channel": prior["channel"],
                "recipient": prior["recipient"],
                "action": "followup",
                "subject": subject,
                "body": body,
                "attachments": [],
            }
        )
        draft_id, stamp = key(), now()
        db.execute(
            """INSERT INTO outreach_drafts(id,conversation_id,candidate_id,action,channel,recipient,subject,body,
            document_ids,reply_to,thread_id,state,created,updated)
            VALUES(?,?,?,'followup',?,?,?,?,'[]',?,?,'review',?,?)""",
            (
                draft_id,
                conversation_id,
                prior["candidate_id"],
                prior["channel"],
                prior["recipient"],
                subject,
                body,
                prior["internet_message_id"],
                prior["provider_thread_id"],
                stamp,
                stamp,
            ),
        )
        event(db, "outreach_followup_drafted", draft_id, conversation_id=conversation_id)
        return _review(db, _draft(db, draft_id))


@tool(owner=True)
def get_networking_conversations(
    store, conversation_id: str | None = None, limit: int = 100, offset: int = 0
):
    require(1 <= limit <= 100 and 0 <= offset <= 1_000_000, "Use a valid conversation page.")
    with store.tx(write=False) as db:
        conversations = rows(
            db,
            """SELECT n.*,c.name FROM networking_conversations n JOIN networking_contacts c ON c.id=n.contact_id
            WHERE (? IS NULL OR n.id=?) ORDER BY n.created DESC,n.id LIMIT ? OFFSET ?""",
            (conversation_id, conversation_id, limit, offset),
        )
        for conversation in conversations:
            conversation["opted_out"] = _opted_out(db, conversation["id"])
            conversation["messages"] = [
                _review(db, draft)
                for draft in rows(
                    db,
                    "SELECT * FROM outreach_drafts WHERE conversation_id=? ORDER BY created,id",
                    (conversation["id"],),
                )
            ]
            conversation["replies"] = rows(
                db,
                """SELECT r.*,m.body FROM networking_replies r LEFT JOIN mail_messages m ON m.id=r.id
               WHERE r.conversation_id=? ORDER BY r.received,r.id""",
                (conversation["id"],),
            )
        return conversations


def _pause_outreach(db, conversation_id, message):
    stamp = now()
    if mail_rules.opts_out(message) and not _opted_out(db, conversation_id):
        event(db, "outreach_opt_out", conversation_id, message_id=message.get("id"))
    state = "declined" if _opted_out(db, conversation_id) else "review"
    db.execute(
        """UPDATE outreach_attempts SET state='expired',resolved=?
           WHERE conversation_id=? AND state='reserved'""",
        (stamp, conversation_id),
    )
    changed = db.execute(
        """UPDATE outreach_drafts SET state=?,approval=NULL,approved_at=NULL,
                  updated=?,revision=revision+1 WHERE conversation_id=? AND state IN ('review','approved')
                  AND NOT EXISTS (SELECT 1 FROM outreach_attempts WHERE draft_id=outreach_drafts.id AND state='uncertain')
                  RETURNING candidate_id, action""",
        (state, stamp, conversation_id),
    ).fetchall()
    if state == "declined":
        from .network import replenish

        for draft in changed:
            if draft["action"] != "followup":
                replenish(db, draft["candidate_id"])


def email_message_id(attempt_id: str, mailbox: str) -> str:
    return f"<{attempt_id}@{mailbox.rsplit('@', 1)[1]}>"


def _link_pending_replies(db, attempt_id, thread_id, internet_message_id):
    pending = rows(
        db,
        """SELECT m.*, n.state AS node_state FROM events e
           JOIN mail_messages m ON m.id=json_extract(e.details,'$.message_id')
           JOIN nodes n ON n.id=m.node_id
           WHERE e.kind='outreach_reply_pending' AND e.subject=?
           AND json_extract(e.details,'$.in_reply_to')=? AND m.thread_id=?
           AND m.verified AND m.review AND m.job_id IS NULL
           AND m.conversation_id IS NULL AND m.linked_by IS NULL ORDER BY m.received_at""",
        (attempt_id, internet_message_id, thread_id),
    )
    for message in pending:
        reply = match_reply(db, {**message, "sender_verified": True, "in_reply_to": internet_message_id})
        if not reply:
            continue
        db.execute(
            "UPDATE mail_messages SET category='networking',conversation_id=?,review=0 WHERE id=?",
            (reply["conversation_id"], message["id"]),
        )
        if message["node_state"] not in graph.TERMINAL:
            graph.transition(db, message["node_id"], "done", reason="Matched confirmed outreach.")


def review_unmatched_reply(db, message):
    """Preserve conflicting reply evidence or a direct opt-out without guessing a thread."""
    if message.get("direction") in {"outbound", "sent"}:
        return False
    sender = mail_rules.address(message["sender"])
    contact = one(
        db,
        """SELECT n.id FROM networking_identities i JOIN networking_conversations n ON n.contact_id=i.contact_id
           WHERE i.identity=?""",
        ("email:" + sender,),
    )
    if not contact:
        return False
    attempt = one(
        db,
        """SELECT a.id FROM outreach_attempts a JOIN outreach_drafts d ON d.id=a.draft_id
           WHERE a.conversation_id=? AND a.channel='email' AND a.state='uncertain'
           AND a.dispatched<=? AND d.recipient=?""",
        (contact["id"], message["received_at"], sender),
    )
    mailbox = setting(db, "mailbox")
    if attempt and mailbox and message.get("in_reply_to") == email_message_id(attempt["id"], mailbox):
        event(
            db,
            "outreach_reply_pending",
            attempt["id"],
            message_id=message["id"],
            in_reply_to=message["in_reply_to"],
        )
    elif not mail_rules.opts_out(message) and not one(
        db,
        """SELECT 1 FROM outreach_attempts WHERE conversation_id=? AND channel='email'
            AND state='sent' AND dispatched<=? AND (thread_id=? OR internet_message_id=?)""",
        (contact["id"], message["received_at"], message["thread_id"], message.get("in_reply_to")),
    ):
        if not _possible_new_thread(db, contact["id"], sender, message):
            return False
    _pause_outreach(db, contact["id"], message)
    return True


def _possible_new_thread(db, conversation_id, sender, message):
    """Hold reminders for review without treating a subject match as proof of a reply."""
    subject = message.get("subject", "").strip()
    prefix = re.compile(r"^(?:re\s*:\s*)+", re.I)
    if (
        not prefix.match(subject)
        or mail_rules.classify(message) != "other"
        or mail_rules.possible_update(message)
    ):
        return False
    topic = prefix.sub("", subject).casefold()
    return bool(topic) and any(
        prefix.sub("", row["subject"].strip()).casefold() == topic
        for row in db.execute(
            """SELECT d.subject FROM outreach_attempts a JOIN outreach_drafts d ON d.id=a.draft_id
               WHERE a.conversation_id=? AND a.channel='email' AND a.state IN ('sent','uncertain')
               AND a.dispatched<=? AND d.recipient=?""",
            (conversation_id, message["received_at"], sender),
        )
    )


def match_reply(db: sqlite3.Connection, message: dict) -> dict | None:
    """Link trusted inbound Gmail metadata by sender and thread or reply reference."""
    if message.get("sender_verified") is False or message.get("direction") in {"outbound", "sent"}:
        return None
    identifier = message.get("id") or message.get("message_id")
    source = message.get("sender") or message.get("from")
    received = message.get("received_at") or message.get("received")
    thread = message.get("thread_id")
    in_reply_to = message.get("in_reply_to")
    if not isinstance(thread, str):
        thread = None
    if not isinstance(in_reply_to, str):
        in_reply_to = None
    if (
        not isinstance(identifier, str)
        or not identifier
        or not isinstance(source, str)
        or type(received) is not int
        or received <= 0
        or not (thread or in_reply_to)
    ):
        return None
    sender = email_address(parseaddr(source)[1])
    if not sender:
        return None
    if prior := one(
        db,
        """SELECT r.id AS reply_id,r.conversation_id,r.attempt_id,n.contact_id,n.job_id
        FROM networking_replies r JOIN networking_conversations n ON n.id=r.conversation_id WHERE r.id=?""",
        (identifier,),
    ):
        return dict(prior)
    parent = (
        one(
            db,
            """SELECT r.attempt_id FROM networking_replies r JOIN mail_messages m ON m.id=r.id
           WHERE m.internet_message_id=? AND r.sender=? AND r.thread_id=? AND r.received<=?""",
            (in_reply_to, sender, thread, received),
        )
        if in_reply_to
        else None
    )
    matches = rows(
        db,
        """SELECT a.id AS attempt_id,n.id AS conversation_id,n.contact_id,n.job_id,
        a.internet_message_id,a.thread_id FROM outreach_attempts a
        JOIN outreach_drafts d ON d.id=a.draft_id AND d.recipient=?
        JOIN networking_conversations n ON n.id=a.conversation_id
        WHERE a.state='sent' AND a.channel='email' AND a.dispatched<=? AND a.message_id<>?
        AND (a.internet_message_id=? OR a.thread_id=?)
        ORDER BY (a.internet_message_id IS ?) DESC,a.dispatched DESC,a.rowid DESC""",
        (sender, received, identifier, in_reply_to, thread, in_reply_to),
    )
    matches = [
        item
        for item in matches
        if not (thread and item["thread_id"] and thread != item["thread_id"])
        and not (
            in_reply_to
            and item["internet_message_id"]
            and in_reply_to != item["internet_message_id"]
            and not (parent and parent["attempt_id"] == item["attempt_id"])
        )
    ]
    if len({item["conversation_id"] for item in matches}) != 1:
        return None
    match = matches[0]
    db.execute(
        "INSERT INTO networking_replies VALUES(?,?,?,?,?,?,?)",
        (
            identifier,
            match["conversation_id"],
            match["attempt_id"],
            received,
            sender,
            thread,
            str(message.get("subject") or "")[:1000],
        ),
    )
    event(
        db,
        "outreach_reply",
        match["conversation_id"],
        reply_id=identifier,
        attempt_id=match["attempt_id"],
    )
    _pause_outreach(db, match["conversation_id"], message)
    return {
        k: v
        for k, v in {**match, "reply_id": identifier}.items()
        if k not in {"thread_id", "internet_message_id"}
    }
