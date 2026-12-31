"""Collect postings and publish assessed jobs from independent sources."""

import json
import re
from collections import Counter
from dataclasses import dataclass, field

from . import graph, intelligence, jobs, readers, scheduler, screening, sources
from .commands import tool
from .config import policy, preferences
from .db import Problem, dump, event, now, one, require, rows, save_setting, setting
from .db import key as new_key

SAIC = {
    "kind": "saic",
    "name": "SAIC",
    "locator": "saic",
    "id": "saic",
    "enabled": True,
    "trusted": True,
}
MAX_SOURCE_RETRY_SECONDS = 900
QUALIFIED = {"ready", "held", "review", "manual"}


def start_search(db, kind, date, *, manual=False):
    graph.active(db)
    cfg = scheduler.schedule(db)
    prefs = preferences(db)
    require(prefs["roles"], "Save at least one target role before searching.")
    require(
        kind == "daily" or kind == "saic" and (cfg.saic or manual),
        "Enable the separate employer review first.",
    )
    trigger = date
    if kind == "saic" and manual:
        latest = latest_saic_attempt(db)
        if latest and latest["status"] in {"queued", "checking"}:
            return {"id": latest["id"], "created": False, "date": latest["date"]}
        trigger = date + ":manual:" + new_key()
    params = {
        "target": prefs["daily_target"],
        "max_grades": prefs["max_grades"],
        "threshold": cfg.saic_min_score if kind == "saic" else prefs["min_score"],
    }
    guided = kind == "daily" and setting(db, "guided", False)
    boards = (
        [SAIC]
        if kind == "saic"
        else sources.select_sources(db, None if guided else prefs["max_sources"])
    )
    run, fresh = graph.start(db, kind, trigger, params, budget=len(boards) * 3 + 5)
    if fresh:
        children = []
        for board in boards:
            children.append(
                graph.add(
                    db,
                    run,
                    "fetch_source",
                    board["id"],
                    resource="source:" + board["id"],
                    payload=board,
                    max_failures=1 if kind == "saic" else 2,
                )
            )
            db.execute("UPDATE sources SET last_started=? WHERE id=?", (now(), board["id"]))
        graph.add(db, run, "rank_search", run, needs=children, resource="ranking")
        if kind == "daily" and cfg.platforms:
            supplement, _ = graph.start(
                db, "supplement", date, {"search": run}, budget=len(cfg.platforms) * 4
            )
            for site in cfg.platforms:
                graph.add(
                    db,
                    supplement,
                    "supplement",
                    site,
                    route="dot",
                    payload={
                        "search": run,
                        "platform": site,
                        "roles": prefs["roles"],
                        "excluded_title_terms": prefs["excluded_title_terms"],
                        "search_notes": prefs["search_notes"],
                        "locations": prefs["locations"],
                    },
                )
    return {"id": run, "created": fresh, "date": date}


def launch(store, kind):
    with store.tx() as db:
        date = scheduler.local_time(scheduler.schedule(db), kind).date().isoformat()
        return start_search(db, kind, date)


@tool()
def start_daily_search(store):
    return launch(store, "daily")


@tool()
def start_saic_review(store):
    return launch(store, "saic")


@tool(owner=True)
def check_saic_now(store):
    with store.tx() as db:
        date = scheduler.local_time(scheduler.schedule(db), "saic").date().isoformat()
        return start_search(db, "saic", date, manual=True)


def claim_search(store, owner):
    with store.tx() as db:
        return graph.claim(db, owner, steps=["fetch_source", "rank_search", "rank_opening"], ttl=900)


def fetch_batch(store, lease, fetch):
    src = lease["payload"]
    with store.tx(write=False) as db:
        graph.owned(db, lease["id"], lease["token"])
        sources.cooldown(db, src["id"])
        if src["kind"] != "saic":
            active = one(db, "SELECT enabled FROM sources WHERE id=?", (src["id"],))
            require(active and active[0], "Source disabled.")
    items = fetch({**src, "link_selector": src.get("selector", "")})
    require(isinstance(items, list) and len(items) <= 20000, "Reader limit reached.")
    serialized = dump(items)
    require(len(serialized.encode()) <= readers.MAX_SOURCE_BYTES, "Source exceeds its storage limit.")
    with store.tx() as db:
        graph.owned(db, lease["id"], lease["token"])
        db.execute(
            "INSERT INTO search_batches VALUES(?,?,?,?)",
            (lease["id"], lease["run_id"], serialized, len(items)),
        )
        db.execute(
            "UPDATE sources SET last_success=?,received=?,failure=NULL WHERE id=?",
            (now(), len(items), src["id"]),
        )
        graph.advance(db, lease["id"], lease["token"], checkpoint={"received": len(items)})


