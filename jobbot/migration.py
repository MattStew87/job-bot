"""Import an allowlisted private export as one offline transaction."""

import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from . import config, knowledge, legacy, legacy_schema
from .commands import tool
from .db import (
    Problem,
    Store,
    dump,
    event,
    home,
    key,
    now,
    one,
    private_path,
    require,
    rows,
    save_setting,
    setting,
    verify,
)
from .import_history import History

REVIEW = {"answers", "knowledge", "preferences", "sources", "documents", "employers", "contacts"}


def _counts():
    return {kind: dict(new=0, duplicates=0, matched=0, review=0) for kind in legacy.CATEGORIES}


def _changes(db, snapshot, counts):
    pending = {category: [] for category in legacy.CATEGORIES}
    mapping = {category: {} for category in legacy.CATEGORIES}
    for category, items in snapshot["records"].items():
        seen = set()
        for item in items:
            identifier = item["id"]
            if identifier in seen:
                counts[category]["duplicates"] += 1
                continue
            seen.add(identifier)
            previous = one(
                db,
                "SELECT digest,entity_id FROM legacy_records WHERE category=? AND legacy_id=?",
                (category, identifier),
            )
            digest = config.fingerprint(item)
            if previous:
                require(
                    previous["digest"] == digest,
                    f"Record conflict in {category}. Import into a fresh store or reconcile the source snapshot.",
                )
                counts[category]["duplicates"] += 1
                mapping[category][identifier] = previous["entity_id"]
            else:
                pending[category].append((item, digest))
                counts[category]["new"] += 1
    return pending, mapping


def _offline(db):
    p = setting(db, "permissions", {})
    require(
        not any(p.get(k) for k in ("applications", "models", "outreach", "channels")),
        "Turn off production permissions before importing.",
    )
    require(
        setting(db, "worker", {}).get("at", 0) <= now() - 30
        and not one(db, "SELECT 1 FROM nodes WHERE state='running'"),
        "Stop the worker and reconcile running tasks before importing.",
    )
    require(
        not any(setting(db, "schedules", {}).get(k) for k in ("daily", "saic", "networking", "inbox")),
        "Turn off schedules before importing.",
    )


def _apply(db, snapshot, store=None):
    counts = _counts()
    pending, mapping = _changes(db, snapshot, counts)
    report = {
        "mode": "dry_run" if store is None else "unchanged",
        "counts": counts,
        "backup": None,
        "export_warnings": len(snapshot["warnings"]),
        "notices": {},
    }
    if not any(pending.values()):
        return report
    if store:
        _offline(db)
        report.update(mode="imported", backup=store.backup().name)
    batch = key()
    db.execute(
        "INSERT INTO legacy_imports VALUES (?,?,?,?,?)",
        (batch, config.fingerprint(snapshot), now(), report["backup"] or "", "{}"),
    )
    notices = Counter()
    history = History(db, snapshot["records"], mapping, notices)
    for category in (
        "documents",
        "jobs",
        "applications",
        "interviews",
        "evidence",
        "sources",
        "contacts",
        "correspondence",
        "answers",
        "knowledge",
        "preferences",
        "employers",
    ):
        for item, digest in pending[category]:
            entity, matched = history.insert(category, item)
            review = category in REVIEW
            mapping[category][item["id"]] = entity
            counts[category]["matched"] += int(matched)
            counts[category]["review"] += int(review)
            record = {k: v for k, v in item.items() if k != "content_base64"}
            db.execute(
                "INSERT INTO legacy_records VALUES(?,?,?,?,?,?,?)",
                (
                    category,
                    item["id"],
                    digest,
                    batch,
                    entity,
                    "review" if review else "history",
                    dump(record),
                ),
            )
    report["notices"] = dict(notices)
    db.execute("UPDATE legacy_imports SET counts=? WHERE id=?", (dump(report), batch))
    event(db, "history_imported", batch, records=sum(x["new"] for x in counts.values()))
    verify(db)
    return report


def _load(path):
    try:
        return legacy_schema.load_export(path)
    except ValueError as exc:
        raise Problem(str(exc)) from None


def _preview(path, snapshot):
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        if path.exists():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=15)) as src:
                require(one(src, "PRAGMA application_id")[0] == 0x4A4F4242, "Unknown store format.")
                src.backup(db)
        Store._migrate(db)
        db.execute("BEGIN")
        return _apply(db, snapshot)


def migrate(store: Store, source: Path, *, apply=False):
    snapshot = _load(source)
    if not apply:
        return _preview(store.path, snapshot)
    with closing(store.worker_lock()), store.tx() as db:
        return _apply(db, snapshot, store)


def run_import(root: Path | None, source: Path, *, apply=False):
    snapshot = _load(source)
    if not apply:
        return _preview(private_path((root or home()) / "jobbot.sqlite3"), snapshot)
    store = Store(root)
    with closing(store.worker_lock()), store.tx() as db:
        return _apply(db, snapshot, store)


PREFERENCES = {
    "salary_min": "min_salary",
    "daily_limit": "daily_target",
    "min_score": "min_score",
    "company_daily_limit": "employer_daily_limit",
    "apply_with_missing_terms": "apply_with_missing_terms",
}


