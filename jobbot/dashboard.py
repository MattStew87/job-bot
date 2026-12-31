"""Read models for the owner's dashboard and a minimal daily handoff."""

import json

from . import (
    applications,
    discovery,
    graph,
    history,
    jobs,
    network,
    outreach,
    review,
    scheduler,
    shortlist,
)
from .commands import tool
from .config import approved_resume
from .db import Problem, dump, one, require, rows, setting
from .scheduler import period

HISTORY = """ FROM applications a JOIN jobs j ON j.id=a.job_id JOIN companies c ON c.id=j.employer
       LEFT JOIN applications origin ON origin.job_id=a.origin_job_id
       LEFT JOIN nodes n ON n.id=a.node_id LEFT JOIN runs r ON r.id=n.run_id """
EVALUATED = """SELECT subject id FROM events WHERE kind IN ('posting_reviewed','posting_reassessed') AND at>=:begin AND at<:end
              UNION SELECT job_id FROM search_hits WHERE at>=:begin AND at<:end"""
INTERVIEWS = """SELECT job_id FROM outcome_events WHERE kind='interview' AND active=1
                GROUP BY job_id HAVING min(at)>=:begin AND min(at)<:end"""
UNCERTAIN = """a.job_id IN (SELECT job_id FROM attempts WHERE state IN ('uncertain','reserved'))"""
LIVE_UNCERTAIN = "state IN ('uncertain','reserved') AND stamp<>'career_desk'"
LEGACY_APPLIED_AT = """CASE WHEN a.stage='awaiting_confirmation' AND a.stopped=1 THEN (
    SELECT t.dispatched FROM attempts t JOIN legacy_records l ON l.entity_id=t.job_id
    WHERE t.job_id=a.job_id AND t.stamp='career_desk' AND t.state='uncertain'
      AND l.category='applications' AND json_extract(l.record,'$.status')='applied'
      AND json_extract(l.record,'$.submission_state') IN ('confirmed','confirmed_manual','manual')
      AND json_extract(l.record,'$.applied_at')=t.dispatched
) END"""
RECOVERY = f"""a.stopped=0 AND a.applied_at IS NULL AND
    (a.stage IN ('verification','recovery') OR n.state IN ('blocked','failed'))
    AND NOT ({UNCERTAIN})"""
APPLIED_DATE = f"coalesce(a.applied_at,origin.applied_at,{LEGACY_APPLIED_AT})"
DISPLAY_STAGE = f"""CASE
    WHEN EXISTS(SELECT 1 FROM applications child WHERE child.origin_job_id=a.job_id) THEN 'archive'
    WHEN a.stage IN ('applied','interview','offer','rejected') THEN a.stage
    WHEN ({LEGACY_APPLIED_AT}) IS NOT NULL THEN 'applied'
    WHEN a.stopped=1 AND a.stage='awaiting_confirmation'
        AND NOT EXISTS (SELECT 1 FROM attempts t WHERE t.job_id=a.job_id AND {LIVE_UNCERTAIN}) THEN 'archive'
    WHEN a.stage IN ('closed','skipped') OR (a.stage='review' AND j.decision='unsuitable')
        OR r.control='cancelled' THEN 'archive'
    WHEN a.stage IN ('ready','in_progress') AND coalesce(n.state,'') NOT IN ('blocked','failed')
        AND coalesce(r.control,'') <> 'paused' THEN 'working'
    ELSE 'attention' END"""
