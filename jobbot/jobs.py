import json
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from . import graph, knowledge, outreach, saic
from .commands import tool
from .config import fingerprint, policy, preferences
from .db import dump, event, key, now, one, require, setting
from .postings import ats_posting, canonical_url, identities, specific_link
from .qualification import grade


def employer_id(value):
    return re.sub(
        r"\s+(inc|llc|corp|corporation|ltd|limited)$", "", " ".join(re.findall(r"\w+", value.casefold()))
    )


def normalize_job(data):
    require(isinstance(data, dict), "Expected one posting.")
    job = dict(data)
    for name in ("manual", "closed", "trusted_source", "possible_repost", "expiry_unverified"):
        require(type(job.get(name, False)) is bool, "Use boolean posting flags.")
    for attr in ("company", "title", "url"):
        require(
            isinstance(job.get(attr), str) and job[attr].strip(),
            "Provide an employer, title and job URL.",
        )
        job[attr] = job[attr].strip()
    for attr in (
        "company",
        "title",
        "description",
        "location",
        "apply_url",
        "source",
        "requisition",
        "posted_at",
    ):
        require(isinstance(job.get(attr, ""), str), "Posting fields must be text.")
    require(
        len(dump(job)) < 250000 and len(job["title"]) < 500 and len(job["company"]) < 300,
        "Posting too long.",
    )
    job["url"] = canonical_url(job["url"])
    require(specific_link(job["url"]), "Use a specific posting link.")
    if job.get("apply_url"):
        job["apply_url"] = canonical_url(job["apply_url"])
        require(specific_link(job["apply_url"]), "Verify the application route for this opening.")
    if job.get("expires"):
        try:
            deadline = datetime.fromisoformat(job["expires"])
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
            if deadline.timestamp() <= now():
                job["closed"] = True
        except (TypeError, ValueError, OverflowError):
            job["expiry_unverified"] = True
    if employer_id(job["company"]) in {"saic", "science applications international"} or any(
        saic.is_posting(job.get(k, "")) for k in ("url", "apply_url")
    ):
        job["manual"] = True
    return job


def terms(job):
    return {
        k: v
        for k, v in job.items()
        if k not in ("owner_reviewed", "trusted_source", "registration", "source")
    }


def evidence_scope(db, job_id, job):
    return fingerprint([job_id, terms(job), policy(db)])


def evidence(db, job_id, scope, *, clarification=False):
    return dict(
        db.execute(
            """SELECT question,note FROM requirement_evidence
           WHERE job_id=? AND scope=? AND clarification=? AND retired IS NULL ORDER BY id""",
            (job_id, scope, clarification),
        )
    )


def opening_evidence(db, job_id, job):
    scope = evidence_scope(db, job_id, job)
    return {
        f"opening-{job_id}-{i}": {"question": question, "note": note, "confirmation": not clarification}
        for i, (question, note, clarification) in enumerate(
            db.execute(
                """SELECT question,note,clarification FROM requirement_evidence
                WHERE job_id=? AND scope=? AND retired IS NULL ORDER BY id""",
                (job_id, scope),
            )
        )
    }


def retire_posting_evidence(db, job_id):
    db.execute(
        "UPDATE requirement_evidence SET retired=? WHERE job_id=? AND retired IS NULL",
        (now(), job_id),
    )
    db.execute(
        "UPDATE questions SET suggestion=NULL,evidence=NULL WHERE job_id=? AND answer_id IS NULL",
        (job_id,),
    )