def priority(job, roles):
    words = set(re.findall(r"[\w+#]+", job["title"].casefold()))
    return max((len(role & words) / max(1, len(role)) for role in roles), default=0)


@dataclass
class Listing:
    job: dict
    trusted: bool
    priority: float = 0
    aliases: set[str] = field(default_factory=set)
    grade: dict | None = None
    rank: dict | None = None

    def evidence_order(self):
        closed = self.trusted and self.job.get("closed", False)
        return not self.trusted, not closed, -self.priority


def distinct_postings(pool: list[Listing], stats: Counter) -> list[Listing]:
    pool.sort(key=Listing.evidence_order)
    groups = {}
    owner = {}
    for index, listing in enumerate(pool):
        job = listing.job
        keys = set(jobs.aliases(job))
        matches = {owner[key] for key in keys if key in owner}
        if matches:
            stats["duplicates"] += 1
            if not listing.trusted:
                continue
            company = jobs.employer_id(job["company"])
            if any(
                jobs.employer_id(groups[i].job["company"]) != company
                or groups[i].job["title"].casefold() != job["title"].casefold()
                for i in matches
            ):
                continue
            for i in matches:
                keys.update(groups[i].aliases)
            if sum(key.startswith("company-req:") for key in keys) > 1:
                continue
            index = min(matches)
            stats["duplicates"] += len(matches) - 1
            for i in matches - {index}:
                del groups[i]
            listing = groups[index]
        listing.aliases = keys
        groups[index] = listing
        for key in keys:
            owner[key] = index
    return sorted(groups.values(), key=lambda item: (-item.priority, not item.trusted))


def distinct_descriptions(items, stats):
    """Mirror same_opening for a posting repeated at multiple URLs without a requisition."""
    seen = {}
    for item in sorted(items, key=Listing.evidence_order):
        job = item.job
        text = " ".join(job.get("description", "").lower().split())
        if len(text) >= 80:
            key = (
                jobs.employer_id(job["company"]),
                job["title"].casefold(),
                job.get("location", "").casefold(),
                text,
            )
            previous = seen.get(key)
            if previous and not (previous.job.get("requisition") and job.get("requisition")):
                stats["duplicates"] += 1
                continue
            seen[key] = item
        yield item


def candidates(db, run, kind, params, stats):
    prefs = preferences(db)
    roles = [set(re.findall(r"[\w+#]+", role.casefold())) for role in prefs["roles"]]
    pool = []
    for row in db.execute(
        """SELECT b.postings,n.payload FROM search_batches b JOIN nodes n ON b.node_id=n.id
            WHERE b.run_id=? ORDER BY n.rowid""",
        (run,),
    ):
        src = json.loads(row["payload"])
        stats["succeeded"] += 1
        if kind != "saic":
            current = one(db, "SELECT enabled,trusted FROM sources WHERE id=?", (src["id"],))
            if not current or not current["enabled"]:
                continue
            src["trusted"] = bool(current["trusted"] and src["trusted"])
        for item in json.loads(row["postings"]):
            stats["received"] += 1
            try:
                job = jobs.normalize_job(item)
                if kind == "saic":
                    job["manual"] = True
                elif job.get("manual"):
                    stats["manual"] += 1
                    continue
                job["registration"] = src["id"]
                job.setdefault("source", src["kind"] + ":" + src["locator"])
                pool.append(Listing(job, src["trusted"], priority(job, roles) if kind == "daily" else 0))
            except (TypeError, ValueError):
                if kind == "saic":
                    raise
                stats["invalid"] += 1
    ranked = []
    graded = 0
    distinct = distinct_postings(pool, stats)
    guided = kind == "daily" and setting(db, "guided", False)
    if guided:
        active_aliases = {
            row[0]
            for row in db.execute(
                """SELECT i.alias FROM identities i JOIN applications a ON a.job_id=i.job_id
                   WHERE a.stopped=0 AND a.applied_at IS NULL"""
            )
        }
        updates = [
            item for item in distinct if item.trusted and active_aliases.intersection(item.aliases)
        ]
        distinct = list(distinct_descriptions(distinct, stats))
        strong, related = screening.screen(distinct, prefs, stats)
        distinct = strong + related
    for listing in distinct:
        if not guided and kind == "daily" and graded >= params["max_grades"]:
            stats["truncated"] += 1
            continue
        try:
            if guided:
                existing, repost = jobs.same_opening(db, listing.job, listing.aliases)
                if repost:
                    listing.job["possible_repost"] = True
            elif kind == "daily":
                existing = jobs.identity_match(db, listing.aliases)
            if kind == "daily" and existing:
                app = jobs.application(db, existing)
                if app["stopped"] or app["applied_at"]:
                    if guided:
                        stats["previously_handled"] += 1
                        continue
                    ranked.append(listing)
                    continue
            listing.grade = jobs.evaluate_job(db, listing.job)
            if guided and listing.grade["decision"] == "unsuitable":
                stats["incompatible"] += 1
                continue
            graded += 1
            ranked.append(listing)
        except (TypeError, ValueError):
            if kind == "saic":
                raise
            stats["invalid"] += 1
    if guided:

        def compatible(items):
            return [x for x in items if x.grade and x.grade["decision"] != "unsuitable"]

        return screening.mix(
            compatible(strong),
            compatible(related),
            stats,
        ), updates
    return sorted(ranked, key=lambda item: -item.grade["score"] if item.grade else 0), []