def _preference(item):
    if attr := PREFERENCES.get(item["key"]):
        return attr, item["value"]
    if item["key"] == "remote_only" and item["value"] is True:
        return "arrangements", ["remote"]
    if item["key"] == "nonremote_locations":
        return "locations", item["value"]
    return None


def _review_digest(db, category, item, digest):
    if category == "preferences" and (change := _preference(item)):
        return config.fingerprint([digest, config.preferences(db)[change[0]]])
    return digest


def _action(category, item):
    if (
        category == "knowledge"
        and len(item["text"]) <= 5000
        and not knowledge.VERIFICATION.search(item["text"])
    ):
        return "use_evidence"
    if (
        category == "answers"
        and item["approved"]
        and len(item["answer"]) <= 5000
        and len(item["prompt"]) <= 5000
    ):
        try:
            _, scope = knowledge.identity(knowledge.Field(prompt=item["prompt"]), "", "")
        except ValueError:
            return None
        if scope == "global" and not knowledge.VERIFICATION.search(item["answer"]):
            return "save_answer"
    if category == "preferences" and _preference(item):
        return "apply_preference"
    return None


@tool(owner=True)
def imported_records(
    store, category: str = "answers", search: str = "", offset: int = 0, limit: int = 20
):
    require(
        category in legacy.CATEGORIES
        and len(search) <= 300
        and 0 <= offset <= legacy_schema.MAX_RECORDS
        and 1 <= limit <= 50,
        "Choose a valid import page.",
    )
    with store.tx(write=False) as db:
        params = {"category": category, "query": search.strip(), "offset": offset, "limit": limit}
        query = " FROM legacy_records WHERE category=:category AND (:query='' OR instr(lower(record),lower(:query)))"
        items = rows(
            db,
            "SELECT legacy_id,digest,state,entity_id,record"
            + query
            + " ORDER BY rowid LIMIT :limit OFFSET :offset",
            params,
        )
        for row in items:
            item = json.loads(row.pop("record"))
            row["digest"] = _review_digest(db, category, item, row["digest"])
            row["action"] = _action(category, item) if row["state"] == "review" else None
            row["details"] = {
                k: str(v)[:8000] + ("…" if len(str(v)) > 8000 else "")
                for k, v in item.items()
                if k != "id"
            }
            if category == "preferences" and (change := _preference(item)):
                attr, value = change
                row["details"]["current_" + attr] = str(config.preferences(db)[attr])
                row["details"]["proposed_" + attr] = str(value)
            if row["action"] == "save_answer":
                current = knowledge.profile_answer(
                    setting(db, "profile", {}), knowledge.Field(prompt=item["prompt"]), "global"
                )
                if current is not None:
                    row["details"]["current_profile"] = current
                    row["action"] = None
        latest = one(db, "SELECT at,counts,backup FROM legacy_imports ORDER BY rowid DESC LIMIT 1")
        return {
            "items": items,
            "total": one(db, "SELECT count(*)" + query, params)[0],
            "categories": {
                r[0]: r[1]
                for r in db.execute("SELECT category,count(*) FROM legacy_records GROUP BY category")
            },
            "latest": None
            if not latest
            else {
                "at": latest["at"],
                "backup": latest["backup"],
                "report": json.loads(latest["counts"]),
            },
        }


@tool(owner=True)
def accept_record(store, category: str, legacy_id: str, digest: str):
    with store.tx() as db:
        row = one(
            db,
            "SELECT * FROM legacy_records WHERE category=? AND legacy_id=? AND state='review'",
            (category, legacy_id),
        )
        require(row, "Refresh the imported record before reviewing it.")
        item = json.loads(row["record"])
        require(
            digest == _review_digest(db, category, item, row["digest"]),
            "Refresh the imported record before reviewing it.",
        )
        action = _action(category, item)
        if action == "use_evidence":
            entity = row["digest"]
        elif action == "save_answer":
            field = knowledge.Field(prompt=item["prompt"])
            topic, scope = knowledge.identity(field, "", "")
            require(
                knowledge.profile_answer(setting(db, "profile", {}), field, scope) is None,
                "This answer is already in the current profile. Review it in Settings.",
            )
            require(
                not one(
                    db, "SELECT 1 FROM knowledge WHERE scope=? AND topic=? AND active=1", (scope, topic)
                ),
                "Review the existing answer before making a correction.",
            )
            entity = knowledge.revise(
                db, topic, scope, item["prompt"], item["answer"], "reviewed_import"
            )
        elif action == "apply_preference":
            field, value = _preference(item)
            prefs = config.preferences(db)
            try:
                updated = config.Preferences.model_validate({**prefs, field: value})
            except ValueError:
                raise Problem("Set a supported value in Job preferences.") from None
            save_setting(db, "preferences", updated.model_dump())
            entity = field
        else:
            raise Problem("Review this item manually in the relevant settings.")
        config.revoke_applications(db)
        db.execute(
            "UPDATE legacy_records SET state='accepted',entity_id=? WHERE category=? AND legacy_id=?",
            (entity, category, legacy_id),
        )
        event(db, "import_accepted", category, action=action)
        return {"accepted": True}