VIEWS = {
    "all": "1",
    "pipeline": f"({DISPLAY_STAGE}) IN ('applied','interview','rejected')",
    **{stage: f"({DISPLAY_STAGE}) = '{stage}'" for stage in ("archive", "working", "attention")},
    "in_progress": """a.stage IN ('in_progress','recovery','verification','ready','held','needs_answer')
        AND a.stopped=0 AND r.control IN ('active','paused')""",
    "review": "a.stage='review' AND j.decision<>'unsuitable'",
    "setup": """a.stage IN ('ready','recovery') AND a.stopped=0 AND a.applied_at IS NULL
        AND n.state IN ('waiting_dot','ready') AND r.control='active'""",
    "clarify": """a.stage='review' AND j.decision IN ('insufficient','clarify')
        AND NOT EXISTS (SELECT 1 FROM nodes assessment JOIN runs ar ON ar.id=assessment.run_id
            WHERE assessment.subject=j.id AND assessment.step='rank_opening'
            AND assessment.state IN ('ready','running','retry') AND ar.control='active')""",
    "unsuitable": "j.decision='unsuitable'",
    "held": "a.stage='held' AND a.stopped=0",
    "needs_answer": "a.stage='needs_answer' AND a.stopped=0",
    "awaiting_confirmation": UNCERTAIN,
    "verify": f"a.job_id IN (SELECT job_id FROM attempts WHERE {LIVE_UNCERTAIN})",
    **{stage: f"({DISPLAY_STAGE})='{stage}'" for stage in ("applied", "interview", "offer", "rejected")},
    "closed": "a.stage IN ('closed','skipped')",
    "recovery": RECOVERY,
    "manual": "j.manual=1",
    "confirmed_today": "a.applied_at>=:begin AND a.applied_at<:end",
    "evaluated_today": f"j.id IN ({EVALUATED})",
    "invitations_today": f"j.id IN ({INTERVIEWS})",
    "saic": """a.job_id IN (SELECT job_id FROM search_hits WHERE run_id=:saic AND route='manual')""",
}
DISPLAY_SCORE = """CASE WHEN json_extract(j.grade,'$.imported') THEN json_extract(j.grade,'$.career_desk_score')
                    ELSE j.score END"""
SORT = {
    "recent": "a.updated DESC,a.rowid DESC",
    "company": "c.name COLLATE NOCASE,j.title COLLATE NOCASE",
    "score": f"{DISPLAY_SCORE} DESC,a.updated DESC",
    "applied": f"{APPLIED_DATE} DESC",
    "interview": "a.interview_at IS NOT NULL,julianday(a.interview_at)",
}


def counts(db, day):
    query = f"""SELECT
        (SELECT count(*) FROM ({EVALUATED})) evaluated,
        (SELECT count(*) FROM applications WHERE applied_at>=:begin AND applied_at<:end) confirmed,
        (SELECT count(DISTINCT job_id) FROM attempts WHERE dispatched>=:begin AND dispatched<:end) attempted,
        (SELECT count(*) FROM outreach_drafts WHERE created>=:begin AND created<:end) drafts,
        (SELECT count(*) FROM outreach_attempts WHERE state='sent' AND resolved>=:begin AND resolved<:end) sent,
        (SELECT count(*) FROM networking_replies WHERE received>=:begin AND received<:end) replies,
        (SELECT count(*) FROM ({INTERVIEWS})) interviews"""
    return {"date": day["date"], **dict(one(db, query, day))}


def _daily(db):
    day = period(db)
    settings = scheduler.schedule(db)
    outcomes = one(
        db,
        """SELECT count(DISTINCT job_id) FILTER (WHERE kind='offer') offers,
                  count(DISTINCT job_id) FILTER (WHERE kind='rejection') rejections,
                  count(DISTINCT job_id) FILTER (WHERE kind='assessment') assessments
           FROM outcome_events WHERE active AND at>=:begin AND at<:end""",
        day,
    )
    waiting = one(
        db,
        f"""SELECT
        (SELECT count(*) FROM (SELECT q.topic,q.scope FROM pending_questions q JOIN applications a ON q.job_id=a.job_id
            WHERE a.stage='needs_answer' AND a.stopped=0 GROUP BY q.topic,q.scope)) questions,
        (SELECT count(*) FROM outreach_drafts WHERE state='review') drafts,
        (SELECT count(*) FROM outreach_attempts WHERE state='uncertain') deliveries,
        (SELECT count(*) FROM applications WHERE stage='held' AND stopped=0) holds,
        (SELECT count(*) FROM attempts WHERE {LIVE_UNCERTAIN}) uncertain,
        (SELECT count(*) {HISTORY} WHERE {RECOVERY}) recovery,
        (SELECT count(*) FROM mail_messages WHERE review=1) mail,
        (SELECT count(*) FROM jobs j JOIN applications a ON a.job_id=j.id WHERE {VIEWS["clarify"]}) clarify""",
    )
    work = one(
        db,
        """SELECT
        (SELECT count(*) FROM nodes n JOIN runs r ON r.id=n.run_id WHERE n.step='apply' AND n.state='running' AND r.control='active') applying,
        (SELECT count(*) FROM nodes n JOIN runs r ON r.id=n.run_id WHERE n.step='research' AND n.state='running' AND r.control='active') researching,
        (SELECT count(*) FROM nodes n JOIN runs r ON r.id=n.run_id WHERE n.step='apply' AND n.state IN ('ready','waiting_dot') AND r.control='active') queued,
        (SELECT count(*) FROM nodes n JOIN runs r ON r.id=n.run_id WHERE n.state='blocked' AND r.control='active') blocked""",
    )
    session = one(db, "SELECT id FROM runs WHERE kind='daily' AND trigger_key=?", (day["date"],))
    result = discovery.results(db, session[0], 0) if session else None
    if result:
        result.pop("jobs")
    last = setting(db, "mail_status", {}).get("state", "idle")
    return {
        "today": counts(db, day),
        "enabled": {k: getattr(settings, k) for k in ("daily", "networking", "saic", "inbox")},
        "networking": network.daily_progress(db, day["date"]),
        "outcomes": dict(outcomes),
        "waiting": dict(waiting),
        "work": {**work, "waiting_dot": len(graph.dot_batch(db))},
        "search": result,
        "mail": {
            "scheduled": settings.inbox,
            "last_success": setting(db, "mail_success"),
            "state": last,
        },
    }