def reconcile_openings(store, lease, updates):
    """A changed or closed posting must invalidate prior approval even if it no longer ranks."""
    with store.tx() as db:
        graph.owned(db, lease["id"], lease["token"])
        for item in updates:
            if not one(
                db,
                "SELECT 1 FROM sources WHERE id=? AND enabled AND trusted",
                (item.job["registration"],),
            ):
                continue
            try:
                job_id = jobs.identity_match(db, item.aliases)
            except Problem:
                continue
            if not job_id or jobs.terms(jobs.job_data(db, job_id)) == jobs.terms(item.job):
                continue
            db.execute("SAVEPOINT reconcile")
            try:
                jobs.record_job(db, item.job, trusted=True, verified_aliases=item.aliases)
            except ValueError:
                db.execute("ROLLBACK TO reconcile")
                event(db, "posting_conflict", job_id)
            finally:
                db.execute("RELEASE reconcile")


def route(db, job_id, kind, params, already, trusted=True):
    app = jobs.application(db, job_id)
    job = jobs.job_data(db, job_id)
    row = one(db, "SELECT grade,decision,score FROM jobs WHERE id=?", (job_id,))
    if app["stage"] == "closed":
        return "closed"
    if app["stage"] != "review" or app["applied_at"] or jobs.outstanding(db, job_id) or app["stopped"]:
        return "history"
    if (
        kind == "daily"
        and setting(db, "guided", False)
        and row["decision"] == "eligible"
        and setting(db, "rank:" + job_id, {}).get("stamp") != intelligence.stamp(db, job, job_id)
    ):
        return "pending"
    if row["decision"] != "eligible":
        return row["decision"]
    if row["score"] < jobs.fit_floor(db, job, params["threshold"]):
        return "below_threshold"
    if kind == "saic":
        return "manual"
    if already >= params["target"]:
        return "outside_target"
    if setting(db, "guided", False):
        return "review"
    if app["review_required"] or not trusted or not job.get("trusted_source") or job.get("manual"):
        return "review"
    return jobs.queue_application(db, job_id)


def record_hit(db, run, kind, params, listing, already):
    job_id, _ = jobs.record_job(
        db,
        listing.job,
        trusted=listing.trusted,
        assessment=listing.grade,
        verified_aliases=listing.aliases,
    )
    if listing.rank and jobs.application(db, job_id)["stage"] == "review":
        saved = jobs.job_data(db, job_id)
        if intelligence.stamp(db, saved, job_id) == listing.rank["stamp"]:
            save_setting(db, "rank:" + job_id, listing.rank)
            jobs.refresh_grade(db, job_id)
    source = listing.job.get("source", "direct")
    outcome = publish_hit(db, run, kind, params, job_id, source, listing.trusted, already)
    return job_id, outcome


