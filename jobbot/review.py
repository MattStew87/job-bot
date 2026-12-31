"""Owner review binds qualifications to one exact opening without creating reusable form answers."""

import json
from typing import Literal

from pydantic import Field

from . import graph, jobs, outreach
from .commands import Input, tool
from .config import fingerprint
from .db import dump, event, now, one, require, setting
from .discovery import opening_assessment, schedule_opening
from .knowledge import VERIFICATION
from .postings import ats_posting, identities


def context(db, app, job):
    job_id = app["job_id"]
    scope = jobs.evidence_scope(db, job_id, job)
    facts = jobs.evidence(db, job_id, scope)
    clarification = jobs.evidence(db, job_id, scope, clarification=True)
    node = one(
        db,
        """SELECT n.state,r.control,(SELECT max(id) FROM transitions WHERE node_id=n.id) AS step
           FROM nodes n JOIN runs r ON n.run_id=r.id WHERE n.id=?""",
        (app["node_id"],),
    )
    interrupted = bool(node and node["state"] == "blocked")
    assessment = (
        opening_assessment(db, job_id, job)
        if setting(db, "guided", False) and not job.get("manual")
        else None
    )
    editable = (
        (
            app["stage"] in {"review", "held", "ready", "recovery", "verification", "needs_answer"}
            or app["stage"] == "in_progress"
            and interrupted
        )
        and not (app["stopped"] or app["applied_at"] or jobs.outstanding(db, job_id))
        and (
            not node
            or (
                node["state"] not in graph.TERMINAL | {"running", "waiting_receipt"}
                and node["control"] in {"active", "paused"}
            )
        )
    )
    return {
        "revision": fingerprint(
            [
                scope,
                facts,
                clarification,
                setting(db, "rank:" + job_id),
                app["stage"],
                app["review_required"],
                app["node_id"],
                job.get("trusted_source"),
                node["step"] if node else None,
            ]
        ),
        "evidence": facts,
        "clarifications": clarification,
        "assessment": dict(assessment) if assessment else None,
        "editable": bool(editable),
        "check_browser": interrupted or app["stage"] == "verification",
        "changes": [
            {"fields": json.loads(row["fields"]), "created": row["created"]}
            for row in db.execute(
                "SELECT fields,created FROM posting_changes WHERE job_id=? ORDER BY id DESC LIMIT 10",
                (job_id,),
            )
        ],
    }


def editable_posting(db, job_id, revision, previous_browser_stopped):
    app = jobs.application(db, job_id)
    job = jobs.job_data(db, job_id)
    review = context(db, app, job)
    require(review["revision"] == revision, "The opening or evidence changed. Review it again.")
    require(review["editable"], "Review an open, idle application before any submission attempt.")
    require(
        not review["check_browser"] or previous_browser_stopped,
        "Confirm the previous browser stopped first.",
    )
    return app, job, review


def return_for_review(db, app):
    db.execute(
        "UPDATE applications SET review_required=1,updated=? WHERE job_id=?", (now(), app["job_id"])
    )
    if app["stage"] in {"held", "review"}:
        return
    graph.transition(
        db, app["node_id"], "waiting_person", reason="Review the updated opening before queuing."
    )
    db.execute(
        "UPDATE applications SET stage='review',blocker=NULL,updated=? WHERE job_id=?",
        (now(), app["job_id"]),
    )


@tool(owner=True)
def set_requirement_evidence(
    store,
    job_id: str,
    revision: str,
    question: str,
    note: str | None,
    previous_browser_stopped: bool = False,
    clarification: bool = False,
):
    with store.tx() as db:
        app, job, review = editable_posting(db, job_id, revision, previous_browser_stopped)
        if note is None:
            facts = review["clarifications"] if clarification else review["evidence"]
            require(question in facts, "No current evidence for this requirement.")
            db.execute(
                """UPDATE requirement_evidence SET retired=?
                       WHERE job_id=? AND question=? AND retired IS NULL""",
                (now(), job_id, question),
            )
        else:
            note = note.strip()
            require(
                0 < len(note) <= 1500 and not VERIFICATION.search(note),
                "Enter a short factual note without verification details.",
            )
            grade = jobs.evaluate_job(db, jobs.normalize_job(job), job_id)
            if clarification:
                require(
                    setting(db, "guided", False)
                    and not job.get("manual")
                    and (
                        question in grade.get("model_questions", [])
                        or question in review["clarifications"]
                    )
                    and question not in grade["confirmable"],
                    "Choose a current missing fact for reassessment.",
                )
            else:
                require(question in grade["confirmable"], "Choose a current personal requirement.")
            db.execute(
                """UPDATE requirement_evidence SET retired=?
                   WHERE job_id=? AND question=? AND retired IS NULL""",
                (now(), job_id, question),
            )
            db.execute(
                """INSERT INTO requirement_evidence(job_id,scope,question,note,created,clarification)
                       VALUES(?,?,?,?,?,?)""",
                (job_id, jobs.evidence_scope(db, job_id, job), question, note, now(), clarification),
            )
        if app["stage"] != "review" or not setting(db, "guided", False):
            return_for_review(db, app)
        result = jobs.refresh_grade(db, job_id)
        schedule_opening(db, job_id)
        if clarification:
            event(db, "qualification_clarified" if note else "clarification_withdrawn", job_id)
        else:
            event(db, "requirement_confirmed" if note else "requirement_withdrawn", job_id)
        return result


