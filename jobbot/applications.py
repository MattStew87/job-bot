"""Keep a browser lease separate from the durable record of an external effect."""

import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from urllib.parse import urlsplit

from . import graph, jobs, knowledge
from .commands import tool
from .config import Text, approved_resume, authorized, fingerprint, policy, preferences
from .db import dump, event, key, now, one, private_path, require, rows, setting
from .knowledge import unanswered
from .postings import canonical_url
from .scheduler import period


def limits(db, job_id, prefs):
    day = period(db)["begin"]
    history = one(
        db,
        """
        SELECT coalesce(sum(j.employer=current.employer),0) AS employer_total,
            coalesce(sum(coalesce(a.applied_at,t.dispatched,t.created)>=?),0) AS today,
            coalesce(sum(j.employer=current.employer AND coalesce(a.applied_at,t.dispatched,t.created)>=?),0) AS employer_today
        FROM applications a JOIN jobs j ON a.job_id=j.id CROSS JOIN jobs current
        LEFT JOIN attempts t ON t.job_id=a.job_id AND t.state<>'disproved'
        WHERE current.id=? AND a.job_id<>? AND (a.applied_at IS NOT NULL OR t.id IS NOT NULL)
        """,
        (day, day, job_id, job_id),
    )
    require(history["today"] < prefs["daily_target"], "Daily target reached.")
    require(history["employer_today"] < prefs["employer_daily_limit"], "Daily employer limit reached.")
    require(history["employer_total"] < prefs["employer_total_limit"], "Employer limit reached.")


def application_permission(db, job_id):
    require(authorized(db), "Application permission is off or the reviewed policy changed.")
    if setting(db, "guided", False):
        from .shortlist import authorized as shortlisted

        require(shortlisted(db, job_id), "The current shortlist has not authorized this opening.")


def selected_resume(db, job_id):
    if not setting(db, "guided", False):
        return approved_resume(db)
    rank = setting(db, "rank:" + job_id, {}) or {}
    resume = one(
        db,
        "SELECT id,name,digest,content FROM documents WHERE id=? AND kind='resume' AND approved=1",
        (rank.get("resume_id"),),
    )
    require(
        resume
        and resume["digest"] == rank.get("resume_digest")
        and hashlib.sha256(resume["content"]).hexdigest() == resume["digest"],
        "The shortlist résumé is no longer approved or its contents changed.",
    )
    return {k: resume[k] for k in ("id", "name", "digest")}


def gate(db, job_id, reservation=None, *, preview=False):
    graph.active(db)
    application_permission(db, job_id)
    app = jobs.application(db, job_id)
    require(
        not app["applied_at"] and not app["stopped"] and not app["hold"],
        "This application is stopped, held or confirmed.",
    )
    require(app["stage"] in {"ready", "in_progress", "recovery"}, "Application is not ready.")
    require(not app["review_required"], "Review the updated opening before applying.")
    require(
        not one(db, "SELECT 1 FROM mail_messages WHERE job_id=? AND review=1", (job_id,)),
        "Review the linked correspondence before applying.",
    )
    attempt = jobs.outstanding(db, job_id)
    if reservation is None:
        require(not attempt, "Reconcile the earlier attempt.")
    else:
        require(
            attempt and attempt["id"] == reservation and attempt["state"] == "reserved",
            "Reservation already consumed or changed.",
        )
    job = jobs.normalize_job(jobs.job_data(db, job_id))
    prefs = preferences(db)
    require(
        job.get("trusted_source") and not job.get("manual") and not job.get("closed"),
        "Use an approved, available posting.",
    )
    target = job.get("apply_url") or job["url"]
    require(
        app["strategy"] != "browser" or jobs.strategy(job, prefs) == "browser",
        "The local browser is no longer approved for this posting.",
    )
    if job.get("registration") and not job.get("owner_reviewed"):
        require(
            one(
                db,
                "SELECT 1 FROM sources WHERE id=? AND trusted=1 AND enabled=1",
                (job["registration"],),
            ),
            "The source is disabled or requires review.",
        )
    require(urlsplit(target).hostname in prefs["approved_hosts"], "This destination needs approval.")
    resume = selected_resume(db, job_id)
    pinned = setting(db, "guided", False) or app["stage"] == "in_progress"
    require(
        resume and (not app["resume_id"] or not pinned or resume["id"] == app["resume_id"]),
        "Check the approved résumé.",
    )
    require(not unanswered(db, job_id), "Answer all outstanding questions first.")
    grade = jobs.preview_grade(db, job, job_id) if preview else jobs.evaluate_job(db, job, job_id)
    require(
        grade["decision"] == "eligible"
        and grade["score"] >= jobs.fit_floor(db, job, prefs["min_score"]),
        "Review posting eligibility again.",
    )
    require(
        app["released"] or not jobs.hold_reason(job, grade, prefs),
        "This job now needs a referral review.",
    )
    limits(db, job_id, prefs)
    return job, dict(resume)


