"""Single-mailbox sync with one transaction per checkpoint and no send permission."""

import json
import re
from itertools import islice

from . import (
    gmail,
    graph,
    jobs,
    mail_intelligence,
    mail_labels,
    mail_rules,
    outcomes,
    outreach,
    scheduler,
    vault,
)
from . import history as application_paths
from .commands import tool
from .config import active_channels, fingerprint
from .db import Problem, dump, event, key, now, one, require, rows, save_setting, setting

DAY = 86400


def connect(store, scope=gmail.READ_SCOPE):
    name = gmail.GRANTS[scope]
    with store.tx(write=False) as db:
        account = setting(db, "mailbox")
    return gmail.connect(
        scope,
        lambda: vault.get(store.root, name),
        lambda value: vault.put(store.root, name, value),
        mailbox=account,
    )


def authorize(store, client, scope):
    name = gmail.GRANTS[scope]
    with store.tx(write=False) as db:
        expected = setting(db, "mailbox")
    grant = {}
    account = gmail.authorize(client, scope, grant.update, mailbox=expected)
    require(grant.get("mailbox") == account, "Check the Gmail account before reconnecting.")
    with store.tx() as db:
        require(setting(db, "mailbox", account) == account, "Use the original mailbox for this profile.")
        save_setting(db, "mailbox", account)
        if scope == gmail.READ_SCOPE:
            save_setting(db, "mail_due", 0)
        elif scope == gmail.LABEL_SCOPE:
            permissions = setting(db, "permissions", {})
            permissions.pop("labels", None)
            save_setting(db, "permissions", permissions)
            db.execute("DELETE FROM pending_labels")
        else:
            permissions = setting(db, "permissions", {})
            permissions["channels"] = [c for c in active_channels(permissions) if c != "email"]
            permissions["outreach"] = bool(permissions["channels"])
            outreach.revoke_pending(db, channel="email")
            save_setting(db, "permissions", permissions)
    vault.put(store.root, name, grant)
    with store.tx() as db:
        event(db, "gmail_authorized", name)
    return {"connected": name}


def application_history(db, *, attempts_only=False):
    return rows(
        db,
        """
        SELECT a.job_id id, a.applied_at, coalesce(a.attempted_at,t.latest) attempted_at,
             origin.applied_at origin_applied_at,
             c.name company,j.title,json_extract(j.data,'$.url') url,
             json_extract(j.data,'$.requisition') requisition,
             json_extract(j.data,'$.employer_domain') employer_domain
        FROM applications a JOIN jobs j ON j.id=a.job_id JOIN companies c ON c.id=j.employer
        LEFT JOIN applications origin ON origin.job_id=a.origin_job_id
        LEFT JOIN (SELECT job_id,max(dispatched) latest FROM attempts
                   WHERE dispatched IS NOT NULL GROUP BY job_id) t ON t.job_id=a.job_id
        WHERE NOT ? OR coalesce(a.applied_at,a.attempted_at,t.latest,origin.applied_at) IS NOT NULL
    """,
        (attempts_only,),
    )


def history(db, thread_id):
    anchors = {
        row[0]
        for row in db.execute(
            """SELECT job_id FROM mail_messages WHERE thread_id=? AND verified
               AND job_id IN (matched_job_id, receipt_job_id)""",
            (thread_id,),
        )
    }
    candidates = application_history(db)
    for job in candidates:
        if job["id"] in anchors:
            job["thread_ids"] = [thread_id]
    return candidates


def recipient_matches(message, mailbox):
    return not mailbox or (
        mail_rules.address(message.get("recipient", "")) == mailbox
        and (not message.get("delivered_to") or mail_rules.address(message["delivered_to"]) == mailbox)
    )


def verified_for_label(message, kind):
    return message.get("sender_verified") is True or (
        kind == "alert" and message.get("alert_verified") is True
    )


def seen(db, mid):
    return (
        one(
            db,
            """SELECT id FROM mail_messages WHERE id IN (?,?)
           UNION ALL SELECT id FROM verification_mail WHERE id=?""",
            (mid, mail_rules.legacy_mail_id(mid), mid),
        )
        is not None
    )