def publish_hit(db, run, kind, params, job_id, source, trusted, already):
    if one(db, "SELECT 1 FROM search_hits WHERE run_id=? AND job_id=?", (run, job_id)):
        return None
    outcome = route(db, job_id, kind, params, already, trusted)
    db.execute(
        """INSERT INTO search_hits SELECT ?,id,?,score,decision,grade,?,? FROM jobs WHERE id=?""",
        (run, outcome, source, now(), job_id),
    )
    return outcome


def count_hits(db, run):
    counts = {
        r["route"]: r["n"]
        for r in db.execute(
            "SELECT route,count(*) n FROM search_hits WHERE run_id=? GROUP BY route", (run,)
        )
    }
    return sum(counts.values()), sum(counts.get(item, 0) for item in QUALIFIED), counts


def rank(store, lease):
    run = lease["run_id"]
    with store.tx(write=False) as db:
        graph.owned(db, lease["id"], lease["token"])
        row = one(db, "SELECT kind,params,trigger_key,rowid AS position FROM runs WHERE id=?", (run,))
        kind, params = row["kind"], json.loads(row["params"])
        before = policy(db)
        stats = Counter({"succeeded": 0, "duplicates": 0, "truncated": 0, "invalid": 0, "received": 0})
        stats["failures"] = one(
            db, "SELECT count(*) FROM nodes WHERE run_id=? AND state='failed'", (run,)
        )[0]
        ranked, updates = candidates(db, run, kind, params, stats)
        guided = kind == "daily" and setting(db, "guided", False)
    paused = None
    if guided:
        if updates:
            reconcile_openings(store, lease, updates)
        try:
            intelligence.rerank(store, lease, ranked, target=params["target"])
        except (intelligence.Deferred, intelligence.DecisionFailure) as exc:
            paused = exc
        stats["assessed"] = sum(bool(item.rank) for item in ranked)
        stats["deferred"] = len(ranked) - stats["assessed"]
        ranked = [item for item in ranked if item.rank]
    with store.tx() as db:
        graph.owned(db, lease["id"], lease["token"])
        if kind == "saic" and one(
            db,
            "SELECT 1 FROM runs WHERE id=? AND (substr(trigger_key,1,10),rowid)>(?,?)",
            (setting(db, "latest_saic"), row["trigger_key"][:10], row["position"]),
        ):
            stats["status"] = "superseded"
            db.execute("UPDATE runs SET result=? WHERE id=?", (dump(stats), run))
            db.execute("DELETE FROM search_batches WHERE run_id=?", (run,))
            graph.advance(db, lease["id"], lease["token"], checkpoint=dict(stats))
            event(db, "search_superseded", run)
            return
        require(
            policy(db) == before and guided == (kind == "daily" and setting(db, "guided", False)),
            "Search policy changed while ranking.",
        )
        supplements = rows(
            db,
            """SELECT job_id,source FROM search_hits WHERE run_id=?
                AND route NOT IN ('ready','held')
                AND source IN (SELECT subject FROM nodes WHERE step='supplement'
                    AND json_extract(payload,'$.search')=search_hits.run_id)
                ORDER BY rowid""",
            (run,),
        )
        db.execute("DELETE FROM search_hits WHERE run_id=? AND route NOT IN ('ready','held')", (run,))
        _, qualified, _ = count_hits(db, run)
        for listing in ranked:
            db.execute("SAVEPOINT hit")
            try:
                _, outcome = record_hit(db, run, kind, params, listing, qualified)
                if outcome is None:
                    stats["duplicates"] += 1
                if outcome in QUALIFIED:
                    qualified += 1
            except ValueError:
                db.execute("ROLLBACK TO hit")
                if kind == "saic":
                    raise
                stats["invalid"] += 1
            finally:
                db.execute("RELEASE hit")
        for hit in supplements:
            outcome = publish_hit(db, run, kind, params, hit["job_id"], hit["source"], False, qualified)
            if outcome is None:
                stats["duplicates"] += 1
            if outcome in QUALIFIED:
                qualified += 1
        ok = bool(stats["succeeded"])
        stats["status"] = "waiting" if paused else "complete" if ok else "failed"
        if ok and not paused:
            save_setting(db, "latest_" + kind, run)
        db.execute("UPDATE runs SET result=? WHERE id=?", (dump(stats), run))
        if not paused:
            db.execute("DELETE FROM search_batches WHERE run_id=?", (run,))
            graph.advance(
                db,
                lease["id"],
                lease["token"],
                state="done" if ok else "failed",
                reason="" if ok else "No complete source reads.",
                checkpoint=dict(stats),
            )
            event(db, "results_published" if ok else "search_failed", run, qualified=qualified)
    if paused:
        raise paused


