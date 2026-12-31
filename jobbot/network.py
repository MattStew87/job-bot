"""Durable, bounded contact research for Dot."""

import hashlib
import json
import re
import sqlite3
from itertools import cycle, islice
from typing import Annotated, Literal, NotRequired, get_args
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field
from typing_extensions import TypedDict

from . import graph, mail_rules, scheduler
from .commands import Input, tool
from .contact_options import (
    LinkedInCheck,
    inspect_contact_options,
    linkedin_profile,
    more_menu_available,
    published_email,
)
from .db import dump, event, key, now, one, require, rows, save_setting, setting
from .outreach import OutreachMessage, create_initial_draft

Terms = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]], Field(max_length=30)
]


class Networking(Input):
    schools: Terms = []
    affiliations: Terms = []
    technical_fields: Terms = []
    job_families: Terms = []
    company_priorities: Terms = []
    hiring_managers: Terms = []
    professional_interests: Terms = []
    target: int = Field(50, ge=1, le=100)
    job_target: int = Field(3, ge=1, le=100)
    search_limit: int = Field(24, ge=1, le=60)
    candidate_limit: int = Field(300, ge=1, le=1000)
    time_limit: int = Field(3600, ge=30, le=604800)
    fit_threshold: int = Field(20, ge=1, le=100)
    hunter_proactive: bool = False


@tool(owner=True)
def networking_settings(store):
    with store.tx(write=False) as db:
        return Networking.model_validate(setting(db, "networking", {})).model_dump()


@tool(owner=True)
def save_networking(store, networking: Networking):
    with store.tx() as db:
        save_setting(db, "networking", networking.model_dump())
        event(db, "networking_updated")
    return networking.model_dump()


Preference = Literal[
    "schools",
    "affiliations",
    "technical_fields",
    "job_families",
    "company_priorities",
    "hiring_managers",
    "professional_interests",
]
EvidenceKind = Literal["professional", "company", "opening", Preference]
PREFERENCES = get_args(Preference)
EVIDENCE_KINDS = set(get_args(EvidenceKind))


class ResearchEvidence(TypedDict):
    kind: EvidenceKind
    topic: str
    excerpt: str
    url: str
    scope: NotRequired[str]


class ContactRoute(TypedDict):
    channel: str
    recipient: str
    evidence_url: str
    observation: str
    verified: bool
    free: bool


class ContactResearch(TypedDict):
    name: str
    profiles: NotRequired[list[str]]
    company: NotRequired[str]
    relationship: NotRequired[str]
    evidence: NotRequired[list[ResearchEvidence]]
    routes: NotRequired[list[ContactRoute]]
    linkedin_check: NotRequired[LinkedInCheck]
    message: NotRequired[OutreachMessage]


RELATIONSHIPS = {"hiring_manager": 50, "team_member": 35, "recruiter": 25, "alumni": 15, "referral": 15}
ROUTES = {
    "email": ("email", 3),
    "professional_email": ("email", 3),
    "message": ("linkedin_message", 2),
    "linkedin_message": ("linkedin_message", 2),
    "linkedin_direct_message": ("linkedin_message", 2),
    "connect": ("linkedin_connection", 1),
    "linkedin_connect": ("linkedin_connection", 1),
    "linkedin_connection": ("linkedin_connection", 1),
    "connection_request": ("linkedin_connection", 1),
}
QUERY_VARIANTS = (
    "professional bio and employer directory",
    "conference speaker and technical community",
    "professional profile and contact options",
    "association, contributor and meetup directories",
    "team pages and recent professional activity",
)
JOB_LANES = (
    ("hiring_manager", "identify the person responsible for this exact opening"),
    ("team", "people on the team for this opening"),
    ("recruiting", "recruiter assigned to this opening"),
    ("connections", "shared affiliations and verified referral routes for this team"),
)
LOSS_STAGES = (
    "invalid_candidate",
    "below_fit",
    "duplicate",
    "identity_conflict",
    "no_route",
    "linkedin_unable_to_check",
    "unrecognized_route",
    "unverified_route",
    "paid_route",
    "missing_evidence",
    "existing_conversation",
)


def _text(value, limit=300):
    if not isinstance(value, str):
        return ""
    printable = "".join(char if char.isprintable() else " " for char in value)
    return " ".join(printable.split())[:limit]


