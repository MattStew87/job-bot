"""Owner decisions for guided applications, bound to the current ranking and opening."""

import json
from urllib.parse import urlsplit

from . import applications, config, graph, jobs
from .commands import tool
from .db import Problem, dump, event, one, require, rows, save_setting, setting


def guided(db):
    return setting(db, "guided", False) is True


def _rank(db, job_id):
    rank = setting(db, "rank:" + job_id)
    if not isinstance(rank, dict):
        return None
    if not (
        type(rank.get("score")) is int
        and 0 <= rank["score"] <= 100
        and type(rank.get("essential_gap")) is bool
        and isinstance(rank.get("run_id"), str)
        and isinstance(rank.get("reason"), str)
        and isinstance(rank.get("gaps"), list)
        and all(isinstance(gap, str) for gap in rank["gaps"])
        and isinstance(rank.get("resume_id"), str)
        and isinstance(rank.get("resume_name"), str)
        and isinstance(rank.get("resume_digest"), str)
        and type(rank.get("networking_score")) is int
        and isinstance(rank.get("referral"), str)
    ):
        return None
    return rank


def _revision(db, job_id, job, rank):
    grade_key, _ = jobs.grade_inputs(db, job_id, job)
    return config.fingerprint(["shortlist-v1", grade_key, rank])


def warning_accepted(db, job_id, job, rank):
    revision = _revision(db, job_id, job, rank)
    return setting(db, "fit_acceptance:" + job_id) == revision


def _resume(db, rank):
    return one(
        db,
        "SELECT id,name,digest FROM documents WHERE id=? AND kind='resume' AND approved=1 AND digest=?",
        (rank["resume_id"], rank["resume_digest"]),
    )


def _selection(db, job_id):
    """Current ranked terms and eligibility, independent of workflow stage."""
    rank = _rank(db, job_id)
    if not rank:
        return None
    if one(db, "SELECT 1 FROM runs WHERE id=? AND control IN ('cancelled','paused')", (rank["run_id"],)):
        return None
    saved = one(db, "SELECT 1 FROM jobs WHERE id=?", (job_id,))
    if not saved:
        return None
    job = jobs.normalize_job(jobs.job_data(db, job_id))
    from .intelligence import stamp

    if rank.get("stamp") != stamp(db, job, job_id):
        return None
    if job.get("manual") or job.get("closed") or job.get("possible_repost"):
        return None
    grade = jobs.preview_grade(db, job, job_id)
    if not jobs.meets_fit(db, job, grade, config.preferences(db)["min_score"]):
        return None
    return job, rank, _revision(db, job_id, job, rank)


def _outside_target(db, run_id, job_id):
    return one(
        db,
        "SELECT 1 FROM search_hits WHERE run_id=? AND job_id=? AND route='outside_target'",
        (run_id, job_id),
    )


def _daily_result_is_waiting(db, rank):
    return one(
        db,
        "SELECT 1 FROM runs WHERE id=? AND kind='daily' AND json_extract(result,'$.status')='waiting'",
        (rank["run_id"],),
    )


def authorized(db, job_id):
    """Called again at execution boundaries, even after an application was queued."""
    if not guided(db):
        return True
    selection = _selection(db, job_id)
    if not selection:
        return False
    _, rank, revision = selection
    if _daily_result_is_waiting(db, rank) or not _resume(db, rank):
        return False
    approval = setting(db, "shortlist_approval:" + job_id)
    if approval is False:
        return False
    return approval == revision or _automatic(db, job_id, rank, revision)


def _automatic(db, job_id, rank, revision):
    return (
        setting(db, "automatic_applications", False) is True
        and setting(db, "fit_acceptance:" + job_id) != revision
        and rank.get("policy") == "compatible"
        and isinstance(rank.get("evidence"), list)
        and bool(rank["evidence"])
        and all(isinstance(key, str) and key.strip() for key in rank["evidence"])
        and not _outside_target(db, rank["run_id"], job_id)
    )