def assess(db, job, confirmed):
    prefs = preferences(db)
    guided = setting(db, "guided", False) and not job.get("manual")
    if guided:
        # Codex compares duties with target roles. Keep explicit title exclusions.
        prefs["roles"] = []
        office = re.sub(r"\b(hybrid|on[- ]?site)\b", "", job.get("location", ""), flags=re.I)
        offices = {
            re.sub(r"[^a-z0-9]", "", part) for part in re.split(r"\s+or\s+|[·;|/]", office.casefold())
        } - {""}
        if any(
            re.sub(r"[^a-z0-9]", "", variant.casefold()) in offices
            for place in setting(db, "local_exceptions", [])
            if place in prefs["locations"]
            for variant in (place, place.split(",")[0])
        ):
            prefs["arrangements"] = list(dict.fromkeys([*prefs["arrangements"], "onsite", "hybrid"]))
    result = grade(job, setting(db, "profile", {}), prefs, confirmed=confirmed, guided=guided)
    if (job.get("expiry_unverified") or job.get("possible_repost")) and result["decision"] == "eligible":
        result.update(decision="insufficient", score=0)
        result["reasons"].append("Verify posting history or expiration before applying.")
    return result


def evaluate_job(db, job, job_id=None):
    facts = evidence(db, job_id, evidence_scope(db, job_id, job)) if job_id else {}
    base = assess(db, job, frozenset(facts))
    if job_id and setting(db, "guided", False):
        from .intelligence import combine, stamp

        rank = setting(db, "rank:" + job_id)
        if rank and rank.get("stamp") == stamp(db, job, job_id):
            result = combine(base, rank)
            if result.get("fit_warning"):
                from .shortlist import warning_accepted

                result["fit_accepted"] = warning_accepted(db, job_id, job, rank)
            return result
        if (
            not job.get("manual")
            and base["decision"] != "unsuitable"
            and (rank or opening_evidence(db, job_id, job))
        ):
            if base["decision"] == "eligible":
                base["decision"] = "clarify"
            base["assessment_pending"] = True
    return base


def grade_inputs(db, job_id, job):
    scope = evidence_scope(db, job_id, job)
    facts = evidence(db, job_id, scope)
    clarification = evidence(db, job_id, scope, clarification=True)
    return fingerprint(
        ["grade-v2", scope, facts, *([clarification] if clarification else [])]
    ), frozenset(facts)


def preview_grade(db, job, job_id):
    if setting(db, "guided", False):
        return evaluate_job(db, job, job_id)
    grade_key, confirmed = grade_inputs(db, job_id, job)
    saved = one(db, "SELECT grade FROM jobs WHERE id=? AND grade_key=?", (job_id, grade_key))
    return json.loads(saved[0]) if saved else assess(db, job, confirmed)


def aliases(job):
    found = identities(job)
    if job.get("requisition"):
        found.append("company-req:" + employer_id(job["company"]) + ":" + job["requisition"].casefold())
    return sorted(set(found))


def identity_match(db, keys):
    require(keys, "Posting lacks a stable identity.")
    matches = {
        row[0]
        for alias in keys
        for row in db.execute("SELECT job_id FROM identities WHERE alias=?", (alias,))
    }
    require(len(matches) < 2, "Posting aliases refer to different jobs. Review the route.")
    return next(iter(matches), None)


def same_opening(db, job, keys=None):
    if match := identity_match(db, keys if keys is not None else aliases(job)):
        return match, False
    description = " ".join(job.get("description", "").lower().split())
    if len(description) < 80:
        return None, False
    for row in db.execute(
        """SELECT id,data FROM jobs WHERE employer=? AND lower(title)=lower(?)
                          ORDER BY updated DESC LIMIT 100""",
        (employer_id(job["company"]), job["title"]),
    ):
        old = json.loads(row["data"])
        if old.get("location", "").casefold() != job.get("location", "").casefold():
            continue
        if old.get("requisition") and job.get("requisition"):
            continue
        before = " ".join(old.get("description", "").lower().split())
        if before == description:
            return row["id"], False
        if SequenceMatcher(None, before[:2500], description[:2500]).ratio() >= 0.89:
            return None, True
    return None, False