def lease_for(db, job_id, token):
    app = jobs.application(db, job_id)
    node = graph.owned(db, app["node_id"], token)
    require(
        node["subject"] == job_id and node["step"] == "apply" and app["stage"] == "in_progress",
        "No active application.",
    )
    application_permission(db, job_id)
    if setting(db, "guided", False):
        require(
            selected_resume(db, job_id)["id"] == app["resume_id"],
            "The pinned shortlist résumé changed.",
        )
    return node


def take(db, job_id, owner, route):
    app = jobs.application(db, job_id)
    require(app["stage"] in {"ready", "recovery"}, "Application is not available.")
    require(
        route == ("local" if app["strategy"] == "browser" else "dot"),
        "Use the current browser strategy.",
    )
    job, resume = gate(db, job_id)
    lease = graph.claim(db, owner, route=route, node_id=app["node_id"], ttl=600)
    require(lease, "Browser is unavailable. Check ownership and recovery.")
    db.execute(
        "UPDATE applications SET stage='in_progress',resume_id=?,blocker=NULL,updated=? WHERE job_id=?",
        (resume["id"], now(), job_id),
    )
    db.execute("DELETE FROM responses WHERE job_id=?", (job_id,))
    event(db, "application_claimed", job_id, route=route)
    return {
        **lease,
        "job": {
            k: job[k] for k in ("company", "title", "requisition", "url", "apply_url") if job.get(k)
        },
        "resume": resume,
    }


@tool()
def claim_application(store, job_id: str, owner: Text):
    with store.tx() as db:
        return take(db, job_id, owner, "dot")


@tool()
def get_candidate_context(store, job_id: str, token: str, fields: list[knowledge.Field]):
    require(0 < len(fields) <= 150, "Provide the visible application questions.")
    with store.tx(write=False) as db:
        guided = setting(db, "guided", False)
    if guided:
        from .form_decisions import resolve_fields

        return resolve_fields(store, job_id, token, fields)
    with store.tx() as db:
        lease_for(db, job_id, token)
        require(not jobs.outstanding(db, job_id), "Reconcile the existing attempt.")
        employer = one(db, "SELECT employer FROM jobs WHERE id=?", (job_id,))[0]
        return [knowledge.resolve(db, field, job_id, employer) for field in fields]


def resume_content(db, job_id, token):
    lease_for(db, job_id, token)
    resume = selected_resume(db, job_id)
    require(resume and resume["id"] == jobs.application(db, job_id)["resume_id"], "Résumé changed.")
    data = one(db, "SELECT content FROM documents WHERE id=?", (resume["id"],))[0]
    require(hashlib.sha256(data).hexdigest() == resume["digest"], "Résumé integrity check failed.")
    return data


def upload_folder(store):
    folder = store.root / "form-uploads"
    require(private_path(folder) == folder, "Unsafe upload folder.")
    return folder


@tool()
def stage_resume(store, job_id: str, token: str):
    with store.tx() as db:
        node = lease_for(db, job_id, token)
        require(
            node["route"] == "dot" and not jobs.outstanding(db, job_id), "Check interactive ownership."
        )
        data = resume_content(db, job_id, token)
        folder = upload_folder(store)
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / (fingerprint([job_id, token]) + ".pdf")
        with NamedTemporaryFile(dir=folder, delete=False) as tmp:
            tmp.write(data)
        Path(tmp.name).replace(path)
        event(db, "resume_staged", job_id)
        return {"file": str(path), "expires": node["expires"]}


def clean_uploads(store):
    folder = upload_folder(store)
    if not folder.is_dir():
        return
    with store.tx() as db:
        active = {
            fingerprint([r["subject"], r["token"]])
            for r in db.execute(
                "SELECT subject,token FROM nodes WHERE step='apply' AND state='running' AND expires>?",
                (now(),),
            )
        }
        for item in folder.glob("*.pdf"):
            if len(item.stem) == 64 and item.stem not in active and private_path(item) == item:
                item.unlink(missing_ok=True)