@tool()
def get_daily_summary(store):
    """Read counts without names, contact details, addresses, messages or answers."""
    with store.tx(write=False) as db:
        return _daily(db)


def queue_issue(db, job_id):
    try:
        applications.gate(db, job_id, preview=True)
    except Problem as exc:
        return str(exc)
    return None


def queue_issues(db, where, params):
    return {
        job_id: issue
        for (job_id,) in db.execute("SELECT j.id" + where, params)
        if (issue := queue_issue(db, job_id))
    }


@tool(owner=True)
def overview(store):
    with store.tx(write=False) as db:
        summary = _daily(db)
        summary["work"]["setup"] = len(queue_issues(db, HISTORY + " WHERE " + VIEWS["setup"], {}))
        profile = setting(db, "profile", {})
        setup = {
            "profile": bool(profile.get("name") and profile.get("email")),
            "resume": bool(approved_resume(db)),
            "preferences": bool(setting(db, "preferences", {}).get("roles")),
        }
        activity = rows(
            db,
            """WITH recent AS (
                SELECT id,kind,subject,at FROM events
                WHERE kind IN ('receipt_confirmed','mail_interview','mail_rejection','mail_offer',
                               'mail_assessment','outcome_corrected','job_skipped','networking_hold',
                               'hold_released','results_published','search_failed','outreach_sent',
                               'outreach_not_delivered','application_needs_answer','application_verification')
                ORDER BY id DESC LIMIT 100
            )
            SELECT e.id,e.kind,e.at,j.title,c.name company,j.id job_id
            FROM recent e LEFT JOIN jobs j ON e.subject=j.id LEFT JOIN companies c ON c.id=j.employer
            WHERE e.id IN (SELECT max(id) FROM recent GROUP BY kind,subject,date(at,'unixepoch','localtime'))
            ORDER BY e.id DESC LIMIT 10""",
        )
        return {
            **summary,
            "setup": setup,
            "shortlist": shortlist.snapshot(db),
            "activity": activity,
            "week": [counts(db, period(db, d)) for d in range(6, 0, -1)] + [summary["today"]],
        }