def opening_assessment(db, job_id, job):
    mark = intelligence.stamp(db, job, job_id)
    trigger = job_id + ":" + mark
    return one(
        db,
        """SELECT n.state,n.reason,r.control,r.id AS run_id FROM nodes n JOIN runs r ON r.id=n.run_id
           WHERE r.kind='assessment' AND n.step='rank_opening' AND n.subject=?
           AND (r.trigger_key=? OR r.trigger_key LIKE ?) ORDER BY r.rowid DESC LIMIT 1""",
        (job_id, trigger, trigger + ":%"),
    )


def refresh_reviews(db, after=0):
    if not setting(db, "guided", False) or setting(db, "paused") or setting(db, "restored"):
        return 0
    page = rows(
        db,
        """SELECT j.id,j.rowid AS cursor FROM jobs j JOIN applications a ON a.job_id=j.id
           LEFT JOIN settings s ON s.name='rank:'||j.id
           LEFT JOIN runs r ON r.id=json_extract(s.value,'$.run_id')
           WHERE j.rowid>? AND j.manual=0 AND a.stage='review' AND a.stopped=0
             AND j.decision IN ('insufficient','clarify','eligible') AND a.hold IS NULL AND a.applied_at IS NULL
             AND (s.name IS NULL OR r.control IN ('active','complete'))
             AND coalesce(json_extract(r.result,'$.status'),'')<>'waiting'
             AND NOT EXISTS (
                SELECT 1 FROM search_hits h JOIN runs pending ON pending.id=h.run_id
                WHERE h.job_id=j.id AND pending.kind='daily'
                  AND (pending.control='paused' OR (pending.control='active'
                      AND json_extract(pending.result,'$.status')='waiting')))
             AND NOT coalesce(json_extract(j.grade,'$.imported'),0)
             AND NOT EXISTS (SELECT 1 FROM settings WHERE name='usage_pause:'||r.id)
             AND NOT EXISTS (SELECT 1 FROM attempts WHERE job_id=j.id AND state<>'disproved')
           ORDER BY j.rowid LIMIT 10""",
        (after,),
    )
    for row in page:
        job_id = row["id"]
        job = jobs.normalize_job(jobs.job_data(db, job_id))
        if job.get("closed") or job.get("possible_repost"):
            continue
        if setting(db, "rank:" + job_id, {}).get("stamp") == intelligence.stamp(db, job, job_id):
            continue
        previous = opening_assessment(db, job_id, job)
        if not previous or previous["state"] == "done" and previous["control"] == "complete":
            if jobs.refresh_grade(db, job_id)["decision"] != "unsuitable":
                schedule_opening(db, job_id)
    return page[-1]["cursor"] if len(page) == 10 else 0


def schedule_opening(db, job_id, search=None):
    if not setting(db, "guided", False):
        return
    job = jobs.job_data(db, job_id)
    app = jobs.application(db, job_id)
    if (
        app["stage"] != "review"
        or app["stopped"]
        or app["applied_at"]
        or jobs.outstanding(db, job_id)
        or job.get("manual")
        or job.get("possible_repost")
    ):
        return
    mark = intelligence.stamp(db, job, job_id)
    if setting(db, "rank:" + job_id, {}).get("stamp") == mark:
        return
    previous = opening_assessment(db, job_id, job)
    if (
        previous
        and previous["state"] not in graph.TERMINAL
        and previous["control"] in {"active", "paused"}
    ):
        return
    trigger = job_id + ":" + mark
    if previous:
        trigger += ":" + new_key()
    if search is None:
        origin = one(
            db,
            """SELECT h.run_id FROM search_hits h JOIN runs r ON r.id=h.run_id
               WHERE h.job_id=? AND r.kind='daily' ORDER BY h.rowid DESC LIMIT 1""",
            (job_id,),
        )
        if origin:
            search = origin["run_id"]
    run, fresh = graph.start(db, "assessment", trigger, {"search": search})
    if fresh:
        graph.add(db, run, "rank_opening", job_id, resource="ranking", payload={"search": search})