def mail_identity(mailbox, message):
    fields = ("id", "sender", "thread_id", "received_at", "subject", "body")
    return fingerprint([mailbox, *(message[k] for k in fields)])


def accepts(db, message, kind, advice):
    return (
        advice.category
        and kind in {"other", "recruiter", advice.category}
        and setting(db, "guided")
        and mail_rules.proposal_allowed(message, advice.category)
    )


def ingest(db, message, *, advice=None):
    require(
        type(message.get("received_at")) is int and message["received_at"] > 0, "Invalid mail timestamp."
    )
    mid, thread, at = message["id"], message["thread_id"], message["received_at"]
    if seen(db, mid):
        return False
    kind = mail_rules.classify(message)
    if advice and advice.withheld:
        message = {**message, "subject": "Job message (details withheld)", "body": "", "links": []}
        kind = "other"
    redacted = kind == "verification" and (
        message.get("interview_notice")
        or mail_rules.interview_notice(message["subject"], message["body"])
    )
    if redacted:
        message = {**message, "subject": "Interview message (details withheld)", "body": "", "links": []}
        kind = "interview"
    elif kind == "verification":
        if message.get("sender_verified") is True and at >= now() - 900:
            db.execute("INSERT INTO verification_mail VALUES(?,?,?,NULL)", (mid, message["sender"], at))
            if recipient_matches(message, setting(db, "mailbox")) and mail_labels.approved_issuer(
                db, message["sender"]
            ):
                mail_labels.enqueue(db, mid, kind, at + 900)
        return False
    trusted = message.get("sender_verified") is True
    mailbox = setting(db, "mailbox")
    addressed = recipient_matches(message, mailbox)
    if not addressed and mail_rules.assessment_notice(message, *mail_rules._text(message)):
        return False
    group = mailbox and message.get("group_recipient") == message.get("delivered_to") == mailbox
    check_reply = trusted and (addressed or group)
    reply = outreach.match_reply(db, message) if check_reply else None
    conversation = reply["conversation_id"] if reply else None
    conflict = check_reply and not conversation and outreach.review_unmatched_reply(db, message)
    if conversation and kind == "other" and not mail_rules.possible_update(message):
        kind = "networking"
    elif conflict:
        kind = "other"
    if (
        kind == "other"
        and advice is None
        and not conversation
        and not conflict
        and not mail_rules.possible_update(message)
        and not (
            trusted
            and one(
                db,
                "SELECT 1 FROM mail_messages WHERE thread_id=? AND sender=? AND verified AND job_id IS NOT NULL",
                (thread, message["sender"]),
            )
        )
    ):
        return False
    match = mail_rules.Correlation()
    source = "rules"
    if trusted and addressed and not conflict and not redacted and kind not in {"alert", "networking"}:
        candidates = history(db, thread)
        match = mail_rules.correlate(message, candidates)
        if kind == "followup" and not match.job_id and not any(j.get("thread_ids") for j in candidates):
            prior = rows(
                db,
                """SELECT DISTINCT job_id FROM mail_messages WHERE linked_by='career_desk'
                   AND thread_id=? AND sender=? AND verified AND NOT review AND job_id IS NOT NULL
                   AND received_at<=?""",
                (mail_rules.legacy_mail_id(thread), message["sender"], at),
            )
            if len(prior) == 1:
                prior_jobs = [
                    {**candidate, "thread_ids": [thread]}
                    for candidate in candidates
                    if candidate["id"] == prior[0]["job_id"]
                ]
                match = mail_rules.correlate(message, prior_jobs)
                if match.job_id:
                    source = "followup"
        ambiguous_receipt = advice is not None and kind == "receipt"
        if ambiguous_receipt:
            kind, match = "other", mail_rules.Correlation()
        if advice is not None and not conversation and (kind == "other" or not match.current):
            if accepts(db, message, kind, advice):
                kind = advice.category
                source = "codex"
                match = mail_intelligence.supported(db, message, candidates, advice)
            elif kind == "other":
                match = mail_rules.Correlation()
    if kind == "assessment" or (
        kind != "alert"
        and mail_rules._ASSESSMENT_TOPIC.search(message["subject"] + "\n" + message["body"])
    ):
        safe = mail_intelligence.safe_assessment_text(*mail_rules._text(message))
        subject, body = safe or ("Assessment message (details withheld)", "")
        message = {**message, "subject": subject, "body": body, "links": []}
    job_id = match.job_id
    needs_attempt = kind in outcomes.STAGES or kind in {"assessment", "receipt"}
    review = kind not in {"alert", "networking"} and (not job_id or needs_attempt and not match.current)
    if kind == "followup":
        review = mail_rules.followup_needs_reply(message) or (source == "codex" and not job_id)
    node = None
    if review:
        run, _ = graph.start(db, "mail_review", mid, {}, budget=3)
        payload = {"category": kind, "received": at}
        if advice and advice.deferred and not (job_id or conflict or conversation):
            payload["deferred_mail"] = mail_identity(mailbox, message)
        if source == "codex" and advice.job_id and not job_id:
            payload["suggested_job"] = advice.job_id
        node = graph.add(db, run, "review_mail", mid, route="dot", payload=payload)
    db.execute(
        """INSERT INTO mail_threads VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
               latest=max(latest,excluded.latest),first_seen=min(first_seen,excluded.first_seen)""",
        (thread, at, at),
    )
    db.execute(
        """INSERT INTO mail_messages(id,thread_id,sender,verified,received_at,subject,body,
            internet_message_id,links,category,conversation_id,review,node_id,receipt_job_id,matched_job_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            mid,
            thread,
            message["sender"],
            trusted,
            at,
            message["subject"][:1000],
            message["body"][:40000],
            message.get("internet_message_id"),
            dump(mail_rules.alert_links(message)),
            kind,
            conversation,
            review,
            node,
            match.receipt_for,
            None if source == "followup" else job_id,
        ),
    )
    if job_id:
        outcomes.attach(db, job_id, mid, kind, source, review=review)
    if verified_for_label(message, kind) and (addressed or conversation):
        label_kind = "recruiter_opportunity" if kind == "recruiter" and not job_id else kind
        mail_labels.enqueue(db, mid, label_kind)
    event(db, "mail_received", mid, category=kind, review=review)
    return True


@tool()
def recheck_rejections(store, apply: bool = False):
    """Recheck up to 50 unresolved application messages against the original Gmail evidence."""
    pending = """SELECT m.* FROM mail_messages m JOIN nodes n ON n.id=m.node_id JOIN runs r ON r.id=n.run_id
        WHERE m.review=1 AND m.job_id IS NULL AND m.linked_by IS NULL AND m.conversation_id IS NULL
        AND m.category IN ('rejection','receipt','recruiter','other') AND n.step='review_mail'
        AND n.state='waiting_dot' AND r.control='active'
        AND NOT EXISTS (SELECT 1 FROM networking_identities i JOIN networking_conversations c
                        ON i.contact_id=c.contact_id WHERE i.identity='email:' || lower(m.sender))"""
    with store.tx(write=False) as db:
        graph.active(db)
        account = setting(db, "mailbox")
        require(account, "Connect Gmail first.")
        saved = rows(db, pending + " ORDER BY m.received_at DESC LIMIT 50")
    summary = {"checked": len(saved), "matched": 0, "corrected": 0}
    if not saved:
        return summary
    client = connect(store)
    require(client.mailbox == account, "Mailbox changed.")
    fresh = [(item, client.get_message(item["id"])) for item in saved]
    with store.tx(write=apply) as db:
        graph.active(db)
        require(setting(db, "mailbox") == account, "Mailbox changed.")
        for item, msg in fresh:
            mid = item["id"]
            if not (
                msg
                and msg.get("sender_verified") is True
                and recipient_matches(msg, account)
                and all(
                    msg.get(k) == item[k]
                    for k in ("id", "thread_id", "sender", "received_at", "subject", "body")
                )
                and mail_rules.classify(msg) == "rejection"
                and one(db, pending + " AND m.id=?", (mid,))
            ):
                continue
            match = mail_rules.correlate(msg, history(db, msg["thread_id"]))
            if not match.current or not match.job_id:
                continue
            app = jobs.application(db, match.job_id)
            attempt = jobs.outstanding(db, match.job_id)
            if (
                not app["applied_at"]
                or app["stage"] != "applied"
                or (attempt and attempt["state"] != "confirmed")
            ):
                continue
            summary["matched"] += 1
            if not apply:
                continue
            db.execute(
                "UPDATE mail_messages SET verified=1,matched_job_id=?,receipt_job_id=NULL WHERE id=?",
                (match.job_id, mid),
            )
            outcomes.attach(db, match.job_id, mid, "rejection", "rules")
            graph.transition(db, item["node_id"], "done", reason="Matched a verified rejection.")
            db.execute("DELETE FROM pending_labels WHERE message_id=?", (mid,))
            mail_labels.enqueue(db, mid, "rejection")
            summary["corrected"] += 1
        if summary["corrected"] and mail_labels.enabled(db):
            save_setting(db, "mail_requested", True)
    return summary


@tool()
def recover_recent_alerts(store, apply: bool = False):
    """Find verified alerts missed in the last two days. Never reset the cursor or rewrite history."""
    with store.tx(write=False) as db:
        graph.active(db)
        account = setting(db, "mailbox")
        require(account and mail_labels.enabled(db), "Connect Gmail and enable labels first.")
    reader = connect(store)
    require(reader.mailbox == account, "Mailbox changed.")
    since = now() - 2 * DAY
    candidates = reader.recent_alert_candidates(since, mail_labels.NAMES["alert"])
    missing = labeled = queued = unverified = 0
    with store.tx(write=apply) as db:
        graph.active(db)
        require(mail_labels.enabled(db) and setting(db, "mailbox") == account, "Label access changed.")
        for message in candidates:
            mid = message["id"]
            if (
                message["received_at"] < since
                or mail_rules.classify(message) != "alert"
                or one(db, "SELECT 1 FROM verification_mail WHERE id=?", (mid,))
            ):
                continue
            if not verified_for_label(message, "alert") or not recipient_matches(message, account):
                unverified += 1
                continue
            if message.get("alert_labeled"):
                labeled += 1
                continue
            existing = one(
                db,
                "SELECT category FROM mail_messages WHERE id IN (?,?)",
                (mid, mail_rules.legacy_mail_id(mid)),
            )
            if existing and existing["category"] != "alert":
                continue
            missing += 1
            if apply and not one(db, "SELECT 1 FROM pending_labels WHERE message_id=?", (mid,)):
                if existing:
                    mail_labels.enqueue(db, mid, "alert")
                    queued += 1
                    continue
                db.execute("SAVEPOINT repair_alert")
                ingest(db, message)
                if one(
                    db, "SELECT 1 FROM pending_labels WHERE message_id=? AND category='alert'", (mid,)
                ):
                    queued += 1
                else:
                    db.execute("ROLLBACK TO repair_alert")
                db.execute("RELEASE repair_alert")
        if queued:
            save_setting(db, "mail_requested", True)
    return {
        "checked": len(candidates),
        "missing": missing,
        "labeled": labeled,
        "queued": queued,
        "unverified": unverified,
    }


def due(store):
    with store.tx(write=False) as db:
        return (
            not setting(db, "paused")
            and not setting(db, "restored")
            and (
                setting(db, "mail_requested", False)
                or scheduler.schedule(db).inbox
                and setting(db, "mail_due", 0) <= now()
            )
        )


def acquire(db):
    graph.active(db)
    graph.expire(db)
    if one(db, "SELECT 1 FROM nodes WHERE resource='gmail:read' AND state='running'"):
        return None
    run, _ = graph.start(db, "gmail", key(), {}, budget=1)
    node = graph.add(db, run, "sync_inbox", "gmail", resource="gmail:read", max_failures=1)
    return graph.claim(db, "mail-worker", node_id=node, ttl=900)


@tool()
def inbox_status(store):
    with store.tx(write=False) as db:
        return {
            **setting(db, "mail_status", {"state": "idle"}),
            "scheduled": scheduler.schedule(db).inbox,
            "last_success": setting(db, "mail_success"),
            "next_check": setting(db, "mail_due"),
            "label_state": setting(db, "label_state", "idle") if mail_labels.enabled(db) else "off",
            "label_pending": one(db, "SELECT count(*) FROM pending_labels")[0],
            "pending": one(db, "SELECT count(*) FROM mail_messages WHERE review=1")[0],
        }


def check_page(db, lease, scheduled, cursor, position, reader):
    graph.owned(db, lease["id"], lease["token"])
    require(not scheduled or scheduler.schedule(db).inbox, "Mail monitoring paused.")
    require(setting(db, "mail_cursor") == cursor, "Mailbox cursor changed.")
    require(
        reader.mailbox
        and reader.mailbox == position.get("mailbox")
        and reader.mailbox == setting(db, "mailbox", reader.mailbox),
        "Mailbox identity changed.",
    )


def prepare_page(db, page, mailbox):
    pending = {}
    if setting(db, "guided", False):
        for message in page:
            mid = message["id"]
            if (
                mid not in pending
                and message.get("sender_verified") is True
                and recipient_matches(message, mailbox)
                and not seen(db, mid)
            ):
                request = mail_intelligence.prepare(db, message, history(db, message["thread_id"]))
                if request:
                    pending[mid] = request
    return pending


def ask_mail(store, lease, request, scheduled, cursor, position, reader):
    if not request.prompt:
        return mail_intelligence.Advice(withheld=True)
    with store.tx() as db:
        check_page(db, lease, scheduled, cursor, position, reader)
        if setting(db, "mail_retry_after", 0) > now():
            return mail_intelligence.Advice(deferred=True)
        db.execute("UPDATE nodes SET expires=? WHERE id=?", (now() + 900, lease["id"]))
    try:
        return request.ask(store, lease["run_id"])
    except (Problem, OSError):
        with store.tx() as db:
            check_page(db, lease, scheduled, cursor, position, reader)
            pause = setting(db, "usage_pause:" + lease["run_id"], {})
            save_setting(db, "mail_retry_after", max(now() + 300, pause.get("resets_at") or 0))
        return mail_intelligence.Advice(deferred=True)
    except ValueError:
        return mail_intelligence.Advice()


_DEFERRED = """SELECT m.*, n.payload FROM mail_messages m JOIN nodes n ON n.id=m.node_id
    JOIN runs r ON r.id=n.run_id WHERE n.state='waiting_dot' AND n.step='review_mail'
    AND r.control='active' AND r.used=0 AND m.review AND m.verified AND m.linked_by IS NULL
    AND m.job_id IS NULL AND m.conversation_id IS NULL AND json_extract(n.payload,'$.deferred_mail') IS NOT NULL"""


def retry_deferred(store, lease, scheduled, cursor, reader):
    with store.tx(write=False) as db:
        if not cursor or not setting(db, "guided") or setting(db, "mail_retry_after", 0) > now():
            return
        check_page(db, lease, scheduled, cursor, cursor, reader)
        pending = rows(db, _DEFERRED + " ORDER BY m.received_at LIMIT 3")
    for item in pending:
        mid = item["id"]
        message = {**item, "sender_verified": True}
        payload = json.loads(item["payload"])
        with store.tx(write=False) as db:
            if (
                not setting(db, "guided")
                or payload["deferred_mail"] != mail_identity(reader.mailbox, item)
                or not one(db, _DEFERRED + " AND m.id=?", (mid,))
            ):
                continue
            request = mail_intelligence.prepare(db, message, history(db, item["thread_id"]))
        advice = (
            ask_mail(store, lease, request, scheduled, cursor, cursor, reader)
            if request
            else mail_intelligence.Advice()
        )
        if advice.deferred:
            break
        with store.tx() as db:
            check_page(db, lease, scheduled, cursor, cursor, reader)
            original = one(db, _DEFERRED + " AND m.id=?", (mid,))
            if not original or dict(original) != item or not setting(db, "guided"):
                continue
            del payload["deferred_mail"]
            if accepts(db, message, item["category"], advice):
                kind = payload["category"] = advice.category
                match = mail_intelligence.supported(db, message, history(db, item["thread_id"]), advice)
                db.execute(
                    "UPDATE mail_messages SET category=?,matched_job_id=? WHERE id=?",
                    (kind, match.job_id, mid),
                )
                if match.job_id:
                    review = kind == "followup" and mail_rules.followup_needs_reply(message)
                    outcomes.attach(db, match.job_id, mid, kind, "codex", review=review)
                    if not review:
                        graph.transition(
                            db, item["node_id"], "done", reason="Matched deferred correspondence."
                        )
                elif advice.job_id:
                    payload["suggested_job"] = advice.job_id
                mail_labels.enqueue(
                    db,
                    mid,
                    "recruiter_opportunity" if kind == "recruiter" and not match.job_id else kind,
                )
            db.execute("UPDATE nodes SET payload=? WHERE id=?", (dump(payload), item["node_id"]))


def sync_once(store, *, client=None, scheduled=False):
    with store.tx() as db:
        if scheduled and setting(db, "mail_requested"):
            save_setting(db, "mail_requested", False)
            scheduled = False
        if scheduled and not scheduler.schedule(db).inbox:
            return {"state": "disabled"}
        if not (lease := acquire(db)):
            return {"state": "busy"}
        cursor = setting(db, "mail_cursor")
        last = setting(db, "mail_success")
        since = setting(db, "mail_since") or max(0, (last - DAY if last else now() - 30 * DAY))
        save_setting(db, "mail_since", since)
        save_setting(db, "mail_status", {"state": "reading", "at": now()})
    count = 0
    state = "catching_up"
    try:
        reader = client or connect(store)
        for page, position in islice(reader.sync(cursor, page_size=20, since=since), 5):
            page = sorted(page, key=lambda m: m["received_at"])
            with store.tx(write=False) as db:
                check_page(db, lease, scheduled, cursor, position, reader)
                pending = prepare_page(db, page, reader.mailbox)
            advice = {
                mid: ask_mail(store, lease, request, scheduled, cursor, position, reader)
                for mid, request in pending.items()
            }
            with store.tx() as db:
                check_page(db, lease, scheduled, cursor, position, reader)
                save_setting(db, "mailbox", reader.mailbox)
                received = sum(ingest(db, m, advice=advice.get(m["id"])) for m in page)
                db.execute("DELETE FROM verification_mail WHERE received_at<?", (now() - 900,))
                db.execute("UPDATE nodes SET expires=? WHERE id=?", (now() + 900, lease["id"]))
                save_setting(db, "mail_cursor", position)
                count += received
                cursor = position
        if (
            cursor
            and cursor["phase"] == "history"
            and not cursor.get("page_token")
            and not cursor.get("history_pending")
        ):
            state = "ok"
        retry_deferred(store, lease, scheduled, cursor, reader)
    except gmail.GmailError as exc:
        state = "auth_required" if exc.status in {401, 403} else "retry"
    except (KeyError, TypeError, ValueError, OSError):
        state = "retry"
    if state in {"ok", "catching_up"}:
        mail_labels.flush(store, lease, scheduled, connect)
    with store.tx() as db:
        try:
            graph.owned(db, lease["id"], lease["token"], check_active=False)
        except Problem:
            return {"state": "interrupted"}
        result = {"state": state, "at": now(), "received": count}
        valid = state in {"ok", "catching_up"}
        if state == "ok":
            save_setting(db, "mail_success", now())
            save_setting(db, "mail_since", None)
        failures = 0 if valid else setting(db, "mail_failures", 0) + 1
        save_setting(db, "mail_failures", failures)
        wait = {
            "ok": scheduler.schedule(db).inbox_minutes * 60,
            "catching_up": 5,
            "auth_required": 1800,
            "retry": min(1800, 15 * 2 ** min(7, failures)),
        }[state]
        save_setting(db, "mail_due", now() + wait)
        save_setting(db, "mail_status", result)
        graph.transition(
            db,
            lease["id"],
            "done" if valid else "failed",
            reason="" if valid else state,
            checkpoint=result,
        )
        event(db, "mail_checked", lease["run_id"], state=state, received=count)
        return result


@tool()
def check_inbox(store):
    with store.tx() as db:
        graph.active(db)
        require((store.root / "gmail-read.dpapi").is_file(), "Connect Gmail read access first.")
        previous = setting(db, "mail_status", {})
        require(previous.get("at", 0) <= now() - 30, "A recent check is already recorded.")
        save_setting(db, "mail_requested", True)
        return {"requested": True}


@tool(owner=True)
def list_mail(store, review: bool = False, job_id: str | None = None, before: int | None = None):
    with store.tx(write=False) as db:
        if job_id:
            job_id = application_paths.current_job(db, job_id)
        items = rows(
            db,
            """SELECT rowid position,*,
                (SELECT json_extract(n.payload,'$.suggested_job') FROM nodes n
                 WHERE n.id=mail_messages.node_id) suggested_job,
                (SELECT json_extract(n.checkpoint,'$.note') FROM nodes n
                 WHERE n.id=mail_messages.node_id AND n.step='review_mail' AND n.state='done') review_note,
                EXISTS(SELECT 1 FROM proofs p WHERE p.kind='gmail'
                 AND p.ref=mail_messages.id AND p.job_id=mail_messages.job_id) receipt_proven FROM mail_messages
             WHERE (NOT ? OR review) AND (? IS NULL OR job_id=? OR
                    job_id=(SELECT origin_job_id FROM applications WHERE job_id=?)) AND
                   (? IS NULL OR (received_at,rowid)<(SELECT received_at,rowid FROM mail_messages WHERE rowid=?))
             ORDER BY received_at DESC,rowid DESC LIMIT 100""",
            (review, job_id, job_id, job_id, before, before),
        )
        pending = any(item["review"] for item in items)
        attempts = application_history(db, attempts_only=True) if pending else []
        for item in items:
            if item["linked_by"] == "career_desk" and (not item["sender"] or not item["subject"]):
                item["subject"] = {
                    "receipt": "Application confirmation",
                    "interview": "Interview correspondence",
                    "rejection": "Application decision",
                    "assessment": "Assessment",
                }.get(item["category"], "Application correspondence")
            item["links"] = json.loads(item["links"])
            item["review_reason"] = mail_rules.review_reason(item, attempts) if item["review"] else None
            item["can_acknowledge"] = bool(item["review"] and outcomes.can_acknowledge(db, item))
            suggestion = item.pop("suggested_job")
            if item["review"] and suggestion:
                job = next((j for j in attempts if j["id"] == suggestion), None)
                if job:
                    item["review_reason"] = (
                        f"Codex suggested {job['title']} at {job['company']}. Verify the match."
                    )
        return items


def review_excerpt(msg):
    excerpt = re.sub(
        r"(?<!\S)\S*@\S+|https?://\S+|\+?\d[ ()-]*(?:\d[ ()-]*){8,}",
        "[omitted]",
        msg["subject"] + "\n" + msg["body"],
        flags=re.I,
    )
    return {
        "excerpt": excerpt[:600],
        "truncated": len(excerpt) > 600 or len(msg["body"]) >= 40000,
    }


@tool()
def review_mail_context(store, node_id: str, token: str):
    with store.tx(write=False) as db:
        node = graph.owned(db, node_id, token)
        require(node["step"] == "review_mail", "Claim a mail review first.")
        msg = one(db, "SELECT * FROM mail_messages WHERE node_id=? AND review=1", (node_id,))
        require(msg, "Message already handled.")
        return {
            "category": msg["category"],
            "sender_domain": msg["sender"].partition("@")[2],
            "verified": bool(msg["verified"]),
            **review_excerpt(msg),
            "received": msg["received_at"],
        }


@tool(owner=True)
def issuer_rules(store):
    with store.tx(write=False) as db:
        return setting(db, "issuers", {})


@tool(owner=True)
def set_issuers(store, company: str, issuers: list[str]):
    employer = jobs.employer_id(company)
    require(employer and len(issuers) <= 20, "Check the employer name and approved issuers.")
    allowed = sorted({i.casefold().strip() for i in issuers})
    for issuer in allowed:
        require(
            mail_rules.address(issuer) == issuer
            and issuer
            or re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", issuer),
            "Use an exact sender or domain.",
        )
    with store.tx() as db:
        mappings = setting(db, "issuers", {})
        if allowed:
            mappings[employer] = allowed
        else:
            mappings.pop(employer, None)
        save_setting(db, "issuers", mappings)
        event(db, "issuer_rules_updated", employer)
        return mappings


def bound_challenge(db, job_id, mid):
    graph.active(db)
    message = one(db, "SELECT * FROM verification_mail WHERE id=? AND consumed IS NULL", (mid,))
    require(message and message["received_at"] >= now() - 900, "This verification is unavailable.")
    job = jobs.job_data(db, job_id)
    employer = jobs.employer_id(job["company"])
    allowed = setting(db, "issuers", {}).get(employer, [])
    sender = message["sender"]
    issuer = next((v for v in (sender, sender.rpartition("@")[2]) if v in allowed), None)
    require(issuer, "Verify this issuer with the employer before proceeding.")
    address = mail_rules.address(setting(db, "profile", {}).get("email", ""))
    require(address and setting(db, "mailbox") == address, "Confirm the application recipient.")
    recent = rows(
        db,
        """SELECT a.job_id,coalesce(a.attempted_at,n.updated) started FROM applications a
             JOIN jobs j ON j.id=a.job_id LEFT JOIN nodes n ON n.id=a.node_id
             WHERE j.employer=? AND a.stage IN ('awaiting_confirmation','verification','in_progress')
             AND a.stopped=0 AND a.hold IS NULL AND coalesce(a.attempted_at,n.updated) BETWEEN ? AND ?""",
        (employer, now() - 900, message["received_at"]),
    )
    require(
        len(recent) == 1 and recent[0]["job_id"] == job_id, "A unique recent application is required."
    )
    return {
        "issuer": issuer,
        "recipient": address,
        "employer": job["company"],
        "attempted_at": recent[0]["started"],
    }


def verification(store, job_id, message_id, *, client=None):
    with store.tx(write=False) as db:
        criteria = bound_challenge(db, job_id, message_id)
    try:
        reader = client or connect(store)
        require(reader.mailbox == criteria["recipient"], "Check Gmail access.")
        code = reader.verification_code(message_id, **criteria, now=now())
    except gmail.GmailError:
        raise Problem("Check Gmail access and retry verification.") from None
    require(code, "Could not verify a unique code for this application.")
    with store.tx() as db:
        require(bound_challenge(db, job_id, message_id) == criteria, "Verification criteria changed.")
        db.execute("UPDATE verification_mail SET consumed=? WHERE id=?", (now(), message_id))
    return {"code": code}


@tool(owner=True)
def verification_messages(store, job_id: str):
    with store.tx(write=False) as db:
        available = []
        for msg in rows(
            db,
            "SELECT id,sender,received_at FROM verification_mail WHERE consumed IS NULL ORDER BY received_at DESC LIMIT 10",
        ):
            try:
                bound_challenge(db, job_id, msg["id"])
            except Problem:
                continue
            available.append(msg)
        return available


@tool(owner=True)
def read_verification(store, job_id: str, message_id: str):
    return verification(store, job_id, message_id)