@tool()
def inspect_application(store, job_id: str):
    with store.tx(write=False) as db:
        app = jobs.application(db, job_id)
        attempt = jobs.outstanding(db, job_id)
        node = one(db, "SELECT state,reason FROM nodes WHERE id=?", (app["node_id"],))
        return {
            k: app[k]
            for k in ("stage", "strategy", "hold", "blocker", "attempted_at", "applied_at", "failures")
        } | {
            "attempt": attempt["state"] if attempt else None,
            "work": node["state"] if node else None,
            "reason": node["reason"] if node else "",
            "proofs": rows(db, "SELECT kind,at FROM proofs WHERE job_id=? ORDER BY at", (job_id,)),
        }


@tool()
def record_application_progress(
    store,
    job_id: str,
    token: str,
    outcome: Literal[
        "technical", "questions", "verification", "closed", "restricted", "release", "prior_application"
    ],
    blocker: str = "",
):
    require(
        len(blocker) <= 500 and not knowledge.VERIFICATION.search(blocker),
        "Describe the blocker without codes or secrets.",
    )
    with store.tx() as db:
        node = lease_for(db, job_id, token)
        require(not jobs.outstanding(db, job_id), "Reconcile the existing attempt.")
        if outcome == "closed":
            require(blocker.strip(), "Provide evidence from the employer.")
            jobs.close_posting(db, job_id)
            return {"stage": "closed"}
        failures = jobs.application(db, job_id)["failures"]
        if outcome == "prior_application":
            stage, work = "awaiting_confirmation", "waiting_receipt"
            blocker = "The employer reports a prior application. Check its history before proceeding."
            db.execute(
                """INSERT INTO attempts(id,job_id,node_id,state,stamp,created)
                   VALUES(?,?,?,'uncertain',?,?)""",
                (key(), job_id, node["id"], fingerprint(blocker), now()),
            )
        elif outcome == "verification" and node["route"] == "dot":
            stage, work = "verification", "waiting_person"
            blocker = (
                "Complete verification in the connected employer portal. "
                "Do not share or save codes. Stop the browser before resuming."
            )
        elif outcome == "questions" or unanswered(db, job_id):
            require(unanswered(db, job_id), "No outstanding questions.")
            stage, work = "needs_answer", "waiting_person"
        elif outcome == "release":
            stage, work = "ready", graph.READY[node["route"]]
        else:
            if outcome == "verification":
                blocker = (
                    "The local browser closed before submission. Claim this job in Dot and open "
                    "the saved employer link in a connected browser. Check for prior applications "
                    "and let the owner complete verification there. Do not share or save codes."
                )
            require(blocker.strip(), "Provide the exact technical blocker.")
            failures += 1
            stage, work = "recovery", "waiting_dot" if failures < 3 else "blocked"
            db.execute("UPDATE nodes SET route='dot' WHERE id=?", (node["id"],))
            db.execute("UPDATE applications SET strategy='dot' WHERE job_id=?", (job_id,))
        db.execute(
            "UPDATE applications SET stage=?,blocker=?,failures=?,updated=? WHERE job_id=?",
            (stage, blocker or None, failures, now(), job_id),
        )
        graph.advance(
            db,
            node["id"],
            token,
            state=work,
            reason=blocker,
            checkpoint={"last": outcome, "failures": failures},
        )
        event(db, "application_" + outcome, job_id)
        return {"stage": stage}


@tool(owner=True)
def retry_application(store, job_id: str, previous_browser_stopped: bool):
    require(previous_browser_stopped, "Confirm the previous browser has stopped first.")
    with store.tx() as db:
        graph.expire(db)
        app = jobs.application(db, job_id)
        require(
            not jobs.outstanding(db, job_id)
            and not app["applied_at"]
            and not app["stopped"]
            and not app["hold"],
            "An earlier attempt, stop or hold prevents retry.",
        )
        node = one(db, "SELECT * FROM nodes WHERE id=?", (app["node_id"],))
        require(
            node
            and (
                node["state"] == "blocked"
                or (node["state"] == "waiting_person" and app["stage"] == "verification")
            ),
            "No interrupted application to resume.",
        )
        grade = jobs.refresh_grade(db, job_id)
        require(
            grade["decision"] == "eligible" and grade["score"] >= preferences(db)["min_score"],
            "Check the changed requirements before retrying.",
        )
        stage = "needs_answer" if unanswered(db, job_id) else "ready"
        if stage == "needs_answer":
            graph.transition(db, node["id"], "waiting_person")
        else:
            graph.resume(db, node["id"], node["state"])
        db.execute(
            "UPDATE applications SET stage=?,blocker=NULL,updated=? WHERE job_id=?",
            (stage, now(), job_id),
        )
        event(db, "application_retry_authorized", job_id)
        return {"stage": stage}


