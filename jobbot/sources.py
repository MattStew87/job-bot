from typing import Literal

from . import graph, jobs, readers, saic
from .commands import Input, tool
from .config import Text, fingerprint, revoke_applications
from .db import Problem, event, now, one, require, rows, save_setting, setting
from .postings import BOARD, public_url


class Source(Input):
    kind: Literal[
        "ashby",
        "greenhouse",
        "greenhouse_eu",
        "lever",
        "lever_eu",
        "remotive",
        "rss",
        "careers",
        "listing_page",
        "hn",
        "posting",
    ]
    locator: Text
    name: Text
    enabled: bool = False
    trusted: bool = False
    selector: str = ""


def validated_locator(source):
    kind, locator = source.kind, source.locator
    require(
        len(source.name) < 250 and len(source.selector) < 200, "Shorten the source name or selector."
    )
    if kind in {"careers", "rss", "posting", "listing_page"}:
        locator = public_url(locator)
        require(not saic.is_board(locator), "Use the separate employer workflow for this board.")
        if kind == "listing_page":
            locator = locator.removesuffix("/")
            require(
                locator in readers.LISTING_PAGES and not source.selector, "Unsupported listing page."
            )
        if kind == "careers":
            try:
                readers.career_selector(source.selector)
            except ValueError as exc:
                raise Problem(str(exc)) from exc
    elif kind == "hn":
        require(
            locator == "whoishiring" or (locator.isascii() and locator.isdigit() and len(locator) <= 20),
            "Use whoishiring or a thread ID.",
        )
    else:
        require(BOARD.fullmatch(locator), "Enter the public board identifier.")
    require(
        not source.trusted
        or kind in {"ashby", "greenhouse", "greenhouse_eu", "lever", "lever_eu", "careers", "posting"},
        "Use review for aggregated sources.",
    )
    return locator


def register(db, source, origin):
    kind, locator = source.kind, validated_locator(source)
    identity = fingerprint([kind, locator])
    if origin == "catalog" and one(db, "SELECT 1 FROM sources WHERE id=?", (identity,)):
        return identity
    db.execute(
        """INSERT INTO sources(id,name,kind,locator,selector,origin,enabled,trusted)
        VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,enabled=excluded.enabled,
        trusted=excluded.trusted,selector=excluded.selector""",
        (identity, source.name, kind, locator, source.selector, origin, source.enabled, source.trusted),
    )
    return identity


def load_catalog(db):
    if setting(db, "catalog_loaded"):
        return
    for record in readers.load_catalog():
        register(
            db, Source(**record, trusted=record["kind"] in {"ashby", "greenhouse", "lever"}), "catalog"
        )
    register(
        db,
        Source(name="Hacker News Who Is Hiring", kind="hn", locator="whoishiring", enabled=True),
        "built-in",
    )
    save_setting(db, "catalog_loaded", True)


def as_source(record):
    return {**record, "enabled": bool(record["enabled"]), "trusted": bool(record["trusted"])}


@tool(owner=True)
def list_sources(store):
    with store.tx() as db:
        load_catalog(db)
        return [as_source(r) for r in rows(db, "SELECT * FROM sources ORDER BY name COLLATE NOCASE")]


@tool(owner=True)
def save_source(store, source: Source):
    with store.tx() as db:
        load_catalog(db)
        source_id = register(db, source, "private")
        revoke_applications(db)
        event(db, "source_saved", source_id)
        return as_source(one(db, "SELECT * FROM sources WHERE id=?", (source_id,)))


@tool(owner=True)
def set_sources(store, ids: list[str], enabled: bool):
    require(0 < len(ids) <= 1000, "Choose one or more sources.")
    with store.tx() as db:
        load_catalog(db)
        for source_id in set(ids):
            require(
                db.execute("UPDATE sources SET enabled=? WHERE id=?", (enabled, source_id)).rowcount,
                "Unknown registration.",
            )
        revoke_applications(db)
        event(db, "sources_changed", enabled=enabled, count=len(set(ids)))
        return {"changed": len(set(ids))}


def cooldown(db, source_id):
    remaining = setting(db, "source_cooldowns", {}).get(source_id, 0) - now()
    if remaining > 0:
        raise readers.ReadError("Source returned HTTP 429.", status=429, retry_after=remaining)