def rank_opening(store, lease):
    job_id = lease["subject"]
    with store.tx(write=False) as db:
        graph.owned(db, lease["id"], lease["token"])
        job = jobs.normalize_job(jobs.job_data(db, job_id))
        facts = jobs.evidence(db, job_id, jobs.evidence_scope(db, job_id, job))
        listing = Listing(
            job, False, aliases=set(jobs.aliases(job)), grade=jobs.assess(db, job, frozenset(facts))
        )
    intelligence.rerank(store, lease, [listing])
    with store.tx() as db:
        graph.owned(db, lease["id"], lease["token"])
        app = jobs.application(db, job_id)
        search = lease["payload"].get("search")
        if (
            listing.rank
            and app["stage"] == "review"
            and not app["stopped"]
            and not jobs.outstanding(db, job_id)
            and intelligence.stamp(db, jobs.job_data(db, job_id), job_id) == listing.rank["stamp"]
        ):
            if search:
                listing.rank["run_id"] = search
            save_setting(db, "rank:" + job_id, listing.rank)
            jobs.refresh_grade(db, job_id)
            if search:
                params = json.loads(one(db, "SELECT params FROM runs WHERE id=?", (search,))[0])
                db.execute("DELETE FROM search_hits WHERE run_id=? AND job_id=?", (search, job_id))
                publish_hit(
                    db,
                    search,
                    "daily",
                    params,
                    job_id,
                    job.get("source", "direct"),
                    False,
                    count_hits(db, search)[1],
                )
        graph.advance(db, lease["id"], lease["token"])


def process(store, lease, *, fetch=None):
    try:
        if lease["step"] == "fetch_source":
            fetch_batch(store, lease, fetch or readers.fetch_source)
        elif lease["step"] == "rank_opening":
            rank_opening(store, lease)
        else:
            rank(store, lease)
    except (ValueError, OSError, TimeoutError) as exc:
        retry_after = 0
        if isinstance(exc, Problem):
            reason = str(exc)
        elif lease["step"] == "fetch_source":
            if isinstance(exc, readers.ReadError):
                reason = exc.reason
                retry_after = exc.retry_after
            elif isinstance(exc, OSError):
                reason = (
                    readers.Issue.TIMEOUT if isinstance(exc, TimeoutError) else readers.Issue.CONNECT
                )
            else:
                reason = readers.Issue.FORMAT
        else:
            reason = "Posting data could not be validated."
        with store.tx() as db:
            try:
                node = graph.owned(db, lease["id"], lease["token"], check_active=False)
            except Problem:
                return
            if (
                node["step"] == "fetch_source"
                and isinstance(exc, readers.ReadError)
                and exc.status == 429
            ):
                sources.defer_source(db, node["subject"], retry_after)
                if node["max_failures"] == 1 and retry_after <= MAX_SOURCE_RETRY_SECONDS:
                    db.execute("UPDATE nodes SET max_failures=2 WHERE id=?", (node["id"],))
            if node["control"] != "active" or setting(db, "paused"):
                graph.transition(db, node["id"], "ready", reason="Paused during read.")
                return
            if isinstance(exc, intelligence.DecisionFailure):
                run = lease["run_id"]
                save_setting(
                    db, "usage_pause:" + run, {"run_id": run, "reason": reason, "retryable": True}
                )
                graph.transition(db, node["id"], "waiting_person", reason=reason)
                db.execute("UPDATE runs SET used=used-1 WHERE id=?", (run,))
                return
            if isinstance(exc, intelligence.Deferred):
                reset = setting(db, "usage_pause:" + lease["run_id"], {}).get("resets_at")
                graph.transition(
                    db, node["id"], "retry", reason=reason, due=max(now() + 60, reset or now() + 600)
                )
                db.execute("UPDATE runs SET used=used-1 WHERE id=?", (lease["run_id"],))
                return
            if node["step"] == "fetch_source":
                db.execute("UPDATE sources SET failure=? WHERE id=?", (reason, node["subject"]))
            graph.advance(
                db,
                node["id"],
                lease["token"],
                state="failed" if retry_after > MAX_SOURCE_RETRY_SECONDS else "retry",
                reason=reason,
                retry_after=retry_after,
            )