def manifest(db, job_id, job, resume):
    answers = rows(
        db, "SELECT field,answer,evidence FROM responses WHERE job_id=? ORDER BY field", (job_id,)
    )
    require(
        all(knowledge.evidence_current(db, job_id, r["evidence"], r["answer"]) for r in answers),
        "Answers changed. Review the form again.",
    )
    return fingerprint([job, resume, policy(db), answers]), [r["field"] for r in answers]


@tool()
def reserve_submission(
    store, job_id: str, token: str, url: str, fields: list[Text], identity_verified: bool
):
    require(identity_verified, "Verify the employer, title and opening first.")
    with store.tx() as db:
        node = lease_for(db, job_id, token)
        job, resume = gate(db, job_id)
        require(
            canonical_url(url) == (job.get("apply_url") or job["url"]),
            "Unverified submission destination.",
        )
        stamp, expected = manifest(db, job_id, job, resume)
        require(expected and sorted(fields) == expected, "Review all filled fields and evidence.")
        attempt = key()
        db.execute(
            """INSERT INTO attempts(id,job_id,node_id,state,stamp,created)
             VALUES(?,?,?,'reserved',?,?)""",
            (attempt, job_id, node["id"], stamp, now()),
        )
        db.execute(
            "INSERT INTO submission_answers VALUES(?,?,?)",
            (
                attempt,
                resume["id"],
                dump(
                    rows(
                        db,
                        "SELECT field,prompt,answer,evidence FROM responses WHERE job_id=? ORDER BY field",
                        (job_id,),
                    )
                ),
            ),
        )
        event(db, "submission_reserved", job_id, attempt=attempt)
        return {"attempt_id": attempt, "state": "reserved", "may_submit": False}


@tool()
def begin_dispatch(store, job_id: str, token: str, attempt_id: str):
    """Commit uncertainty before issuing the one-use instruction to submit."""
    with store.tx() as db:
        node = lease_for(db, job_id, token)
        job, resume = gate(db, job_id, attempt_id)
        pending = jobs.outstanding(db, job_id)
        require(
            pending["node_id"] == node["id"]
            and pending["stamp"] == manifest(db, job_id, job, resume)[0]
            and pending["created"] >= now() - 90,
            "Reservation changed or expired.",
        )
        resume_content(db, job_id, token)
        at = now()
        db.execute("UPDATE attempts SET state='uncertain',dispatched=? WHERE id=?", (at, attempt_id))
        db.execute(
            "UPDATE applications SET stage='awaiting_confirmation',attempted_at=?,updated=? WHERE job_id=?",
            (at, at, job_id),
        )
        graph.advance(
            db, node["id"], token, state="waiting_receipt", checkpoint={"attempt_id": attempt_id}
        )
        event(db, "submission_unconfirmed", job_id, attempt=attempt_id)
        return {"attempt_id": attempt_id, "may_submit": True, "expires": at + 15}


@tool()
def record_submission_evidence(
    store, attempt_id: str, outcome: Literal["verification", "receipt_seen", "no_receipt", "interrupted"]
):
    with store.tx() as db:
        attempt = one(db, "SELECT * FROM attempts WHERE id=? AND state='uncertain'", (attempt_id,))
        require(attempt, "No matching unconfirmed submission.")
        db.execute(
            "UPDATE applications SET blocker=?,updated=? WHERE job_id=?",
            (
                {
                    "verification": (
                        "Verification appeared after submission was attempted. Check the employer "
                        "portal and inbox for an existing application or verification request. "
                        "Never resubmit."
                    ),
                    "receipt_seen": "Check the reported receipt.",
                    "no_receipt": "Awaiting employer receipt.",
                    "interrupted": "Dispatch interrupted. Check for a receipt.",
                }[outcome],
                now(),
                attempt["job_id"],
            ),
        )
        event(db, "submission_observation", attempt["job_id"], attempt=attempt_id, outcome=outcome)
        return {"stage": "awaiting_confirmation", "may_submit": False}