def _url(value, *, linkedin=False):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 2000
        or re.search(r"[\s\x00-\x1f]", value)
    ):
        return ""
    try:
        url = urlsplit(value)
        host = (url.hostname or "").lower()
        if (
            url.scheme not in {"http", "https"}
            or "." not in host
            or url.username
            or url.password
            or url.port
        ):
            return ""
    except ValueError:
        return ""
    if profile := linkedin_profile(value):
        return profile
    if linkedin:
        return ""
    return urlunsplit((url.scheme, host, url.path or "/", url.query, ""))


def _number(value, default, minimum, maximum):
    if value is None:
        value = default
    require(
        type(value) is int and minimum <= value <= maximum, f"Use a limit from {minimum} to {maximum}."
    )
    return value


def _plan(preferences, job, count):
    if job:
        role = " ".join(job.get(field, "") for field in ("company", "title", "requisition")).strip()
        role = role or job["id"]
        return [
            (
                lane,
                f"{role} {focus}, {QUERY_VARIANTS[(index // len(JOB_LANES)) % len(QUERY_VARIANTS)]}"
                + (
                    f", alternative evidence sources pass {index // (len(JOB_LANES) * len(QUERY_VARIANTS)) + 1}"
                    if index >= len(JOB_LANES) * len(QUERY_VARIANTS)
                    else ""
                ),
            )
            for index, (lane, focus) in enumerate(islice(cycle(JOB_LANES), count))
        ]
    preferred = {lane: list(dict.fromkeys(preferences.get(lane, []))) for lane in PREFERENCES}
    lanes = [
        (lane, terms[index])
        for index in range(max(map(len, preferred.values()), default=0))
        for lane, terms in preferred.items()
        if index < len(terms)
    ]
    lanes = lanes or [("professional", "professionals in relevant technical and career communities")]
    return [
        (
            lane,
            f"{term} {QUERY_VARIANTS[(index // len(lanes)) % len(QUERY_VARIANTS)]}"
            + (
                f", alternative evidence sources pass {index // (len(lanes) * len(QUERY_VARIANTS)) + 1}"
                if index >= len(lanes) * len(QUERY_VARIANTS)
                else ""
            ),
        )
        for index, (lane, term) in enumerate(islice(cycle(lanes), count))
    ]


def begin_search(
    db: sqlite3.Connection,
    *,
    job_id: str | None = None,
    trigger: str | None = None,
    job: dict | None = None,
    target: int | None = None,
    search_limit: int | None = None,
    candidate_limit: int | None = None,
    time_limit: int | None = None,
) -> dict:
    """Create or retrieve the search in the caller's write transaction."""
    require(job_id is None or bool(_text(job_id, 120)), "Choose a valid job.")
    require(job is None or (job_id and isinstance(job, dict)), "Job context requires a job ID.")
    require(
        trigger is None or (isinstance(trigger, str) and 0 < len(trigger) <= 300),
        "Invalid search trigger.",
    )
    trigger = trigger or key()
    if existing := one(db, "SELECT id,job_id FROM networking_searches WHERE trigger=?", (trigger,)):
        require(existing["job_id"] == job_id, "Search trigger is already associated with another job.")
        return _search_summary(db, existing["id"])
    graph.active(db)
    prefs = setting(db, "networking", {})
    require(isinstance(prefs, dict), "Networking preferences must be an object.")
    target = _number(target, prefs.get("job_target", 3) if job_id else prefs.get("target", 50), 1, 100)
    search_limit = _number(search_limit, prefs.get("search_limit", 24), 1, 60)
    candidate_limit = _number(candidate_limit, prefs.get("candidate_limit", 300), 1, 1000)
    time_limit = _number(time_limit, prefs.get("time_limit", 3600), 30, 604800)
    preferences = {
        name: [value for term in prefs.get(name, [])[:30] if (value := _text(term, 120))]
        for name in PREFERENCES
        if isinstance(prefs.get(name), list)
    }
    context = (
        {
            "id": job_id,
            **{
                field: _text((job or {}).get(field), 200)
                for field in ("company", "title", "requisition")
            },
            "url": _url((job or {}).get("url")),
        }
        if job_id
        else None
    )
    criteria = {
        "preferences": preferences,
        "job": context,
        "fit_threshold": _number(None, prefs.get("fit_threshold", 20), 1, 100),
        "hunter_job_specific_only": prefs.get("hunter_proactive") is not True,
        "cost_limit": 0,
    }
    search_id = key()
    created = now()
    db.execute(
        "INSERT INTO networking_searches VALUES(?,?,?,?,?,?,?,?,?)",
        (
            search_id,
            job_id,
            trigger,
            dump(criteria),
            target,
            search_limit,
            candidate_limit,
            created,
            created + time_limit,
        ),
    )
    db.executemany(
        "INSERT INTO networking_queries(id,search_id,position,lane,terms) VALUES(?,?,?,?,?)",
        (
            (key(), search_id, index, lane, terms)
            for index, (lane, terms) in enumerate(_plan(preferences, context, search_limit))
        ),
    )
    _queue(db, search_id)
    event(db, "networking_search_started", search_id, job_id=job_id)
    return _search_summary(db, search_id)


