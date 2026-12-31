from datetime import datetime

from . import graph
from .db import event, one, require, rows

MILESTONES = {
    "networking_hold": "Waiting for a referral",
    "hold_released": "Referral hold released",
    "application_ready": "Queued to apply",
    "application_needs_answer": "Answer requested",
    "application_questions": "Answer requested",
    "application_verification": "Verification requested",
    "job_skipped": "Skipped",
    "posting_closed": "Posting closed",
    "application_retry_authorized": "Retry queued",
    "submission_disproved": "Submission ruled out",
}
OUTCOMES = {
    "assessment": "Assessment",
    "rejection": "Rejected",
    "offer": "Offer received",
    "closed": "Closed",
    "applied": "Applied",
}
INTERVIEWS = {
    "needs_scheduling": "Needs scheduling",
    "scheduled": "Interview scheduled",
    "awaiting_outcome": "Awaiting outcome",
}


def connect_interview(store, origin_id, interview_id):
    """Relate two stopped openings without fabricating a second application or moving evidence."""
    with store.tx() as db:
        graph.active(db)
        pair = one(
            db,
            """SELECT a.origin_job_id, b.applied_at,
                      (SELECT min(at) FROM outcome_events WHERE job_id=a.job_id AND kind='interview' AND active) first_contact
               FROM applications a JOIN jobs j ON j.id=a.job_id
               JOIN jobs original ON original.employer=j.employer
               JOIN applications b ON b.job_id=original.id
               WHERE a.job_id=? AND b.job_id=? AND a.job_id<>b.job_id
                 AND a.stopped AND b.stopped AND a.stage='interview' AND b.stage='applied'
                 AND a.applied_at IS NULL AND a.attempted_at IS NULL AND b.applied_at IS NOT NULL
                 AND b.origin_job_id IS NULL AND NOT EXISTS (
                   SELECT 1 FROM applications x WHERE x.origin_job_id IN (a.job_id,b.job_id)
                   AND x.job_id<>a.job_id)""",
            (interview_id, origin_id),
        )
        require(
            pair
            and pair["origin_job_id"] in (None, origin_id)
            and pair["first_contact"]
            and pair["applied_at"] <= pair["first_contact"],
            "Check the original application and interview history.",
        )
        if not pair["origin_job_id"]:
            db.execute(
                "UPDATE applications SET origin_job_id=? WHERE job_id=?", (origin_id, interview_id)
            )
            event(db, "interview_origin_linked", interview_id, origin=origin_id)


def current_job(db, job_id):
    row = one(db, "SELECT job_id FROM applications WHERE origin_job_id=?", (job_id,))
    return row[0] if row else job_id


def timeline(db, app, origin, events, outcomes):
    dates = {}

    def add(label, at, detail=""):
        if label and at:
            dates[(label, at, detail)] = dict(at=at, label=label, detail=detail)

    def title(job_id):
        return origin["title"] if origin and job_id == origin["job_id"] else ""

    applied = app["display_applied_at"]
    if applied:
        add("Applied", applied, origin["title"] if origin else "")
    elif app["attempted_at"]:
        add("Submission attempted", app["attempted_at"])
    for item in events:
        if not applied or item["at"] <= applied:
            add(MILESTONES.get(item["kind"]), item["at"], title(item["job_id"]))
    mail = rows(
        db,
        """SELECT job_id,category kind, received_at at FROM mail_messages
                       WHERE job_id IN (?,?) AND review=0 AND category IN ('interview','assessment','offer','rejection')
                       AND linked_by='career_desk'""",
        (app["job_id"], app["origin_job_id"]),
    )
    active = [e for e in outcomes if e["active"]]
    invitations = {}
    stages = {}
    for e in sorted([*mail, *active], key=lambda e: e["at"]):
        kind, at, detail = e["kind"], e["at"], title(e["job_id"])
        if kind == "interview":
            if stage := e.get("interview_stage"):
                stages[(detail, datetime.fromtimestamp(at).date())] = (at, stage)
            else:
                invitations.setdefault(detail, at)
        elif kind != "applied" or not applied:
            add(OUTCOMES.get(kind), at, detail)
    for detail, at in invitations.items():
        add("Interview invitation", at, detail)
    for (detail, _), (at, stage) in stages.items():
        add(INTERVIEWS.get(stage), at, detail)
    if app["stage"] == "interview" and not any(not detail for detail, _ in stages):
        add(INTERVIEWS.get(app["interview_stage"]), app["updated"])
    if app["stage"] in {"rejected", "offer"}:
        label = "Rejected" if app["stage"] == "rejected" else "Offer received"
        if not any(item == label and not detail for item, _, detail in dates):
            add(label, app["updated"])
    grouped = []
    for entry in sorted(dates.values(), key=lambda e: e["at"]):
        if (
            grouped
            and entry["label"] == grouped[-1]["label"]
            and entry["detail"] == grouped[-1]["detail"]
        ):
            continue
        grouped.append(entry)
    return grouped
