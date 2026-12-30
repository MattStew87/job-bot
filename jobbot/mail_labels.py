"""Add only Job Bot labels to individual messages after a committed inbox page."""

from . import gmail, graph, scheduler
from .db import now, require, rows, save_setting, setting

NAMES = {
    "verification": "Confirmation codes",
    "receipt": "Applications",
    "interview": "Follow-ups",
    "followup": "Follow-ups",
    "assessment": "Follow-ups",
    "recruiter": "Follow-ups",
    "recruiter_opportunity": "Recruiter opportunities",
    "rejection": "Rejections",
    "alert": "Job alerts",
    "offer": "Offers",
    "networking": "Networking",
}


def enabled(db):
    return setting(db, "permissions", {}).get("labels") is True


def approved_issuer(db, sender):
    return any(
        sender in rules or sender.rpartition("@")[2] in rules
        for rules in setting(db, "issuers", {}).values()
    )


def enqueue(db, mid, kind, expires=None):
    if kind in NAMES and enabled(db):
        db.execute("INSERT OR IGNORE INTO pending_labels VALUES(?,?,?)", (mid, kind, expires))


def flush(store, lease, scheduled, connect):
    def check():
        with store.tx(write=False) as db:
            graph.owned(db, lease["id"], lease["token"])
            require(enabled(db) and setting(db, "mailbox") == account, "Label permission changed.")
            require(not scheduled or scheduler.schedule(db).inbox, "Mail monitoring paused.")

    with store.tx() as db:
        if not enabled(db):
            return
        account = setting(db, "mailbox")
        db.execute("DELETE FROM pending_labels WHERE expires<=?", (now(),))
        queue = rows(db, "SELECT * FROM pending_labels ORDER BY expires IS NULL,rowid LIMIT 100")
        if not queue:
            save_setting(db, "label_state", "ok")
            return
    state = "ok"
    try:
        check()
        client = connect(store, gmail.LABEL_SCOPE)
        require(account and account == client.mailbox, "Mailbox changed.")
        known = client.label_ids()
        for item in queue:
            mid = item["message_id"]
            try:
                if not item["expires"] or item["expires"] > now():
                    client.add_label(mid, NAMES[item["category"]], known, check)
            except gmail.GmailError as error:
                if error.status != 404:
                    raise
            with store.tx() as db:
                db.execute("DELETE FROM pending_labels WHERE message_id=?", (mid,))
    except gmail.GmailError as error:
        state = "auth_required" if error.status in {401, 403} else "retry"
    except (KeyError, TypeError, ValueError, OSError):
        state = "retry"
    with store.tx() as db:
        save_setting(db, "label_state", state)