def _queue(db, search_id):
    run, _ = graph.start(db, "networking", key(), {"search_id": search_id}, budget=100)
    graph.add(
        db,
        run,
        "research",
        search_id,
        route="dot",
        resource="research:" + search_id,
        payload={"search_id": search_id},
    )


def _current(db, search_id):
    return one(
        db,
        """SELECT n.*,r.control FROM nodes n JOIN runs r ON n.run_id=r.id
        WHERE n.subject=? AND n.step='research' ORDER BY n.rowid DESC LIMIT 1""",
        (search_id,),
    )


def replenish(db, candidate_id):
    search_id = one(
        db,
        """SELECT q.search_id FROM networking_candidates c
        JOIN networking_queries q ON q.id=c.query_id WHERE c.id=?""",
        (candidate_id,),
    )[0]
    node = _current(db, search_id)
    if (
        node
        and node["state"] == "done"
        and _search_summary(db, search_id, limit=0)["status"] == "searching"
    ):
        _queue(db, search_id)


def retire_searches(db):
    for node in rows(
        db,
        """SELECT n.id FROM networking_searches s JOIN nodes n ON n.subject=s.id
        JOIN runs r ON n.run_id=r.id WHERE n.step='research' AND s.deadline<=?
        AND r.control='active' AND n.state NOT IN ('done','failed','cancelled')""",
        (now(),),
    ):
        graph.transition(db, node["id"], "done", reason="Research time limit reached")


def daily(db, date):
    trigger = "daily:" + date
    existing = one(db, "SELECT id FROM networking_searches WHERE trigger=?", (trigger,))
    search = begin_search(db, trigger=trigger) if not existing else {"id": existing[0]}
    return {"id": search["id"], "created": not existing, "kind": "networking"}


def daily_progress(db, date):
    search = one(db, "SELECT id FROM networking_searches WHERE trigger=?", ("daily:" + date,))
    if not search:
        return None
    summary = _search_summary(db, search["id"], limit=0)
    return {
        key: summary[key]
        for key in (
            "status",
            "target",
            "found",
            "ready",
            "shortfall",
            "losses",
            "limit_reasons",
            "queries_completed",
        )
    }


@tool()
def start_daily_networking(store):
    """Use the same local date and session as the scheduler."""
    with store.tx() as db:
        return daily(db, scheduler.local_time(scheduler.schedule(db), "networking").date().isoformat())


@tool()
def start_networking_search(
    store,
    job_id: str | None = None,
    trigger: str | None = None,
    target: int | None = None,
    search_limit: int | None = None,
    candidate_limit: int | None = None,
    time_limit: int | None = None,
):
    """Start one free research session. Use the same trigger when retrying."""
    from .jobs import job_data

    with store.tx() as db:
        return begin_search(
            db,
            job_id=job_id,
            trigger="session:" + trigger if trigger else None,
            job=job_data(db, job_id) if job_id else None,
            target=target,
            search_limit=search_limit,
            candidate_limit=candidate_limit,
            time_limit=time_limit,
        )


