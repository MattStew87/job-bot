"""Keep source messages, outcome history and the current application view in sync."""

from datetime import datetime
from typing import Literal

from . import applications, graph, jobs
from .commands import tool
from .db import event, key, now, one, require, rows

Category = Literal[
    "receipt", "assessment", "interview", "followup", "rejection", "offer", "recruiter", "alert", "other"
]
Interview = Literal["needs_scheduling", "scheduled", "awaiting_outcome"]
STAGES = {
    "interview": "interview",
    "rejection": "rejected",
    "offer": "offer",
    "closed": "closed",
    "applied": "applied",
}


def baseline(db, job_id):
    db.execute(
        """INSERT OR IGNORE INTO mail_baselines
            SELECT job_id,stage,applied_at,interview_stage,interview_at FROM applications WHERE job_id=?""",
        (job_id,),
    )


def recompute(db, job_id):
    app = jobs.application(db, job_id)
    original = one(db, "SELECT * FROM mail_baselines WHERE job_id=?", (job_id,))
    if not original:
        return
    if app["applied_at"]:
        stage = (
            original["stage"]
            if original["stage"] in {"offer", "rejected", "interview", "closed"}
            else "applied"
        )
    elif jobs.outstanding(db, job_id):
        stage = "awaiting_confirmation"
    else:
        stage = original["stage"]
    interview, at = original["interview_stage"], original["interview_at"]
    for update in rows(
        db, "SELECT * FROM outcome_events WHERE job_id=? AND active=1 ORDER BY at,id", (job_id,)
    ):
        kind = update["kind"]
        if kind == "applied" and not app["applied_at"]:
            continue
        if kind not in STAGES:
            continue
        if kind == "interview":
            if update["interview_stage"]:
                interview, at = update["interview_stage"], update["interview_at"]
            elif stage != "interview" or interview == "awaiting_outcome":
                interview, at = "needs_scheduling", None
        stage = STAGES[kind]
    db.execute(
        """UPDATE applications SET stage=?,interview_stage=?,interview_at=?,updated=? WHERE job_id=?""",
        (stage, interview, at, now(), job_id),
    )
    if stage in {"interview", "offer", "closed", "rejected"} and app["node_id"]:
        node = one(db, "SELECT state FROM nodes WHERE id=?", (app["node_id"],))
        if node["state"] not in graph.TERMINAL and node["state"] != "waiting_receipt":
            graph.transition(
                db, app["node_id"], "waiting_receipt", reason="Check correspondence before resuming."
            )


def attach(db, job_id, message_id, category, by, *, review=False):
    msg = one(db, "SELECT * FROM mail_messages WHERE id=?", (message_id,))
    app = jobs.application(db, job_id)
    latest = one(db, "SELECT MAX(dispatched) FROM attempts WHERE job_id=?", (job_id,))[0]
    start = max(latest or 0, app["attempted_at"] or 0, app["applied_at"] or 0)
    if app["origin_job_id"] and category != "receipt":
        start = max(start, jobs.application(db, app["origin_job_id"])["applied_at"] or 0)
    current = not review and start and start <= msg["received_at"]
    confirms = (
        current
        and not app["origin_job_id"]
        and category == "receipt"
        and msg["receipt_job_id"] == job_id
    )
    outcome = current and (category in STAGES or category == "assessment")
    if confirms or outcome:
        baseline(db, job_id)
    db.execute(
        "UPDATE mail_messages SET job_id=?,category=?,review=?,linked_by=? WHERE id=?",
        (job_id, category, review, by, message_id),
    )
    if confirms:
        applications.confirm(
            db,
            job_id,
            "gmail",
            message_id,
            {"thread_id": msg["thread_id"], "matched_by": by},
            msg["received_at"],
        )
    if outcome:
        db.execute(
            """INSERT INTO outcome_events(job_id,kind,message_id,at) VALUES(?,?,?,?)""",
            (job_id, category, message_id, msg["received_at"]),
        )
        event(db, "mail_" + category, job_id, message_id=message_id)
    if confirms or (outcome and category in STAGES):
        recompute(db, job_id)
    event(db, "message_linked", job_id, message_id=message_id, by=by)