class PostingChanges(Input):
    url: str = ""
    apply_url: str = ""
    requisition: str = Field("", max_length=150)
    description: str = ""
    location: str = Field("", max_length=500)
    arrangement: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    salary_min: int | None = Field(None, ge=0)
    salary_max: int | None = Field(None, ge=0)
    expires: str = Field("", max_length=60)


def corrected_terms(previous, changes, distinct):
    fields = changes.model_dump(exclude_unset=True)
    for k, v in fields.items():
        if isinstance(v, str):
            fields[k] = v.strip()
    revised = {**previous, **fields}
    if "requisition" in fields and previous.get("requisition"):
        require(
            previous["requisition"] == fields["requisition"], "Keep the original requisition number."
        )
    if "expires" in fields:
        require(fields["expires"], "Provide a verified expiration date.")
        revised.pop("expiry_unverified", None)
    if distinct:
        require(previous.get("possible_repost"), "This posting is not marked as a possible repost.")
        revised.pop("possible_repost")
    revised = jobs.normalize_job(revised)
    require(
        not revised.get("closed") and not revised.get("expiry_unverified"),
        "Verify that this opening is current.",
    )
    low, high = revised.get("salary_min"), revised.get("salary_max")
    require(low is None or high is None or low <= high, "The salary range is reversed.")
    ids = {
        ats_posting(item[key])
        for item in (previous, revised)
        for key in ("url", "apply_url")
        if item.get(key)
    }
    ids.discard(None)
    require(len(ids) <= 1, "The new link points to another application system or opening.")
    require(not revised.get("manual") or previous.get("manual"), "Add a manual opening separately.")
    edited = sorted(k for k in set(fields) | {"possible_repost"} if previous.get(k) != revised.get(k))
    require(edited, "No posting details changed.")
    revised["trusted_source"] = False
    revised.pop("owner_reviewed", None)
    return revised, edited


@tool(owner=True)
def correct_posting(
    store,
    job_id: str,
    revision: str,
    changes: PostingChanges,
    same_opening: bool,
    distinct_opening: bool = False,
    previous_browser_stopped: bool = False,
):
    require(same_opening, "Verify the employer, title and opening against the original posting.")
    with store.tx() as db:
        app, previous, _ = editable_posting(db, job_id, revision, previous_browser_stopped)
        revised, edited = corrected_terms(previous, changes, distinct_opening)
        keys = set(jobs.aliases(revised))
        if revised.get("apply_url"):
            keys.update(identities({"url": revised["apply_url"]}))
        require(
            jobs.identity_match(db, keys) in (None, job_id),
            "A link or requisition belongs to another opening.",
        )
        for alias in sorted(keys):
            db.execute("INSERT OR IGNORE INTO identities VALUES(?,?)", (alias, job_id))
        db.execute(
            """INSERT INTO posting_changes(job_id,fields,previous,revision,created)
                   VALUES(?,?,?,?,?)""",
            (job_id, dump(edited), dump(previous), fingerprint(jobs.terms(revised)), now()),
        )
        jobs.retire_posting_evidence(db, job_id)
        db.execute("UPDATE jobs SET data=?,updated=? WHERE id=?", (dump(revised), now(), job_id))
        db.execute(
            """INSERT INTO sightings VALUES(?,?,?,?,?) ON CONFLICT(job_id,source,url)
                   DO UPDATE SET last_seen=excluded.last_seen""",
            (job_id, "owner", revised["url"], now(), now()),
        )
        return_for_review(db, app)
        outreach.revoke_pending(db, job_id=job_id)
        result = jobs.refresh_grade(db, job_id)
        schedule_opening(db, job_id)
        event(db, "posting_corrected", job_id, fields=edited)
        return result