def confirm(db, job_id, kind, ref, detail, at):
    app = jobs.application(db, job_id)
    prior = one(db, "SELECT job_id FROM proofs WHERE kind=? AND ref=?", (kind, ref))
    if prior:
        require(prior[0] == job_id, "This evidence belongs to another job.")
        return False
    attempt = jobs.outstanding(db, job_id)
    db.execute(
        "INSERT INTO proofs VALUES(?,?,?,?,?,?,?)",
        (key(), job_id, attempt["id"] if attempt else None, kind, ref, dump(detail), at),
    )
    if attempt and attempt["state"] != "confirmed":
        db.execute("UPDATE attempts SET state='confirmed',resolved=? WHERE id=?", (now(), attempt["id"]))
    stage = app["stage"] if app["stage"] in {"interview", "rejected", "offer"} else "applied"
    db.execute(
        """UPDATE applications SET stage=?,applied_at=coalesce(applied_at,attempted_at,?),
               blocker=NULL,updated=? WHERE job_id=?""",
        (stage, at, now(), job_id),
    )
    if app["node_id"]:
        node = one(db, "SELECT state FROM nodes WHERE id=?", (app["node_id"],))
        if node["state"] not in graph.TERMINAL:
            graph.transition(db, app["node_id"], "done", checkpoint={"proof": kind})
    event(db, "receipt_confirmed", job_id, kind_of_proof=kind)
    return True


@tool(owner=True)
def resolve_submission(
    store,
    job_id: str,
    outcome: Literal["confirmed", "not_submitted", "uncertain"],
    evidence: Text,
    previous_browser_stopped: bool,
):
    require(previous_browser_stopped, "Confirm the previous applicant stopped first.")
    require(
        len(evidence.strip()) >= 10 and not knowledge.VERIFICATION.search(evidence),
        "Provide specific evidence without codes or secrets.",
    )
    with store.tx() as db:
        app = jobs.application(db, job_id)
        pending = jobs.outstanding(db, job_id)
        require(not app["applied_at"], "A receipt is already recorded.")
        if outcome == "confirmed":
            confirm(db, job_id, "owner", fingerprint(evidence), {"evidence": evidence}, now())
        elif outcome == "uncertain":
            require(not pending, "Reconcile the earlier submission first.")
            attempt = key()
            db.execute(
                """INSERT INTO attempts(id,job_id,node_id,state,stamp,created,dispatched)
                VALUES(?,?,?,'uncertain',?,?,?)""",
                (attempt, job_id, app["node_id"], fingerprint(evidence), now(), now()),
            )
            db.execute(
                "UPDATE applications SET stage='awaiting_confirmation',attempted_at=?,updated=? WHERE job_id=?",
                (now(), now(), job_id),
            )
            if app["node_id"]:
                graph.transition(db, app["node_id"], "waiting_receipt")
            event(db, "manual_attempt", job_id, evidence=evidence)
        else:
            require(
                pending and pending["state"] in {"reserved", "uncertain"}, "No attempt to reconcile."
            )
            db.execute(
                "UPDATE attempts SET state='disproved',resolved=? WHERE id=?", (now(), pending["id"])
            )
            if app["stopped"]:
                stage = "skipped"
            elif not app["node_id"]:
                stage = "review"
            else:
                stage = "held" if app["hold"] else "needs_answer" if unanswered(db, job_id) else "ready"
                node = one(db, "SELECT run_id,route FROM nodes WHERE id=?", (app["node_id"],))
                db.execute(
                    "UPDATE runs SET control='active',finished=NULL WHERE id=? AND control='complete'",
                    (node["run_id"],),
                )
                state = graph.READY[node["route"]] if stage == "ready" else "waiting_person"
                graph.transition(db, app["node_id"], state)
            db.execute(
                "UPDATE applications SET stage=?,blocker=NULL,attempted_at=NULL,updated=? WHERE job_id=?",
                (stage, now(), job_id),
            )
            event(db, "submission_disproved", job_id, evidence=evidence, attempt=pending["id"])
            if jobs.job_data(db, job_id).get("closed"):
                jobs.close_posting(db, job_id)
        return {"stage": jobs.application(db, job_id)["stage"]}