def retract(db, msg):
    former = msg["job_id"]
    outcome = db.execute(
        "UPDATE outcome_events SET active=0 WHERE message_id=? AND active=1", (msg["id"],)
    ).rowcount
    proof = db.execute(
        "UPDATE proofs SET kind='retracted',ref=? WHERE kind='gmail' AND ref=? AND job_id=?",
        (key(), msg["id"], former),
    ).rowcount
    if proof:
        baseline_row = one(db, "SELECT applied_at FROM mail_baselines WHERE job_id=?", (former,))
        remaining = one(db, "SELECT 1 FROM proofs WHERE job_id=? AND kind<>'retracted'", (former,))
        if not remaining and baseline_row and not baseline_row["applied_at"]:
            app = jobs.application(db, former)
            pending = jobs.outstanding(db, former)
            if pending:
                db.execute(
                    "UPDATE attempts SET state='uncertain',resolved=NULL WHERE id=?", (pending["id"],)
                )
            else:
                db.execute(
                    """INSERT INTO attempts(id,job_id,node_id,state,stamp,created,dispatched)
                        VALUES(?,?,?,'uncertain','retracted',?,?)""",
                    (key(), former, app["node_id"], now(), app["attempted_at"] or msg["received_at"]),
                )
            db.execute(
                """UPDATE applications SET applied_at=NULL,attempted_at=coalesce(attempted_at,?),
                     stage='awaiting_confirmation',blocker='Receipt link corrected. Verify the previous attempt.' WHERE job_id=?""",
                (msg["received_at"], former),
            )
            if app["node_id"]:
                graph.transition(
                    db, app["node_id"], "waiting_receipt", reason="Owner corrected a receipt link."
                )
    if proof or outcome:
        recompute(db, former)
    event(db, "message_unlinked", former, message_id=msg["id"])


def can_acknowledge(db, msg):
    if not msg["job_id"] or msg["category"] == "followup":
        return msg["category"] != "networking"
    app = jobs.application(db, msg["job_id"])
    return bool(
        app["applied_at"]
        or app["stopped"]
        and app["stage"] in {"skipped", "closed", "applied", "interview", "offer", "rejected"}
    )


@tool(owner=True)
def finish_mail_review(store, message_id: str, job_id: str | None, category: Category):
    """Acknowledge the displayed review without changing any link, evidence or application."""
    with store.tx() as db:
        msg = one(db, "SELECT * FROM mail_messages WHERE id=? AND review=1", (message_id,))
        require(
            msg and (msg["job_id"], msg["category"]) == (job_id, category) and can_acknowledge(db, msg),
            "This message changed. Refresh your inbox.",
        )
        db.execute("UPDATE mail_messages SET review=0 WHERE id=?", (message_id,))
        if msg["node_id"]:
            node = one(db, "SELECT state FROM nodes WHERE id=?", (msg["node_id"],))
            if node["state"] not in graph.TERMINAL:
                graph.transition(db, msg["node_id"], "done", reason="Reviewed by owner.")
        event(db, "message_reviewed", message_id)
        return {"reviewed": True}


def link_message(store, message_id: str, job_id: str | None, category: Category):
    with store.tx() as db:
        msg = one(db, "SELECT * FROM mail_messages WHERE id=?", (message_id,))
        require(msg and msg["category"] != "networking", "Choose a captured application message.")
        if msg["job_id"] and (msg["job_id"], msg["category"]) != (job_id, category):
            retract(db, msg)
        if job_id:
            if msg["review"] or (msg["job_id"], msg["category"]) != (job_id, category):
                attach(db, job_id, message_id, category, "owner")
        else:
            db.execute(
                """UPDATE mail_messages SET category=?,job_id=NULL,linked_by='owner',review=0 WHERE id=?""",
                (category, message_id),
            )
        if msg["node_id"]:
            node = one(db, "SELECT state FROM nodes WHERE id=?", (msg["node_id"],))
            if node["state"] not in graph.TERMINAL:
                graph.transition(db, msg["node_id"], "done", reason="Reviewed by owner.")
        event(db, "message_reviewed", message_id)
        return {"job_id": job_id, "category": category}


def update(db, job_id, kind, interview_stage=None, date=None):
    app = jobs.application(db, job_id)
    require(app["applied_at"] or app["attempted_at"], "Record an application receipt or attempt first.")
    require(kind != "applied" or app["applied_at"], "Confirm the receipt first.")
    baseline(db, job_id)
    latest = one(db, "SELECT max(at) FROM outcome_events WHERE job_id=?", (job_id,))[0]
    db.execute(
        """INSERT INTO outcome_events(job_id,kind,interview_stage,interview_at,at)
               VALUES(?,?,?,?,?)""",
        (job_id, kind, interview_stage, date, max(latest or 0, now())),
    )
    recompute(db, job_id)
    event(db, "outcome_corrected", job_id, category=kind, interview=interview_stage)
    return {"stage": jobs.application(db, job_id)["stage"]}


@tool(owner=True)
def set_interview(store, job_id: str, stage: Interview, interview_at: str | None = None):
    require(stage != "scheduled" or interview_at, "Supply a date and time for the scheduled interview.")
    if interview_at:
        parsed = datetime.fromisoformat(interview_at)
        require(parsed.tzinfo is not None, "Include the time zone.")
    with store.tx() as db:
        require(
            jobs.application(db, job_id)["stage"] == "interview",
            "Check the current interview status first.",
        )
        return update(db, job_id, "interview", stage, interview_at)


@tool(owner=True)
def set_outcome(
    store, job_id: str, stage: Literal["applied", "interview", "offer", "rejected", "closed"]
):
    with store.tx() as db:
        return update(db, job_id, "rejection" if stage == "rejected" else stage)