def _queue_issue(db, app, job, rank):
    if _daily_result_is_waiting(db, rank):
        return "Wait for the saved search to finish ranking."
    if app["review_required"] or not job.get("trusted_source"):
        return "Review and trust this opening before queueing."
    if (
        job.get("registration")
        and not job.get("owner_reviewed")
        and not one(
            db, "SELECT 1 FROM sources WHERE id=? AND trusted=1 AND enabled=1", (job["registration"],)
        )
    ):
        return "Review or enable the source before queueing."
    if (
        urlsplit(job.get("apply_url") or job["url"]).hostname
        not in config.preferences(db)["approved_hosts"]
    ):
        return "This application destination needs approval."
    if not _resume(db, rank):
        return "Approve the recommended résumé before queueing."
    try:
        graph.active(db)
    except Problem as exc:
        return str(exc)
    if not config.authorized(db):
        return "Live application permission is off or needs review."
    return None


def _contacts(db):
    """Use the latest known interaction per contact and employer, without sharing message bodies."""
    history = {}
    for row in db.execute("""
        SELECT c.company,c.contact_id,c.name,c.relationship,d.state,d.updated,
            EXISTS(SELECT 1 FROM networking_replies r WHERE r.conversation_id=v.id) AS replied
        FROM networking_candidates c JOIN networking_conversations v ON v.contact_id=c.contact_id
        JOIN outreach_drafts d ON d.conversation_id=v.id ORDER BY d.updated DESC,d.rowid DESC"""):
        team = history.setdefault(jobs.employer_id(row["company"]), {})
        team.setdefault(
            row["name"].casefold(),
            dict(
                name=row["name"],
                relationship=row["relationship"],
                state="replied" if row["replied"] else row["state"],
                updated=row["updated"],
            ),
        )
    for (raw,) in db.execute(
        "SELECT record FROM legacy_records WHERE category='contacts' ORDER BY rowid DESC"
    ):
        contact = json.loads(raw)
        team = history.setdefault(jobs.employer_id(contact.get("company", "")), {})
        team.setdefault(
            contact["name"].casefold(),
            dict(
                name=contact["name"],
                relationship=contact.get("role", ""),
                state="archived",
                updated=contact.get("updated_at"),
            ),
        )
    return {key: list(team.values())[:5] for key, team in history.items()}


def _items(db, run_id=None):
    if not guided(db):
        return []
    active = rows(
        db,
        """SELECT a.* FROM applications a JOIN settings s ON s.name='rank:'||a.job_id
           LEFT JOIN nodes n ON n.id=a.node_id LEFT JOIN runs r ON r.id=n.run_id
           WHERE a.stopped=0 AND a.applied_at IS NULL
             AND a.stage IN ('review','ready','held','needs_answer','recovery','verification','in_progress')
             AND (r.control IS NULL OR r.control IN ('active','paused'))
             AND NOT EXISTS (
                 SELECT 1 FROM attempts t WHERE t.job_id=a.job_id AND t.state<>'disproved'
             )""",
    )
    result = []
    contacts = _contacts(db) if active else {}
    for app in active:
        job_id = app["job_id"]
        selection = _selection(db, job_id)
        if not selection:
            continue
        job, rank, revision = selection
        if run_id is not None and rank["run_id"] != run_id:
            continue
        approval = setting(db, "shortlist_approval:" + job_id)
        approved = approval == revision
        if not approved and _outside_target(db, rank["run_id"], job_id):
            continue
        issue = _queue_issue(db, app, job, rank)
        automatic = not issue and approval is not False and _automatic(db, job_id, rank, revision)
        result.append(
            {
                "job_id": job_id,
                "run_id": rank["run_id"],
                "company": job["company"],
                "title": job["title"],
                "location": job.get("location", ""),
                "destination": urlsplit(job.get("apply_url") or job["url"]).hostname,
                "requires_trust": not job.get("trusted_source") and not app["review_required"],
                "contacts": contacts.get(jobs.employer_id(job["company"]), []),
                "expires": job.get("expires"),
                "next_step": (
                    "review_referral"
                    if app["stage"] == "held"
                    or (rank["referral"] and rank["score"] >= 80 and not app["released"])
                    else "approved"
                    if approved or automatic
                    else "review"
                ),
                "posted_at": job.get("posted_at") or "",
                "score": rank["score"],
                "reason": rank["reason"],
                "gaps": rank["gaps"],
                "resume_id": rank["resume_id"],
                "resume_name": rank["resume_name"],
                "networking_score": rank["networking_score"],
                "referral": rank["referral"],
                "stage": app["stage"],
                "revision": revision,
                "approved": approved,
                "automatic": automatic,
                "queue_issue": issue,
            }
        )
    result.sort(key=lambda item: item["posted_at"], reverse=True)
    return sorted(result, key=lambda item: -item["score"])