def strategy(job, prefs):
    if job.get("manual"):
        return "manual"
    target = job.get("apply_url") or job["url"]
    host = urlsplit(target).hostname
    if host not in prefs["approved_hosts"] or host in prefs["dot_hosts"]:
        return "dot"
    board_hosts = {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards.eu.greenhouse.io",
        "job-boards.eu.greenhouse.io",
        "jobs.ashbyhq.com",
        "jobs.lever.co",
        "jobs.eu.lever.co",
    }
    if host in prefs["browser_hosts"] or (host in board_hosts and ats_posting(target)):
        return "browser"
    return "dot"


def sync_route(db, app, job, prefs):
    if app["stopped"] or app["applied_at"]:
        return
    strategy_name = strategy(job, prefs)
    if app["failures"] and strategy_name == "browser":
        strategy_name = "dot"
    if strategy_name == app["strategy"]:
        return
    db.execute(
        "UPDATE applications SET strategy=?,updated=? WHERE job_id=?",
        (strategy_name, now(), app["job_id"]),
    )
    node_id = app["node_id"]
    if not node_id:
        return
    route = "local" if strategy_name == "browser" else "dot"
    node = one(db, "SELECT state FROM nodes WHERE id=?", (node_id,))
    db.execute("UPDATE nodes SET route=? WHERE id=?", (route, node_id))
    if node["state"] == "running":
        graph.transition(
            db, node_id, "blocked", reason="Browser route changed. Check the previous session."
        )
    elif node["state"] in {"ready", "waiting_dot"}:
        if strategy_name == "manual":
            graph.transition(db, node_id, "cancelled", reason="Manual review only.")
            db.execute("UPDATE applications SET stage='review' WHERE job_id=?", (app["job_id"],))
        else:
            graph.transition(db, node_id, graph.READY[route])
    event(db, "application_route_changed", app["job_id"], strategy=strategy_name)


def preserve_repairs(db, job_id, previous, incoming):
    changes = db.execute(
        "SELECT fields,previous,revision FROM posting_changes WHERE job_id=? ORDER BY id DESC", (job_id,)
    ).fetchall()
    if not changes:
        return incoming
    current_repair = changes[0]["revision"] == fingerprint(terms(previous))
    links = set()
    for row in changes:
        before = json.loads(row["previous"])
        if current_repair and terms(incoming) == terms(before):
            return previous
        for field in {"url", "apply_url"}.intersection(json.loads(row["fields"])):
            if incoming.get(field) == before.get(field) and field in previous:
                links.add(field)
    for field in links:
        incoming[field] = previous[field]
    return incoming