def _search_summary(db, search_id, *, offset=0, limit=50):
    search = one(db, "SELECT * FROM networking_searches WHERE id=?", (search_id,))
    require(search is not None, "Unknown networking search.")
    queries = rows(
        db,
        "SELECT id,position,lane,terms,completed FROM networking_queries WHERE search_id=? ORDER BY position",
        (search_id,),
    )
    cohort = """ FROM networking_candidates c JOIN networking_queries q ON q.id=c.query_id
        LEFT JOIN outreach_drafts d ON d.candidate_id=c.id AND d.action<>'followup'
        WHERE q.search_id=? """
    groups = rows(
        db,
        "SELECT c.status,d.state AS draft_state,count(*) AS n" + cohort + "GROUP BY c.status,d.state",
        (search_id,),
    )
    found = sum(g["n"] for g in groups)
    ready = sum(g["n"] for g in groups if g["draft_state"] in {"review", "approved", "sent"})
    limit_reasons = [
        reason
        for reason, reached in (
            ("time_limit", now() >= search["deadline"]),
            ("candidate_limit", found >= search["candidate_limit"]),
            ("search_limit", all(query["completed"] is not None for query in queries)),
        )
        if reached
    ]
    status = (
        "target_reached" if ready >= search["target"] else "exhausted" if limit_reasons else "searching"
    )
    node = _current(db, search_id)
    if node and status == "searching":
        if node["control"] in {"cancelled", "paused"}:
            status = node["control"]
        elif node["state"] in {"failed", "blocked"}:
            status = node["state"]
    pending = [query for query in queries if query["completed"] is None]
    next_queries = (
        pending[: 1 if search["job_id"] and queries[0]["completed"] is None else 3]
        if status == "searching"
        else []
    )
    losses = dict.fromkeys((*LOSS_STAGES, "declined"), 0)
    for group in groups:
        stage = "declined" if group["draft_state"] == "declined" else group["status"]
        if stage in losses:
            losses[stage] += group["n"]
    page = (
        rows(
            db,
            """SELECT c.id,c.name,c.company,c.relationship,c.score,c.status,c.evidence,c.routes,c.linkedin_check,
        d.id AS draft_id,d.state AS draft_state"""
            + cohort
            + "ORDER BY c.score DESC,q.position,c.position LIMIT ? OFFSET ?",
            (search_id, limit, offset),
        )
        if limit
        else []
    )
    for candidate in page:
        candidate["evidence"] = json.loads(candidate["evidence"])
        candidate["routes"] = json.loads(candidate["routes"])
        candidate["linkedin_check"] = (
            json.loads(candidate["linkedin_check"]) if candidate["linkedin_check"] else None
        )
    return {
        **dict(search),
        "run_id": node["run_id"] if node else None,
        "node_id": node["id"] if node else None,
        "criteria": json.loads(search["criteria"]),
        "status": status,
        "ready": ready,
        "shortfall": max(search["target"] - ready, 0),
        "found": found,
        "losses": losses,
        "limit_reasons": limit_reasons,
        "queries_completed": len(queries) - len(pending),
        "remaining_candidates": search["candidate_limit"] - found,
        "next_queries": next_queries,
        "candidates": page,
        "next_candidate_offset": offset + limit if limit and offset + limit < found else None,
    }


@tool()
def get_networking_targets(store, search_id: str | None = None, offset: int = 0, limit: int = 50):
    """Retrieve ranked candidates and the next queries, or list recent sessions."""
    require(0 <= offset <= 1000 and 1 <= limit <= 100, "Use a valid candidate page.")
    with store.tx(write=False) as db:
        if search_id is not None:
            return _search_summary(db, search_id, offset=offset, limit=limit)
        searches = rows(db, "SELECT id FROM networking_searches ORDER BY created DESC,id DESC LIMIT 30")
        return [
            {
                k: v
                for k, v in _search_summary(db, search["id"], limit=0).items()
                if k not in {"candidates", "criteria"}
            }
            for search in searches
        ]


def _evidence(candidate):
    return [
        {
            "kind": item["kind"],
            "topic": topic,
            "excerpt": excerpt,
            "url": url,
            "scope": _text(item.get("scope"), 200),
        }
        for item in candidate.get("evidence", [])
        if item.get("kind") in EVIDENCE_KINDS
        and (topic := _text(item.get("topic"), 140))
        and (excerpt := _text(item.get("excerpt"), 750))
        and (url := _url(item.get("url")))
    ]


def _route_channel(item):
    return _text(item.get("channel")).lower().replace("-", "_").replace(" ", "_")