def _usage_pause(db, run_id=None):
    if run_id is None:
        row = one(
            db,
            """SELECT r.id FROM settings s JOIN runs r ON s.name='usage_pause:'||r.id
            WHERE r.control IN ('active','paused') ORDER BY s.rowid LIMIT 1""",
        )
        if not row:
            return None
        run_id = row[0]
    pause = setting(db, "usage_pause:" + run_id)
    if not isinstance(pause, dict) or not isinstance(pause.get("run_id"), str):
        return None
    run = pause["run_id"]
    if not one(db, "SELECT 1 FROM runs WHERE id=? AND control IN ('active','paused')", (run,)):
        return None
    return {
        "run_id": run,
        "reason": pause.get("reason", "Usage limit reached"),
        "resets_at": pause.get("resets_at"),
        "retryable": pause.get("retryable") is True,
        "overridable": pause.get("overridable") is True,
        "overridden": pause.get("overridable") is True
        and setting(db, "usage_override:" + run, False) is True,
    }


def snapshot(db, run_id=None):
    return {
        "enabled": guided(db),
        "jobs": _items(db, run_id),
        "usage_pause": _usage_pause(db, run_id) if guided(db) else None,
    }


@tool()
def get_shortlist(store, run_id: str | None = None):
    """Read the ranked shortlist and saved owner decisions."""
    with store.tx(write=False) as db:
        return snapshot(db, run_id)


def _queue(db, items):
    queued = {}
    blocked = {}
    for item in items:
        job_id = item["job_id"]
        if item["stage"] != "review":
            continue
        issue = item["queue_issue"]
        if issue or not authorized(db, job_id):
            blocked[job_id] = issue or "Current shortlist approval required."
            continue
        db.execute("SAVEPOINT queue_shortlist")
        try:
            queued[job_id] = jobs.queue_application(db, job_id)
        except Problem as exc:
            db.execute("ROLLBACK TO queue_shortlist")
            blocked[job_id] = str(exc)
        finally:
            db.execute("RELEASE queue_shortlist")
    return {"queued": queued, "blocked": blocked}