def defer_source(db, source_id, delay):
    current = now()
    waiting = {key: end for key, end in setting(db, "source_cooldowns", {}).items() if end > current}
    waiting[source_id] = max(waiting.get(source_id, 0), current + max(5, delay))
    save_setting(db, "source_cooldowns", waiting)


def _failed_pair(db, source_id, replacement, target):
    graph.active(db)
    old = one(db, "SELECT * FROM sources WHERE id=?", (source_id,))
    require(
        old and old["enabled"] and not old["trusted"] and old["failure"] and not old["last_success"],
        "Only failed, unused review sources can be repaired.",
    )
    existing = None if source_id == target else one(db, "SELECT * FROM sources WHERE id=?", (target,))
    require(
        not existing
        or (
            existing["enabled"]
            and not existing["trusted"]
            and existing["name"].casefold() == replacement.name.casefold()
            and existing["selector"] == replacement.selector
        ),
        "Check the existing registration before combining sources.",
    )
    require(
        not one(
            db,
            """SELECT 1 FROM nodes WHERE step='fetch_source' AND subject IN (?,?)
                AND state NOT IN ('done','cancelled','failed')""",
            (source_id, target),
        ),
        "Wait for active source checks to finish.",
    )
    return dict(old), dict(existing) if existing else None


def recheck_failed(store, source_id: str, replacement: Source, diagnosis: str):
    """Repair a failed review feed without ever routing a listing to an application."""
    require(not replacement.trusted and replacement.enabled, "Use an enabled review source.")
    locator = validated_locator(replacement)
    target = fingerprint([replacement.kind, locator])
    with store.tx(write=False) as db:
        before = _failed_pair(db, source_id, replacement, target)
        cooldown(db, target)
    failure = None
    received = None
    try:
        items = readers.fetch_source(
            {**replacement.model_dump(), "locator": locator, "link_selector": replacement.selector}
        )
        for item in items:
            jobs.normalize_job(item)
        received = len(items)
    except readers.ReadError as exc:
        if exc.status == 429:
            with store.tx() as db:
                defer_source(db, target, exc.retry_after)
        # A retired board can point to an official site that requires an interactive browser.
        if before[1] or not (exc.status == 202 or exc.reason == readers.Issue.EMPTY):
            raise Problem(exc.reason) from None
        failure = exc.reason
    combined = before[1] is not None
    status = failure or f"{received} job{'s' if received != 1 else ''} read."
    note = f"{diagnosis}. {status}"
    with store.tx() as db:
        require(
            _failed_pair(db, source_id, replacement, target) == before, "Feed changed during recheck."
        )
        if not combined:
            register(db, replacement, "private")
        if target != source_id:
            db.execute("DELETE FROM sources WHERE id=? AND NOT trusted", (source_id,))
        db.execute(
            """UPDATE sources SET last_started=?,last_success=?,received=?,failure=?
                    WHERE id=? AND NOT trusted""",
            (now(), now() if not failure else None, received, failure, target),
        )
        db.execute(
            """UPDATE nodes SET checkpoint=json_set(coalesce(checkpoint,'{}'),'$.recheck',?)
                    WHERE id=(SELECT id FROM nodes WHERE step='fetch_source' AND state='failed'
                              AND (subject=? OR subject IN (
                                  SELECT subject FROM events WHERE kind='source_rechecked'
                                    AND json_extract(details,'$.registration')=?
                                    AND json_extract(details,'$.failure') IS NOT NULL))
                              ORDER BY updated DESC,rowid DESC LIMIT 1)""",
            (note, source_id, source_id),
        )
        event(
            db,
            "source_rechecked",
            source_id,
            registration=target,
            received=received,
            combined=combined,
            failure=failure,
        )
    return {"received": received, "failure": failure, "combined": combined}


def select_sources(db, count: int | None):
    load_catalog(db)
    return [
        as_source(r)
        for r in rows(
            db,
            """SELECT * FROM sources WHERE enabled=1
        ORDER BY coalesce(last_started,0),rowid LIMIT ?""",
            (-1 if count is None else count,),
        )
    ]