def _routes(candidate, profiles):
    ranked = {}
    loss = "no_route"
    for item in candidate.get("routes", []):
        channel = _route_channel(item)
        if channel not in ROUTES:
            if loss == "no_route":
                loss = "unrecognized_route"
            continue
        if item.get("free") is not True or re.search(
            r"\b(?:in[ -]?mail|premium|paid|credits?|upgrade|not free|no free)\b",
            _text(item.get("observation"), 500),
            re.I,
        ):
            if loss in {"no_route", "unrecognized_route"}:
                loss = "paid_route"
            continue
        loss = "unverified_route"
        if (
            item.get("verified") is not True
            or not (url := _url(item.get("evidence_url")))
            or not (observation := _text(item.get("observation"), 500))
        ):
            continue
        channel, rank = ROUTES[channel]
        recipient = item.get("recipient", "")
        if channel == "email":
            recipient = published_email(recipient, observation)
            if not recipient:
                continue
        else:
            recipient = _url(recipient, linkedin=True)
            if (
                not recipient
                or _url(url, linkedin=True) != recipient
                or any(_url(profile, linkedin=True) and profile != recipient for profile in profiles)
                or re.search(
                    r"\b(?:disabled|pending|withdraw|already connected|unavailable|restricted)\b",
                    observation,
                    re.I,
                )
            ):
                continue
            option = r"\bmessag(?:e|ing)\b" if channel == "linkedin_message" else r"\bconnect(?:ion)?\b"
            if not re.search(option, observation, re.I):
                continue
            if channel == "linkedin_message" and not re.search(
                r"\b(?:free messag(?:es?|ing)|messag(?:e|ing)\b.{0,90}\bfor free|"
                r"messaging is free|1st(?:[ -]degree)?|first[ -]degree)\b|\"first\"",
                observation,
                re.I,
            ):
                continue
        ranked.setdefault(
            (channel, recipient),
            {
                "channel": channel,
                "recipient": recipient,
                "evidence_url": url,
                "observation": observation,
                "rank": rank,
            },
        )
    return sorted(ranked.values(), key=lambda route: (-route["rank"], route["recipient"])), loss


def _checked_linkedin(candidate, profiles, name):
    check = candidate.get("linkedin_check")
    if check is None:
        return None, [], "no_route"
    status = check.get("status")
    source = check.get("source_url", "")
    require(not source or _url(source), "A LinkedIn check source must be a valid web URL.")
    if status in {"profile_not_found", "unable_to_check"}:
        reason = check.get("reason", "")
        require(
            bool(_text(reason)) and len(reason) <= 300, "Explain the LinkedIn check outcome briefly."
        )
        require(status != "profile_not_found" or source, "Record the LinkedIn profile lookup source.")
        require(
            status != "profile_not_found"
            or not any(linkedin_profile(profile) for profile in {*profiles, source}),
            "A known LinkedIn profile requires inspection or an unable-to-check reason.",
        )
        return check, [], "no_route"
    require(status == "inspected", "Provide a valid LinkedIn check outcome.")
    profile = linkedin_profile(source)
    observed_name = check.get("observed_name", "")
    observations = check.get("observations", [])
    menu = check.get("more_menu")
    require(
        profile and name.casefold() == _text(observed_name, 150).casefold(),
        "A LinkedIn check must identify the matching person's profile.",
    )
    require(
        observations and menu in {"opened", "absent"},
        "Record the visible LinkedIn controls and More menu check.",
    )
    require(
        menu == "opened" or not more_menu_available(observations),
        "Inspect the available LinkedIn More menu before completing the check.",
    )
    result = inspect_contact_options(
        None,
        name=name,
        observed_name=observed_name,
        source_url=source,
        observations=observations,
        public=check.get("public", False),
    )
    profiles.add(profile)
    reasons = {diagnostic["reason"] for diagnostic in result["diagnostics"]}
    loss = next(
        (reason for reason in ("paid_route", "unverified_route") if reason in reasons), "no_route"
    )
    return check, result["routes"], loss


def _mentions(text, phrase):
    return bool(phrase and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.IGNORECASE))


def _responsible(excerpt):
    if re.search(r"\b(?:not|isn't|aren't|never|no longer|reposting|resharing)\b", excerpt, re.I):
        return False
    return bool(
        re.search(
            r"\b(?:i(?: am|['’]m) (?:(?:the |your )?hiring manager|hiring|leading (?:the )?hiring)"
            r"|reports? (?:directly )?to me|join my team|hiring for my team)\b",
            excerpt,
            re.I,
        )
    )