def queue_automatic(db, after=0):
    """Revisit a bounded page of ranked openings without loading dashboard or contact history."""
    if not guided(db) or setting(db, "automatic_applications") is not True or not config.authorized(db):
        return 0
    try:
        graph.active(db)
    except Problem:
        return 0
    limit = 20
    candidates = rows(
        db,
        """SELECT a.rowid AS cursor,a.* FROM applications a
           JOIN settings s ON s.name='rank:'||a.job_id
           JOIN runs source ON source.id=json_extract(s.value,'$.run_id')
           LEFT JOIN nodes n ON n.id=a.node_id LEFT JOIN runs r ON r.id=n.run_id
           WHERE a.rowid>? AND a.stage='review' AND a.stopped=0 AND a.applied_at IS NULL
             AND a.hold IS NULL AND a.review_required=0
             AND source.control IN ('active','complete') AND (a.node_id IS NULL OR r.control='active')
             AND NOT EXISTS (SELECT 1 FROM settings WHERE name='usage_pause:'||source.id)
             AND NOT EXISTS (SELECT 1 FROM attempts WHERE job_id=a.job_id AND state<>'disproved')
             AND NOT EXISTS (SELECT 1 FROM mail_messages WHERE job_id=a.job_id AND review=1)
           ORDER BY a.rowid LIMIT ?""",
        (after, limit),
    )
    prefs = config.preferences(db)
    ready = []
    for app in candidates:
        job_id = app["job_id"]
        rank = _rank(db, job_id)
        if not rank or setting(db, "shortlist_approval:" + job_id) is False:
            continue
        app["queue_issue"] = _queue_issue(db, app, jobs.job_data(db, job_id), rank)
        if app["queue_issue"]:
            continue
        try:
            applications.limits(db, job_id, prefs)
            resume = applications.selected_resume(db, job_id)
        except Problem:
            continue
        if not app["resume_id"] or app["resume_id"] == resume["id"]:
            ready.append(app)
    _queue(db, ready)
    return candidates[-1]["cursor"] if len(candidates) == limit else 0


@tool(owner=True)
def continue_with_warning(
    store,
    job_id: str,
    revision: str,
    destination: str,
    trust_opening: bool = False,
    accept_preference: bool = False,
):
    """Accept a fit warning for this exact opening without supplying any application answers."""
    from .review import editable_posting

    with store.tx() as db:
        graph.active(db)
        app, saved, _ = editable_posting(db, job_id, revision, False)
        job = jobs.normalize_job(saved)
        require(guided(db) and app["stage"] == "review" and not app["hold"], "Review a waiting job.")
        require(
            not any(job.get(k) for k in ("manual", "closed", "possible_repost", "expiry_unverified"))
            and urlsplit(job.get("apply_url") or job["url"]).hostname == destination,
            "Verify the original application destination.",
        )
        rank = _rank(db, job_id)
        require(
            rank
            and rank.get("evidence")
            and jobs.evaluate_job(db, job, job_id).get("fit_warning")
            and one(
                db,
                "SELECT 1 FROM runs WHERE id=? AND control IN ('active','complete')",
                (rank["run_id"],),
            )
            and not setting(db, "usage_pause:" + rank["run_id"])
            and not _daily_result_is_waiting(db, rank)
            and not _outside_target(db, rank["run_id"], job_id)
            and not one(db, "SELECT 1 FROM mail_messages WHERE job_id=? AND review=1", (job_id,)),
            "A current fit review with no other blockers is required.",
        )
        require(
            rank["policy"] == "compatible" or rank["policy"] == "review" and accept_preference,
            "Confirm the preference exception for this opening first.",
        )
        if not job.get("trusted_source") or app["review_required"]:
            require(trust_opening, "Review the destination and trust this opening first.")
            job["trusted_source"] = True
            if not job.get("registration"):
                job["owner_reviewed"] = True
            db.execute("UPDATE jobs SET data=? WHERE id=?", (dump(job), job_id))
            db.execute("UPDATE applications SET review_required=0 WHERE job_id=?", (job_id,))
            app = jobs.application(db, job_id)
        issue = _queue_issue(db, app, job, rank)
        if issue:
            raise Problem(issue)
        applications.limits(db, job_id, config.preferences(db))
        resume = applications.selected_resume(db, job_id)
        require(not app["resume_id"] or app["resume_id"] == resume["id"], "Review the selected résumé.")
        current = _revision(db, job_id, job, rank)
        save_setting(db, "fit_acceptance:" + job_id, current)
        save_setting(db, "shortlist_approval:" + job_id, current)
        event(db, "fit_warning_accepted", job_id, preference=rank["policy"] == "review")
        return {"stage": jobs.queue_application(db, job_id)}