@tool()
def add_supplement(store, node_id: str, token: str, postings: list[dict]):
    require(0 < len(postings) <= 25, "Send one to 25 verified postings.")
    with store.tx() as db:
        node = graph.owned(db, node_id, token)
        require(
            node["route"] == "dot" and node["step"] == "supplement", "Claim supplemental work first."
        )
        run = json.loads(node["payload"])["search"]
        session = one(db, "SELECT params,control FROM runs WHERE id=?", (run,))
        require(session and session["control"] in {"active", "complete"}, "Search stopped.")
        params = json.loads(session["params"])
        _, qualified, _ = count_hits(db, run)
        added = []
        for data in postings:
            job = jobs.normalize_job({**data, "source": node["subject"]})
            job_id, outcome = record_hit(db, run, "daily", params, Listing(job, False), qualified)
            if outcome:
                schedule_opening(db, job_id, run)
                added.append(job_id)
                if outcome in QUALIFIED:
                    qualified += 1
        return {"added": len(added), "jobs": added}


def results(db, run, limit, *, manual_only=False):
    row = one(db, "SELECT * FROM runs WHERE id=? AND kind IN ('daily','saic')", (run,))
    require(row, "Unknown search.")
    params = json.loads(row["params"])
    stats = json.loads(row["result"])
    evaluated, qualified, counts = count_hits(db, run)
    hits = rows(
        db,
        """SELECT h.job_id,h.score,h.route,h.decision,h.source,c.name company,j.title,
            json_extract(j.data,'$.url') url,json_extract(j.data,'$.location') location
            FROM search_hits h JOIN jobs j ON h.job_id=j.id JOIN companies c ON c.id=j.employer
            WHERE run_id=? AND (NOT ? OR route='manual') ORDER BY h.score DESC,h.rowid LIMIT ?""",
        (run, manual_only, limit),
    )
    shortfall = max(0, params["target"] - qualified) if row["kind"] == "daily" else None
    return {
        "id": run,
        "kind": row["kind"],
        "date": row["trigger_key"][:10] if row["kind"] == "saic" else row["trigger_key"],
        "status": stats.get("status", "failed" if row["control"] == "complete" else row["control"]),
        **stats,
        "target": params["target"] if shortfall is not None else None,
        "counts": counts,
        "evaluated": evaluated,
        "qualified": qualified,
        "shortfall": shortfall,
        "jobs": hits,
    }


@tool()
def get_search_results(store, run_id: str | None = None, limit: int = 40):
    require(1 <= limit <= 500, "Limit search results to 1–500.")
    with store.tx(write=False) as db:
        if not run_id:
            latest = one(
                db, "SELECT id FROM runs WHERE kind='daily' ORDER BY created DESC,rowid DESC LIMIT 1"
            )
            if not latest:
                return {"status": "not_started", "jobs": []}
            run_id = latest[0]
        return results(db, run_id, limit)


def latest_saic_attempt(db):
    run = one(
        db,
        """SELECT id,trigger_key,control,result FROM runs WHERE kind='saic'
           ORDER BY substr(trigger_key,1,10) DESC,rowid DESC LIMIT 1""",
    )
    if not run:
        return None
    status = run["control"]
    reason = None
    retry_at = None
    if status == "active":
        running = one(
            db,
            "SELECT 1 FROM nodes WHERE run_id=? AND state='running' AND expires>?",
            (run["id"], now()),
        )
        status = "checking" if running else "queued"
        if not running:
            retry_at = one(
                db,
                "SELECT min(due) FROM nodes WHERE run_id=? AND state='retry' AND due>?",
                (run["id"], now()),
            )[0]
    elif status == "complete":
        status = json.loads(run["result"]).get("status", "failed")
        if status == "failed":
            failed = one(
                db,
                "SELECT reason FROM nodes WHERE run_id=? AND state='failed' ORDER BY rowid LIMIT 1",
                (run["id"],),
            )
            reason = failed["reason"] if failed else None
    return {
        "id": run["id"],
        "date": run["trigger_key"][:10],
        "status": status,
        "reason": reason,
        "retry_at": retry_at,
    }


@tool()
def get_saic_review(store, limit: int = 5000):
    require(0 <= limit <= 5000, "Limit manual results to 0–5000.")
    with store.tx(write=False) as db:
        latest = setting(db, "latest_saic")
        published = (
            results(db, latest, limit, manual_only=True)
            if latest
            else {"status": "not_started", "jobs": []}
        )
        return {**published, "attempt": latest_saic_attempt(db)}