def _score(candidate, criteria, evidence):
    job = criteria["job"]
    relationship = _text(candidate.get("relationship"))
    preferred = criteria["preferences"]
    all_terms = [term for terms in preferred.values() for term in terms]
    relevant = [item for item in evidence if any(_mentions(item["excerpt"], term) for term in all_terms)]
    if job:
        opening_refs = {job["id"], job["url"], job["requisition"]} - {""}
        exact_opening = any(
            item["kind"] == "opening"
            and item["scope"] in opening_refs
            and not (
                job["requisition"]
                and mail_rules.requisitions(item["excerpt"]) - {job["requisition"].casefold()}
            )
            and (relationship != "hiring_manager" or _responsible(item["excerpt"]))
            and (
                (bool(job["url"]) and item["url"] == job["url"])
                or _mentions(item["excerpt"], job["requisition"])
                or (
                    _mentions(item["excerpt"], job["company"])
                    and _mentions(item["excerpt"], job["title"])
                )
            )
            for item in evidence
        )
        known_company = any(
            item["kind"] in {"company", "opening"} and _mentions(item["excerpt"], job["company"])
            for item in evidence
        )
        role_words = {
            word
            for word in re.findall(r"\w{3,}", job["title"].lower())
            if word
            not in {
                "senior",
                "principal",
                "staff",
                "junior",
                "lead",
                "manager",
                "engineer",
                "developer",
                "associate",
                "specialist",
                "remote",
                "and",
                "for",
            }
        }
        contextual = any(_mentions(item["excerpt"], word) for word in role_words for item in evidence)
        if relationship == "alumni":
            affiliations = [*preferred.get("schools", []), *preferred.get("affiliations", [])]
            contextual = any(
                _mentions(item["excerpt"], term) for term in affiliations for item in evidence
            )
        if relationship == "referral":
            contextual = any(_mentions(item["excerpt"], "referral") for item in evidence)
        eligible = exact_opening or (known_company and contextual and relationship != "hiring_manager")
        if not eligible or relationship not in RELATIONSHIPS:
            return 0, relationship
        score = 20 + RELATIONSHIPS[relationship]
    else:
        score = min(50, 20 + 10 * (len({item["kind"] for item in relevant}) - 1)) if relevant else 0
        if not all_terms and evidence:
            score = 20
    return score + min(len({item["url"] for item in evidence}), 5), relationship