@tool(owner=True)
def approve_shortlist(store, selections: dict[str, str], trust_selected: bool = False):
    """Save explicit approval for each current revision; queue only when independently permitted."""
    require(0 < len(selections) <= 500, "Select between one and 500 openings.")
    with store.tx() as db:
        require(guided(db), "Guided applications are off.")
        items = {item["job_id"]: item for item in _items(db)}
        require(
            all(
                job_id in items and items[job_id]["revision"] == revision
                for job_id, revision in selections.items()
            ),
            "The shortlist or opening changed. Review it again.",
        )
        for job_id, revision in selections.items():
            if items[job_id]["requires_trust"]:
                require(
                    trust_selected,
                    "Review the application destinations and trust the selected openings.",
                )
                job = jobs.job_data(db, job_id)
                job.update(owner_reviewed=True, trusted_source=True)
                db.execute("UPDATE jobs SET data=? WHERE id=?", (dump(job), job_id))
                items[job_id]["queue_issue"] = _queue_issue(
                    db, jobs.application(db, job_id), job, _rank(db, job_id)
                )
                event(db, "opening_trusted", job_id)
            save_setting(db, "shortlist_approval:" + job_id, revision)
            event(db, "shortlist_approved", job_id)
        return {"approved": list(selections), **_queue(db, [items[job_id] for job_id in selections])}


@tool()
def queue_approved_jobs(store, job_ids: list[str] | None = None):
    """Resume approved openings once live permissions and review requirements are satisfied."""
    require(job_ids is None or len(job_ids) <= 500, "Choose up to 500 openings.")
    with store.tx() as db:
        require(guided(db), "Guided applications are off.")
        items = _items(db)
        selected = set(job_ids) if job_ids is not None else {item["job_id"] for item in items}
        automatic = setting(db, "automatic_applications", False) is True
        return _queue(
            db,
            [item for item in items if item["job_id"] in selected and (item["approved"] or automatic)],
        )


@tool(owner=True)
def revoke_shortlist(store, job_ids: list[str]):
    require(0 < len(job_ids) <= 500, "Select between one and 500 openings.")
    with store.tx() as db:
        require(guided(db), "Guided applications are off.")
        revoked = []
        for job_id in dict.fromkeys(job_ids):
            if _rank(db, job_id) and setting(db, "shortlist_approval:" + job_id) is not False:
                save_setting(db, "shortlist_approval:" + job_id, False)
                revoked.append(job_id)
                event(db, "shortlist_revoked", job_id)
        return {"revoked": revoked}


@tool(owner=True)
def retry_assessment(store, run_id: str):
    with store.tx() as db:
        graph.active(db)
        pause = _usage_pause(db, run_id)
        require(
            guided(db) and pause and pause["retryable"], "This run is not waiting for a decision retry."
        )
        node = one(
            db,
            "SELECT id FROM nodes WHERE run_id=? AND step IN ('rank_search','rank_opening') AND state='waiting_person'",
            (run_id,),
        )
        require(node, "No saved batch to retry.")
        graph.resume(db, node["id"], "waiting_person")
        db.execute("DELETE FROM settings WHERE name=?", ("usage_pause:" + run_id,))
        event(db, "assessment_retry", run_id)
        return {"retrying": True}


@tool(owner=True)
def override_usage_pause(store, run_id: str):
    with store.tx() as db:
        pause = _usage_pause(db, run_id)
        require(
            guided(db) and pause and pause["run_id"] == run_id, "No active usage pause for this run."
        )
        require(pause["overridable"], "This account limit cannot be overridden.")
        save_setting(db, "usage_override:" + run_id, True)
        db.execute(
            "UPDATE nodes SET due=0 WHERE run_id=? AND ((step IN ('rank_search','rank_opening') AND state='retry') OR (step='apply' AND state IN ('ready','waiting_dot')))",
            (run_id,),
        )
        event(db, "usage_override", run_id)
        return {"overridden": True, "run_id": run_id}