def record_job(db, data, *, trusted=False, external_id=None, assessment=None, verified_aliases=()):
    job = normalize_job(data)
    sighting = job.get("source", "direct"), job["url"]
    job.pop("owner_reviewed", None)
    if not trusted:
        job.pop("registration", None)
    company = employer_id(job["company"])
    require(company, "Invalid employer.")
    keys = set(aliases(job))
    if trusted:
        keys.update(verified_aliases)
    job_id, repost = same_opening(db, job, keys)
    first = not job_id
    if first:
        job_id = external_id or key()
        job["trusted_source"] = trusted
        if repost:
            job["possible_repost"] = True
        result = assessment if assessment is not None and not repost else evaluate_job(db, job)
        db.execute("INSERT OR IGNORE INTO companies VALUES(?,?)", (company, job["company"]))
        db.execute(
            """INSERT INTO jobs(id,employer,title,data,manual,decision,score,grade,created,updated)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                job_id,
                company,
                job["title"],
                dump(job),
                int(bool(job.get("manual"))),
                result["decision"],
                result["score"],
                dump(result),
                now(),
                now(),
            ),
        )
        db.execute(
            """INSERT INTO applications(job_id,stage,strategy,created,updated)
                   VALUES(?,?,?,?,?)""",
            (
                job_id,
                "closed" if job.get("closed") else "review",
                strategy(job, preferences(db)),
                now(),
                now(),
            ),
        )
        event(db, "posting_reviewed", job_id, decision=result["decision"], score=result["score"])
    else:
        old = one(db, "SELECT * FROM jobs WHERE id=?", (job_id,))
        require(old["employer"] == company, "Posting employer conflicts with saved history.")
        previous = json.loads(old["data"])
        app = application(db, job_id)
        attempt = outstanding(db, job_id)
        if trusted and not app["stopped"] and not app["applied_at"]:
            require(
                previous["title"].casefold() == job["title"].casefold(),
                "The posting title changed. Verify this opening.",
            )
            if job.get("closed") and not attempt:
                close_posting(db, job_id)
            elif app["stage"] in {
                "review",
                "ready",
                "held",
                "needs_answer",
                "in_progress",
                "recovery",
                "verification",
                "awaiting_confirmation",
            }:
                job = preserve_repairs(db, job_id, previous, job)
                job["trusted_source"] = not app["review_required"]
                if old["manual"] or job.get("manual"):
                    job["manual"] = True
                if previous.get("possible_repost"):
                    job["possible_repost"] = True
                if terms(job) != terms(previous):
                    retire_posting_evidence(db, job_id)
                db.execute(
                    "UPDATE jobs SET data=?,manual=? WHERE id=?",
                    (dump(job), bool(job.get("manual")), job_id),
                )
                refresh_grade(db, job_id)
                if app["stage"] == "in_progress" and job != previous:
                    graph.transition(
                        db,
                        app["node_id"],
                        "blocked",
                        reason="Posting changed during application. Verify the opening.",
                    )
                    event(db, "opening_changed", job_id)
                sync_route(db, app, job, preferences(db))
        elif app["stage"] == "review" and not trusted:
            refresh_grade(db, job_id)
    for alias in sorted(keys):
        if not first and not trusted and alias not in aliases(previous):
            continue
        db.execute("INSERT OR IGNORE INTO identities VALUES(?,?)", (alias, job_id))
    db.execute(
        """INSERT INTO sightings VALUES(?,?,?,?,?) ON CONFLICT(job_id,source,url)
               DO UPDATE SET last_seen=excluded.last_seen""",
        (job_id, *sighting, now(), now()),
    )
    return job_id, first


def job_data(db, job_id):
    saved = one(db, "SELECT data FROM jobs WHERE id=?", (job_id,))
    require(saved, "Unknown job.")
    return json.loads(saved[0])


def application(db, job_id):
    a = one(db, "SELECT * FROM applications WHERE job_id=?", (job_id,))
    require(a, "Application not found.")
    return a


def outstanding(db, job_id):
    return one(db, "SELECT * FROM attempts WHERE job_id=? AND state<>'disproved'", (job_id,))


def close_posting(db, job_id):
    a = application(db, job_id)
    if (
        outstanding(db, job_id)
        or a["applied_at"]
        or a["stage"] in {"closed", "skipped", "rejected", "interview", "offer"}
    ):
        return
    db.execute(
        "UPDATE applications SET stage='closed',stopped=1,updated=? WHERE job_id=?", (now(), job_id)
    )
    if a["node_id"]:
        graph.transition(db, a["node_id"], "cancelled", reason="Employer closed this opening.")
    outreach.revoke_pending(db, job_id=job_id)
    event(db, "posting_closed", job_id)


def refresh_grade(db, job_id):
    job = normalize_job(job_data(db, job_id))
    grade_key, confirmed = grade_inputs(db, job_id, job)
    score = evaluate_job(db, job, job_id) if setting(db, "guided", False) else assess(db, job, confirmed)
    db.execute(
        "UPDATE jobs SET decision=?,score=?,grade=?,grade_key=?,updated=? WHERE id=?",
        (score["decision"], score["score"], dump(score), grade_key, now(), job_id),
    )
    return score


@tool(owner=True)
def reassess_job(store, job_id: str, revision: str | None = None):
    with store.tx() as db:
        app = application(db, job_id)
        if revision is not None:
            from .review import editable_posting, return_for_review

            app, job, _ = editable_posting(db, job_id, revision, False)
            if app["stage"] != "review":
                require(
                    app["stage"] != "held" and evaluate_job(db, job, job_id).get("assessment_pending"),
                    "No pending assessment for this opening.",
                )
                return_for_review(db, app)
                app = application(db, job_id)
        require(
            app["stage"] == "review" and not app["stopped"] and not outstanding(db, job_id),
            "Reassess an unattempted posting.",
        )
        result = refresh_grade(db, job_id)
        from .discovery import schedule_opening

        schedule_opening(db, job_id)
        event(db, "posting_reassessed", job_id, decision=result["decision"], score=result["score"])
        return result


def fit_floor(db, job, default):
    if not setting(db, "guided", False) or job.get("manual"):
        return default
    return max(default, setting(db, "employer_floors", {}).get(employer_id(job["company"]), 0))


def meets_fit(db, job, grade, minimum):
    if grade.get("fit_accepted"):
        return grade["score"] >= setting(db, "employer_floors", {}).get(employer_id(job["company"]), 0)
    return grade["decision"] == "eligible" and grade["score"] >= fit_floor(db, job, minimum)


def hold_reason(job, result, prefs):
    if result.get("guided"):
        return (result.get("referral") or None) if result["score"] >= 80 else None
    name = employer_id(job["company"])
    if name in {employer_id(x) for x in prefs["referral_companies"]}:
        return "A referral opportunity is recorded for this employer."
    if result["score"] >= prefs["hold_score"] and name in {
        employer_id(x) for x in prefs["priority_companies"]
    }:
        return "A strong match at a priority employer merits a hiring manager search."
    return None


def queue_application(db, job_id):
    if setting(db, "guided", False):
        from .config import authorized as live
        from .shortlist import authorized

        require(
            live(db) and authorized(db, job_id), "Approve this opening and enable applications first."
        )
    a = application(db, job_id)
    job = job_data(db, job_id)
    require(not a["review_required"], "An owner must review the updated opening.")
    require(
        not a["stopped"] and not a["hold"] and not outstanding(db, job_id) and not a["applied_at"],
        "Stopped, held or previously attempted.",
    )
    require(not job.get("manual"), "Manual review only.")
    if a["node_id"] and a["stage"] != "review":
        return a["stage"]
    prefs = preferences(db)
    result = refresh_grade(db, job_id)
    require(
        meets_fit(db, job, result, prefs["min_score"]),
        "Check eligibility and score.",
    )
    route = strategy(job, prefs)
    if a["failures"] and route == "browser":
        route = "dot"
    hold = None if a["released"] else hold_reason(job, result, prefs)
    stage = "held" if hold else "needs_answer" if knowledge.unanswered(db, job_id) else "ready"
    wait = "waiting_person" if stage != "ready" else None
    run, _ = graph.start(db, "application", job_id, {}, budget=30)
    node = graph.add(
        db,
        run,
        "apply",
        job_id,
        route="dot" if route == "dot" else "local",
        resource="browser:" + job_id,
        wait=wait,
    )
    if a["node_id"]:
        previous = one(
            db,
            "SELECT n.state,r.control FROM nodes n JOIN runs r ON r.id=n.run_id WHERE n.id=?",
            (node,),
        )
        require(
            node == a["node_id"]
            and previous["state"] == "waiting_person"
            and previous["control"] in {"active", "paused"},
            "The existing workflow cannot be restarted.",
        )
        target = "dot" if route == "dot" else "local"
        db.execute("UPDATE nodes SET route=? WHERE id=?", (target, node))
        graph.transition(db, node, wait or graph.READY[target], checkpoint={})
    if hold and not result.get("guided"):
        from .network import begin_search

        begin_search(db, job_id=job_id, job=job, trigger="job:" + job_id)
    db.execute(
        "UPDATE applications SET node_id=?,stage=?,strategy=?,hold=?,updated=? WHERE job_id=?",
        (node, stage, route, hold, now(), job_id),
    )
    event(db, "networking_hold" if hold else "application_" + stage, job_id, reason=hold)
    return stage


@tool()
def import_job(store, job: dict):
    with store.tx() as db:
        job_id, created = record_job(db, job)
        from .discovery import schedule_opening

        schedule_opening(db, job_id)
        row = one(db, "SELECT decision,score FROM jobs WHERE id=?", (job_id,))
        return {"job_id": job_id, "created": created, **dict(row)}


@tool(owner=True)
def prepare_application(store, job_id: str, revision: str | None = None):
    from .review import context

    with store.tx() as db:
        a = application(db, job_id)
        require(a["stage"] == "review", "Review a new posting before preparing it.")
        data = job_data(db, job_id)
        if revision is not None:
            require(
                context(db, a, data)["revision"] == revision,
                "The opening or evidence changed. Review it again.",
            )
        data["trusted_source"] = True
        data["owner_reviewed"] = True
        db.execute("UPDATE jobs SET data=? WHERE id=?", (dump(data), job_id))
        db.execute("UPDATE applications SET review_required=0 WHERE job_id=?", (job_id,))
        event(db, "opening_trusted", job_id)
        if setting(db, "guided", False):
            return {"stage": "review"}
        return {"stage": queue_application(db, job_id)}


@tool(owner=True)
def hold_application(store, job_id: str, reason: str):
    from .network import begin_search

    require(0 < len(reason.strip()) <= 500, "Provide a short reason for this hold.")
    with store.tx() as db:
        a = application(db, job_id)
        node = one(db, "SELECT state FROM nodes WHERE id=?", (a["node_id"],))
        require(
            a["stage"] == "ready"
            and not a["stopped"]
            and not a["applied_at"]
            and not outstanding(db, job_id)
            and node
            and node["state"] in {"ready", "waiting_dot"},
            "Hold a queued application before it starts.",
        )
        graph.transition(db, a["node_id"], "waiting_person", reason=reason)
        db.execute(
            "UPDATE applications SET hold=?,released=NULL,stage='held',updated=? WHERE job_id=?",
            (reason, now(), job_id),
        )
        event(db, "networking_hold", job_id, reason=reason)
        return begin_search(db, job_id=job_id, job=job_data(db, job_id))


@tool(owner=True)
def release_hold(store, job_id: str):
    with store.tx() as db:
        a = application(db, job_id)
        require(a["hold"] and a["stage"] == "held" and not a["stopped"], "No active hold.")
        stage = (
            "review"
            if a["review_required"]
            else "needs_answer"
            if knowledge.unanswered(db, job_id)
            else "ready"
        )
        db.execute(
            "UPDATE applications SET hold=NULL,released=?,stage=?,updated=? WHERE job_id=?",
            (now(), stage, now(), job_id),
        )
        if stage == "ready":
            graph.resume(db, a["node_id"], "waiting_person")
        elif stage == "review":
            from .discovery import schedule_opening

            schedule_opening(db, job_id)
        event(db, "hold_released", job_id)
        return {"released": True}


@tool(owner=True)
def skip_job(store, job_id: str, revision: str | None = None):
    from .review import context

    with store.tx() as db:
        a = application(db, job_id)
        require(
            not a["stopped"]
            and a["stage"]
            in {"review", "ready", "needs_answer", "verification", "held", "in_progress", "recovery"},
            "This application is no longer open.",
        )
        if revision is not None:
            require(
                context(db, a, job_data(db, job_id))["revision"] == revision,
                "This opening changed. Review it again.",
            )
        require(
            not a["applied_at"] and not outstanding(db, job_id),
            "Reconcile the previous submission first.",
        )
        db.execute(
            "UPDATE applications SET stage='skipped',stopped=1,updated=? WHERE job_id=?", (now(), job_id)
        )
        if a["node_id"]:
            graph.transition(db, a["node_id"], "cancelled", reason="Skipped by owner")
        outreach.revoke_pending(db, job_id=job_id)
        event(db, "job_skipped", job_id)
        return {"skipped": True}