def _record_candidate(db, search, query_id, position, candidate):
    criteria = search["criteria"]
    name = _text(candidate.get("name"), 120)
    evidence = _evidence(candidate)
    if not criteria["job"]:
        evidence = [item for item in evidence if _mentions(item["excerpt"], item["topic"])]
    profiles = {
        url
        for value in candidate.get("profiles", [])
        if (url := _url(value)) and (urlsplit(url).path != "/" or urlsplit(url).query)
    }
    routes, route_loss = _routes(candidate, profiles)
    fit, relationship = _score(candidate, criteria, evidence)
    linkedin_check = None
    if name and evidence and fit >= criteria["fit_threshold"]:
        linkedin_check, inspected_routes, checked_loss = _checked_linkedin(candidate, profiles, name)
        if linkedin_check:
            candidate = {
                **candidate,
                "routes": [
                    *[
                        item
                        for item in candidate.get("routes", [])
                        if ROUTES.get(_route_channel(item), ("", 0))[0] in {"", "email"}
                    ],
                    *inspected_routes,
                ],
            }
            routes, verified_loss = _routes(candidate, profiles)
            route_loss = next(
                (loss for loss in (checked_loss, verified_loss, route_loss) if loss != "no_route"),
                "no_route",
            )
    profiles.update(profile for route in routes if (profile := linkedin_profile(route["evidence_url"])))
    linkedin_profiles = {profile for profile in profiles if linkedin_profile(profile)}
    identities = {
        *(f"web:{profile}" for profile in profiles),
        *(
            f"email:{route['recipient']}" if route["channel"] == "email" else f"web:{route['recipient']}"
            for route in routes
        ),
    }
    score = fit + (routes[0]["rank"] if routes else 0)
    legacy_overlays = {
        f"web:{profile}/overlay/contact-info{suffix}"
        for profile in linkedin_profiles
        for suffix in ("", "/")
    }
    existing = {
        row["contact_id"]
        for identity in identities | legacy_overlays
        if (row := one(db, "SELECT contact_id FROM networking_identities WHERE identity=?", (identity,)))
    }
    conflict = len(existing) > 1 or len(linkedin_profiles) > 1
    contact_id = next(iter(existing)) if existing and not conflict else None
    status = "ready"
    if not name:
        status = "invalid_candidate"
    elif not evidence:
        status = "missing_evidence"
    elif fit < criteria["fit_threshold"]:
        status = "below_fit"
    elif conflict:
        status = "identity_conflict"
    elif contact_id and one(
        db,
        """SELECT 1 FROM networking_candidates c JOIN networking_queries q ON q.id=c.query_id
        WHERE c.contact_id=? AND q.search_id=? AND c.status='ready'""",
        (contact_id, search["id"]),
    ):
        status = "duplicate"
    elif contact_id and one(
        db, "SELECT 1 FROM networking_conversations WHERE contact_id=?", (contact_id,)
    ):
        status = "existing_conversation"
    elif not routes:
        require(
            linkedin_check is not None,
            "Record the LinkedIn check for this eligible candidate without a verified route.",
        )
        status = (
            "linkedin_unable_to_check" if linkedin_check["status"] == "unable_to_check" else route_loss
        )
    if not conflict and identities and name:
        if not contact_id:
            contact_id = key()
            db.execute("INSERT INTO networking_contacts VALUES(?,?,?)", (contact_id, name, now()))
        db.executemany(
            "INSERT OR IGNORE INTO networking_identities VALUES(?,?)",
            ((identity, contact_id) for identity in identities),
        )
    candidate_id = key()
    db.execute(
        """INSERT INTO networking_candidates(id,query_id,contact_id,position,name,company,status,relationship,score,evidence,routes,linkedin_check)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            candidate_id,
            query_id,
            contact_id,
            position,
            name,
            _text(candidate.get("company"), 150),
            status,
            relationship,
            score,
            dump(evidence),
            dump(routes),
            dump(linkedin_check) if linkedin_check else None,
        ),
    )
    if status == "ready":
        message = candidate.get("message")
        require(message is not None, "A ready candidate requires a Dot-written message.")
        create_initial_draft(db, candidate_id, contact_id, criteria["job"], routes[0], message)


@tool()
def save_contact_research(
    store, search_id: str, query_id: str, candidates: list[ContactResearch], token: str
):
    """Complete one planned query. Include unsuccessful candidates and draft a personal request for a quick call for each usable contact."""
    require(len(candidates) <= 100, "Record at most 100 candidates per query.")
    for candidate in candidates:
        require(
            all(len(candidate.get(field, [])) <= 20 for field in ("profiles", "evidence", "routes")),
            "Record at most 20 items per candidate field.",
        )
    raw = json.dumps(candidates, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    require(len(raw) <= 512_000, "Contact research is too large.")
    fingerprint = hashlib.sha256(raw).hexdigest()
    with store.tx() as db:
        query = one(
            db, "SELECT * FROM networking_queries WHERE id=? AND search_id=?", (query_id, search_id)
        )
        require(query is not None, "Unknown research query.")
        if query["completed"] is not None:
            require(query["result"] == fingerprint, "Research query is already completed.")
            return _search_summary(db, search_id)
        search = _search_summary(db, search_id)
        require(
            any(item["id"] == query_id for item in search["next_queries"]),
            "This query is no longer available.",
        )
        require(
            len(candidates) <= search["remaining_candidates"],
            "This result exceeds the remaining candidate budget.",
        )
        graph.owned(db, search["node_id"], token)
        for position, candidate in enumerate(candidates):
            _record_candidate(db, search, query_id, position, candidate)
        db.execute(
            "UPDATE networking_queries SET result=?,completed=? WHERE id=?",
            (fingerprint, now(), query_id),
        )
        event(db, "networking_query_completed", search_id, query_id=query_id, candidates=len(candidates))
        result = _search_summary(db, search_id)
        if result["status"] != "searching":
            graph.advance(
                db,
                search["node_id"],
                token,
                checkpoint={"ready": result["ready"], "status": result["status"]},
            )
        return result