@tool(owner=True)
def list_applications(
    store,
    search: str = "",
    employer: str = "",
    view: str = "all",
    sort: str = "recent",
    limit: int = 40,
    offset: int = 0,
):
    require(view in VIEWS and sort in SORT, "Choose a valid filter or sort.")
    require(
        1 <= limit <= 100 and 0 <= offset < 2**31 and len(search) <= 300, "Use a valid application page."
    )
    with store.tx(write=False) as db:
        params = {
            **period(db),
            "saic": setting(db, "latest_saic"),
            "q": search.strip(),
            "company": employer,
            "limit": limit,
            "offset": offset,
        }
        where = (
            HISTORY
            + " WHERE ("
            + VIEWS[view]
            + """) AND (:company='' OR j.employer=:company)
            AND (:q='' OR instr(lower(c.name||' '||j.title||' '||coalesce(json_extract(j.data,'$.requisition'),'')
                ||' '||coalesce(json_extract(j.data,'$.location'),'')||' '||coalesce(json_extract(j.data,'$.source'),'')
                ||' '||coalesce((SELECT title FROM jobs WHERE id=a.origin_job_id),'')),lower(:q)))"""
        )
        if view == "setup":
            issues = queue_issues(db, where, params)
            params["blocked"] = dump(list(issues))
            where += " AND j.id IN (SELECT value FROM json_each(:blocked))"
        items = rows(
            db,
            f"""SELECT j.id job_id,c.name company,j.title,j.score,j.decision,j.manual,a.stage,a.applied_at,
            {DISPLAY_STAGE} display_stage,
            {APPLIED_DATE} display_applied_at,
            {DISPLAY_SCORE} display_score,
            a.updated,a.interview_stage,a.interview_at,a.hold,n.state work,r.control,
            json_extract(j.data,'$.location') location,json_extract(j.data,'$.arrangement') arrangement,
            json_extract(j.data,'$.salary_min') salary_min,json_extract(j.data,'$.salary_max') salary_max,
            json_extract(j.data,'$.requisition') requisition"""
            + where
            + " ORDER BY "
            + SORT[sort]
            + ",a.job_id LIMIT :limit OFFSET :offset",
            params,
        )
        for item in items:
            if (
                item["stage"] in ("ready", "recovery")
                and item["work"] in ("ready", "waiting_dot")
                and item["control"] == "active"
            ):
                job_id = item["job_id"]
                item["queue_issue"] = issues[job_id] if view == "setup" else queue_issue(db, job_id)
        return {
            "items": items,
            "total": one(db, "SELECT count(*)" + where, params)[0],
            "employers": rows(
                db,
                f"SELECT DISTINCT c.id,c.name {HISTORY} WHERE {VIEWS[view]} ORDER BY c.name COLLATE NOCASE",
                params,
            ),
        }


@tool(owner=True)
def application_detail(store, job_id: str):
    with store.tx(write=False) as db:
        job_id = history.current_job(db, job_id)
        app = dict(jobs.application(db, job_id))
        origin_id = app["origin_job_id"]
        submitted_id = origin_id or job_id
        origin = one(
            db,
            "SELECT job_id,title,applied_at FROM applications JOIN jobs ON jobs.id=job_id WHERE job_id=?",
            (origin_id,),
        )
        app["display_applied_at"] = one(
            db, f"SELECT {APPLIED_DATE} {HISTORY} WHERE a.job_id=?", (job_id,)
        )[0]
        job = one(db, "SELECT data, grade FROM jobs WHERE id=?", (job_id,))
        attempts = rows(
            db,
            """SELECT t.id,t.state,t.created,t.dispatched,t.resolved,s.answers,s.resume_id
              FROM attempts t LEFT JOIN submission_answers s ON s.attempt_id=t.id WHERE t.job_id=? ORDER BY t.rowid DESC""",
            (submitted_id,),
        )
        for attempt in attempts:
            attempt["answers"] = json.loads(attempt["answers"] or "[]")
        docs = rows(
            db,
            """SELECT id,name,approved,kind FROM documents WHERE id=?
            OR id IN (SELECT s.resume_id FROM attempts t JOIN submission_answers s ON s.attempt_id=t.id WHERE t.job_id=?)""",
            (
                jobs.application(db, origin_id)["resume_id"] if origin_id else app["resume_id"],
                submitted_id,
            ),
        )
        responses = rows(
            db,
            "SELECT field,prompt,answer,evidence,at FROM responses WHERE job_id=? ORDER BY rowid",
            (submitted_id,),
        )
        proofs = rows(
            db, "SELECT kind,ref,detail,at FROM proofs WHERE job_id=? ORDER BY at DESC", (submitted_id,)
        )
        for proof in proofs:
            proof["detail"] = json.loads(proof["detail"])
        workflow = rows(
            db,
            """SELECT t.at,t.state,t.reason FROM transitions t WHERE t.node_id=? ORDER BY t.id""",
            (app["node_id"],),
        )
        events = rows(
            db,
            "SELECT kind,at,subject AS job_id FROM events WHERE subject IN (?,?) ORDER BY id DESC LIMIT 100",
            (job_id, origin_id),
        )
        outcomes = rows(
            db,
            "SELECT job_id,kind,at,interview_stage,interview_at,active FROM outcome_events WHERE job_id IN (?,?) ORDER BY at DESC,id DESC",
            (job_id, origin_id),
        )
        posting = json.loads(job["data"])
        review_state = review.context(db, app, posting)
        current_grade = (
            jobs.evaluate_job(db, jobs.normalize_job(posting), job_id)
            if review_state["editable"]
            else json.loads(job["grade"])
        )
        if (
            app["stage"] == "review"
            and review_state["assessment"]
            and not current_grade.get("guided")
            and current_grade["decision"] != "unsuitable"
        ):
            current_grade["assessment_pending"] = True
        return {
            "application": app,
            "origin": dict(origin) if origin else None,
            "timeline": history.timeline(db, app, origin, events, outcomes),
            "queue_issue": queue_issue(db, job_id) if app["stage"] in ("ready", "recovery") else None,
            "posting": posting,
            "grade": current_grade,
            "review": review_state,
            "proofs": proofs,
            "responses": responses,
            "attempts": attempts,
            "documents": docs,
            "workflow": workflow,
            "events": events,
            "outcomes": outcomes,
            "mail_pending": bool(
                one(db, "SELECT 1 FROM mail_messages WHERE job_id=? AND review=1", (job_id,))
            ),
            "message_count": one(
                db, "SELECT count(*) FROM mail_messages WHERE job_id IN (?,?)", (job_id, origin_id)
            )[0],
        }


