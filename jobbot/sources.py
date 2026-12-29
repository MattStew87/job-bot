from typing import Literal

from . import readers, saic
from .commands import Input, tool
from .config import Text, fingerprint, revoke_applications
from .db import Problem, event, one, require, rows, save_setting, setting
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
        "hn",
        "posting",
    ]
    locator: Text
    name: Text
    enabled: bool = False
    trusted: bool = False
    selector: str = ""


def register(db, source, origin):
    kind, locator = source.kind, source.locator
    require(
        len(source.name) < 250 and len(source.selector) < 200, "Shorten the source name or selector."
    )
    if kind in {"careers", "rss", "posting"}:
        locator = public_url(locator)
        require(not saic.is_board(locator), "Use the separate employer workflow for this board.")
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