@tool(owner=True)
def resume_research(store, node_id: str):
    with store.tx() as db:
        graph.active(db)
        node = one(
            db,
            """SELECT n.step,n.state FROM nodes n JOIN runs r ON n.run_id=r.id WHERE n.id=?
            AND n.route='dot' AND n.step IN ('research','supplement','review_mail','investigate')
            AND r.control='active'""",
            (node_id,),
        )
        require(node and node["state"] == "blocked", "Choose an active interrupted research task.")
        graph.resume(db, node_id, "blocked")
        return {"resumed": True}


OUTREACH_VIEWS = {
    "review": "d.state='review'",
    "sent": "d.state='sent'",
    "declined": "d.state='declined'",
    "approved": "d.state='approved'",
    "today": "d.created>=:begin AND d.created<:end",
    "jobs": "n.job_id IS NOT NULL",
    "followup": "d.action='followup'",
    "replied": "d.action<>'followup' AND EXISTS(SELECT 1 FROM networking_replies m WHERE m.conversation_id=n.id)",
    "uncertain": "EXISTS(SELECT 1 FROM outreach_attempts a WHERE a.draft_id=d.id AND a.state='uncertain')",
}


@tool(owner=True)
def outreach_page(
    store,
    view: str = "review",
    search: str = "",
    offset: int = 0,
    limit: int = 20,
    include_selection: bool = False,
):
    require(
        view in OUTREACH_VIEWS and 0 <= offset <= 1_000_000 and 1 <= limit <= 50 and len(search) <= 300,
        "Choose a valid message page.",
    )
    with store.tx(write=False) as db:
        params = {**period(db), "q": search.strip(), "offset": offset, "limit": limit}
        query = """ FROM outreach_drafts d JOIN networking_candidates c ON c.id=d.candidate_id
            JOIN networking_conversations n ON n.id=d.conversation_id
            WHERE (:q='' OR instr(lower(c.name||' '||c.company||' '||d.recipient),lower(:q)))
            AND """ + OUTREACH_VIEWS[view]
        total = one(db, "SELECT count(*)" + query, params)[0]
        order = " ORDER BY c.score DESC,d.updated DESC,d.id"
        items = [
            outreach._review(db, draft)
            for draft in rows(
                db,
                "SELECT d.*" + query + order + " LIMIT :limit OFFSET :offset",
                params,
            )
        ]
        selection = []
        if include_selection:
            reviewed = {draft["id"]: draft for draft in items}
            for draft in rows(db, "SELECT d.*" + query + " AND d.state='review'" + order, params):
                item = reviewed.get(draft["id"]) or outreach._review(db, draft)
                if item["selectable"]:
                    selection.append(item)
        return {
            "total": total,
            "items": items,
            "documents": rows(db, "SELECT id,name FROM documents WHERE approved=1 ORDER BY name"),
            "sender": setting(db, "delivery_status", {}).get("state"),
            "selection": selection,
            "selection_limit": outreach.MAX_REVIEW_BATCH,
        }
