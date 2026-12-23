"""Read data from a private, offline Career Desk SQLite backup."""

import argparse
import base64
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import postings

FORMAT = "jobbot.career-desk"
VERSION = 1
CATEGORIES = (
    "jobs",
    "applications",
    "evidence",
    "interviews",
    "answers",
    "knowledge",
    "documents",
    "preferences",
    "sources",
    "contacts",
    "correspondence",
    "employers",
)
HISTORICAL_STATUSES = {
    "applied",
    "interview",
    "assessment",
    "offer",
    "rejected",
    "withdrawn",
    "uncertain",
}
SUBMISSION_STATES = {"none", "pending", "confirmed", "confirmed_manual", "manual"}
INTERVIEW_STAGES = {"needs_scheduling", "scheduled", "awaiting_outcome"}
MAIL_CATEGORIES = {"receipt", "rejection", "interview", "assessment", "question", "other"}
EVENT_KINDS = ("submitted", "email_receipt", "reconciled", "interview_stage")
SOURCE_KINDS = {"greenhouse", "lever", "lever_eu", "ashby", "rss", "careers", "remotive"}
QUERY_IDS = {
    "gh_jid",
    "job",
    "jobid",
    "job_id",
    "jobreqid",
    "postingid",
    "posting_id",
    "req",
    "reqid",
    "req_id",
    "requisitionid",
    "requisition_id",
}
PROFILE_FIELDS = {
    str: (
        "employment",
        "meeting_flexibility",
        "on_call",
        "travel",
        "targets",
        "secondary",
        "exclusions",
        "review_roles",
        "employer_exclusions",
        "salary_statement",
    ),
    int: (
        "salary_min",
        "salary_preferred_min",
        "salary_target_low",
        "salary_target_high",
        "salary_default",
        "earliest_hour",
        "latest_hour",
    ),
    bool: ("remote_only", "hours_confirmed", "apply_with_missing_terms", "cover_letters"),
    list: ("nonremote_locations",),
}
PREFERENCE_FIELDS = {
    int: ("daily_limit", "daily_match_limit", "min_score", "followup_days", "company_daily_limit")
}
PDF_LIMIT = 15_000_000


def _mode(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def private_path(path: Path) -> Path:
    """Validate every component before following a path into a private directory."""
    path = Path(path).expanduser().absolute()
    if path.drive.startswith("\\\\") or any(
        p.casefold() in {"..", ".git"} or ":" in p or (os.name == "nt" and p.endswith((".", " ")))
        for p in path.parts[1:]
    ):
        raise ValueError("Choose a local private path outside Git without parent traversal.")
    for part in (*reversed(path.parents), path):
        entry = _mode(part)
        if entry is None:
            continue
        if (
            stat.S_ISLNK(entry.st_mode)
            or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("Private paths cannot traverse links or junctions.")
        if stat.S_ISDIR(entry.st_mode) and (
            _mode(part / ".git") is not None
            or all(_mode(part / marker) is not None for marker in ("HEAD", "objects", "refs"))
        ):
            raise ValueError("Place migration data outside Git checkouts.")
    return path


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) and "\x00" not in value else None


def _integer(value: object) -> int | None:
    if type(value) in (int, float) and 0 <= value <= 2**53 and math.isfinite(value):
        return int(value)
    return None


def _url(value: object) -> str | None:
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        return None
    try:
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username
            or url.password
            or "@" in url.netloc
        ):
            return None
        if url.port is not None and not 0 < url.port <= 65535:
            return None
        params = parse_qsl(url.query, max_num_fields=100, keep_blank_values=True)
        query = [
            (key, item)
            for key, item in params
            if (key.casefold() in QUERY_IDS and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", item))
            or (key == "jk" and re.fullmatch(r"[a-fA-F0-9]{16}", item))
        ]
        if (
            url.scheme == "https"
            and url.hostname in postings.GREENHOUSE
            and url.path.rstrip("/") == "/embed/job_app"
            and sum(key in {"for", "token"} for key, _ in params) == 2
            and (posting := postings.ats_posting(value))
            and len(posting[2]) <= 20
        ):
            query.extend([("for", posting[1]), ("token", posting[2])])
        return urlunsplit((url.scheme, url.netloc, url.path, urlencode(query), ""))
    except ValueError:
        return None


def _json(value: object, expected: type, default):
    try:
        parsed = json.loads(value) if isinstance(value, str) else None
    except (ValueError, RecursionError):
        return default
    return parsed if isinstance(parsed, expected) else default


def _record(row: dict, texts: str = "", dates: str = "", **fields) -> dict:
    record = {name: _text(row.get(name)) for name in texts.split()}
    record.update((name, _integer(row.get(name))) for name in dates.split())
    return {name: value for name, value in {**record, **fields}.items() if value is not None}


class _Snapshot:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.tables = {
            row[1] for row in db.execute("PRAGMA table_list") if row[0] == "main" and row[2] == "table"
        }
        self.records = {category: [] for category in CATEGORIES}
        self.warnings = []
        self.skipped = Counter()

    def rows(
        self,
        table: str,
        required: str,
        optional: str = "",
        *,
        label: str | None = None,
        matching: tuple[str, tuple] | None = None,
    ) -> list[dict]:
        if table not in self.tables:
            self.warnings.append(f"{label or table}: source table unavailable.")
            return []
        columns = {row[1] for row in self.db.execute(f'PRAGMA table_xinfo("{table}")') if not row[6]}
        required_columns = set(required.split())
        if not required_columns <= columns:
            self.warnings.append(f"{label or table}: source schema incompatible.")
            return []
        selected = sorted(required_columns | (set(optional.split()) & columns))
        order = "id" if "id" in selected else "key" if "key" in selected else ", ".join(selected)
        where, parameters = "", ()
        if matching:
            field, parameters = matching
            where = f"WHERE {field} IN ({', '.join('?' for _ in parameters)})"
        return [
            dict(row)
            for row in self.db.execute(
                f'SELECT {", ".join(selected)} FROM "{table}" {where} ORDER BY {order}', parameters
            )
        ]

    def add(self, category: str, record: dict, required: str = "") -> None:
        if not record.get("id") or not all(record.get(field) for field in required.split()):
            self.skipped[category] += 1
            return
        self.records[category].append(record)

    def jobs(self) -> set[str]:
        rows = self.rows(
            "job",
            "id company title url",
            "apply_url location description source posted_at status "
            "salary_min salary_max currency salary_period requirements applied_at updated_at document_id submission_state",
            label="jobs/applications",
        )
        for row in rows:
            record = _record(
                row,
                "id company title location description source",
                url=_url(row["url"]),
                apply_url=_url(row.get("apply_url")),
                closed=row.get("status") == "closed",
            )
            requirements = _json(row.get("requirements"), dict, {})
            posting = requirements.get("posting")
            if isinstance(posting, dict) and (requisition := _text(posting.get("requisition"))):
                record["requisition"] = requisition
            posted = _text(row.get("posted_at"))
            if posted:
                try:
                    record["posted_at"] = date.fromisoformat(posted[:10]).isoformat()
                except ValueError:
                    pass
            if row.get("currency") == "USD" and row.get("salary_period") == "year":
                record.update(_record(row, dates="salary_min salary_max"))
            prior = len(self.records["jobs"])
            self.add("jobs", record, "company title url")
            if len(self.records["jobs"]) == prior:
                continue
            jid = record["id"]
            status, submission = row.get("status"), row.get("submission_state")
            applied_at = _integer(row.get("applied_at"))
            if (
                status in HISTORICAL_STATUSES
                or submission in SUBMISSION_STATES - {"none"}
                or applied_at is not None
            ):
                self.add(
                    "applications",
                    _record(
                        row,
                        "document_id",
                        "applied_at updated_at",
                        id=jid,
                        job_id=jid,
                        status=status if status in HISTORICAL_STATUSES else "uncertain",
                        submission_state=submission if submission in SUBMISSION_STATES else "none",
                    ),
                )
            metadata = requirements.get("interview")
            stage = metadata.get("stage") if isinstance(metadata, dict) else None
            if status in {"interview", "assessment"}:
                self.add(
                    "interviews",
                    _record(
                        row,
                        dates="updated_at",
                        id=f"current:{jid}",
                        job_id=jid,
                        kind=status,
                        stage=stage if isinstance(stage, str) and stage in INTERVIEW_STAGES else None,
                    ),
                )
        return {job["id"] for job in self.records["jobs"]}

    def job_events(self, jobs: set[str]) -> None:
        rows = self.rows(
            "event",
            "id job_id kind",
            "details created_at",
            label="evidence/interview events",
            matching=("kind", EVENT_KINDS),
        )
        for row in rows:
            kind = row["kind"]
            category = "interviews" if kind == "interview_stage" else "evidence"
            if row["job_id"] not in jobs:
                self.skipped[category] += 1
                continue
            details = _json(row.get("details"), dict, {})
            if category == "interviews":
                stage = details.get("stage")
                if not isinstance(stage, str) or stage not in INTERVIEW_STAGES:
                    self.skipped[category] += 1
                    continue
                record = _record(row, "id job_id kind", "created_at", stage=stage)
            else:
                if kind == "email_receipt":
                    text = "Application receipt matched in email"
                elif kind == "submitted":
                    text = _text(details.get("receipt"))
                else:
                    text = _text(details.get("evidence"))
                    if not text and details.get("manual") is True:
                        text = _text(details.get("receipt"))
                record = _record(
                    row,
                    "id job_id kind",
                    "created_at",
                    text=text,
                    url=_url(details.get("url")),
                    message_id=_text(details.get("message_id")),
                )
            self.add(category, record, "job_id kind")

    def answers_and_knowledge(self) -> None:
        review = {
            r["answer_id"]: r
            for r in self.rows("answer_review", "answer_id state sources", label="answer approvals")
        }
        for row in self.rows("answer", "id question answer", "source updated_at", label="answers"):
            status = review.get(row["id"], {})
            ready = status.get("state") == "ready" and _json(status.get("sources"), list, None) == []
            answer = _record(
                row,
                "id answer source",
                "updated_at",
                prompt=_text(row["question"]),
                scope={},
                approved=ready and row.get("source") == "user",
            )
            self.add("answers", answer, "prompt answer")
        for row in self.rows(
            "evidence", "id category text source state", "updated_at", label="verified knowledge"
        ):
            if row["state"] == "verified":
                self.add(
                    "knowledge",
                    _record(row, "id category text source", "updated_at"),
                    "category text source",
                )

    def settings(self) -> dict:
        rows = self.rows(
            "setting",
            "key value",
            label="preferences/résumé selections",
            matching=("key", ("profile", "preferences", "resume_pair")),
        )
        settings = {row["key"]: _json(row["value"], dict, None) for row in rows}
        for key, allowlist in (("profile", PROFILE_FIELDS), ("preferences", PREFERENCE_FIELDS)):
            values = settings.get(key)
            if values is None:
                self.warnings.append(f"preferences: {key} settings unavailable or invalid.")
                continue
            for value_type, fields in allowlist.items():
                for field in fields:
                    if field not in values:
                        continue
                    value = values[field]
                    if type(value) is not value_type or (
                        value_type is list and not all(_text(item) for item in value)
                    ):
                        self.skipped["preferences"] += 1
                        continue
                    self.add("preferences", {"id": field, "key": field, "value": value})
        return settings.get("resume_pair") or {}

    def documents(self, folder: Path | None, selections: dict) -> None:
        rows = self.rows(
            "document",
            "id name kind approved purpose deleted_at",
            "path text sha256 created_at parent_id",
            label="documents",
        )
        for row in rows:
            if row["approved"] != 1 or row["purpose"] != "resume" or row["deleted_at"] is not None:
                continue
            kind, did = row["kind"], _text(row["id"])
            if kind not in {"pdf", "docx"} or not did:
                self.skipped["documents"] += 1
                continue
            digest = _text(row.get("sha256"))
            name = (_text(row.get("name")) or "").replace("\\", "/").rsplit("/", 1)[-1] or None
            slot = next((key for key in ("ai", "general") if selections.get(key) == did), None)
            record = _record(
                row,
                "text parent_id purpose",
                "created_at",
                id=did,
                name=name,
                kind=kind,
                approved=True,
                slot=slot,
                sha256=digest if digest and re.fullmatch(r"[0-9a-f]{64}", digest) else None,
            )
            if folder is not None and kind == "pdf" and name:
                content = _pdf(folder, row.get("path"), record.get("sha256"))
                if content is None:
                    self.skipped["PDF files"] += 1
                else:
                    record["content_base64"] = content
            self.add("documents", record, "name")

    def registrations(self) -> None:
        for row in self.rows("source", "id kind name locator enabled", "last_checked", label="sources"):
            kind, locator = row["kind"], _text(row["locator"])
            if kind in {"careers", "rss"}:
                locator = _url(locator)
            elif not locator or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", locator):
                locator = None
            if kind not in SOURCE_KINDS or row["enabled"] not in {0, 1}:
                self.skipped["sources"] += 1
                continue
            self.add(
                "sources",
                _record(
                    row, "id kind name", "last_checked", locator=locator, enabled=row["enabled"] == 1
                ),
                "kind name locator",
            )
        for row in self.rows(
            "employer_portal", "id company url", "created_at last_checked", label="employers"
        ):
            self.add(
                "employers",
                _record(row, "id company", "created_at last_checked", url=_url(row["url"])),
                "company url",
            )

    def contacts(self, jobs: set[str]) -> set[str]:
        email = {
            r["person_id"]: _text(r["address"])
            for r in self.rows("contact_email", "person_id state address", label="contact routes")
            if r["state"] == "found"
        }
        related = defaultdict(set)
        for row in self.rows("job_person", "job_id person_id", label="contact job mappings"):
            if row["job_id"] in jobs:
                related[row["person_id"]].add(row["job_id"])
        for row in self.rows(
            "person", "id name url", "role company status created_at updated_at", label="contacts"
        ):
            self.add(
                "contacts",
                _record(
                    row,
                    "id name role company status",
                    "created_at updated_at",
                    url=_url(row["url"]),
                    email=email.get(row["id"]),
                    job_ids=sorted(related[row["id"]]),
                ),
                "name url",
            )
        return {contact["id"] for contact in self.records["contacts"]}

    def correspondence(self, jobs: set[str], contacts: set[str]) -> None:
        links = defaultdict(list)
        for row in self.rows(
            "network_event",
            "id person_id channel status",
            "message_id created_at",
            label="contact correspondence mappings",
        ):
            contact_id = row["person_id"]
            if contact_id in contacts and type(row["id"]) is int:
                links[row.get("message_id")].append(row)
                self.add(
                    "correspondence",
                    _record(
                        row,
                        "channel status message_id",
                        "created_at",
                        id=f"network:{row['id']}",
                        category="networking",
                        contact_id=contact_id,
                    ),
                )
        for row in self.rows(
            "message", "id category job_id", "thread_id received_at", label="job correspondence mappings"
        ):
            jid, kind, mid = row["job_id"], row["category"], _text(row["id"])
            if not mid or kind not in MAIL_CATEGORIES or (jid not in jobs and mid not in links):
                continue
            self.add(
                "correspondence",
                _record(
                    row,
                    "category thread_id",
                    "received_at",
                    id=f"mail:{mid}",
                    message_id=mid,
                    job_id=jid if jid in jobs else None,
                ),
            )
            if jid in jobs and kind in {"interview", "assessment"}:
                self.add(
                    "interviews",
                    _record(
                        row, dates="received_at", id=f"mail:{mid}", job_id=jid, kind=kind, message_id=mid
                    ),
                )


def _pdf(folder: Path, value: object, digest: str | None) -> str | None:
    if not isinstance(value, str) or not digest:
        return None
    relative = Path(value.replace("\\", "/"))
    if (
        relative.is_absolute()
        or relative.anchor
        or len(relative.parts) != 2
        or relative.parts[0] != "documents"
    ):
        raise ValueError("A legacy résumé path is outside the supplied documents directory.")
    if relative.suffix.casefold() != ".pdf":
        return None
    path = private_path(folder / relative.name)
    mode = _mode(path)
    if mode is None or not stat.S_ISREG(mode.st_mode) or mode.st_size > PDF_LIMIT:
        return None
    with path.open("rb") as stream:
        content = stream.read(PDF_LIMIT + 1)
    if (
        len(content) > PDF_LIMIT
        or not content.startswith(b"%PDF-")
        or hashlib.sha256(content).hexdigest() != digest
    ):
        return None
    return base64.b64encode(content).decode("ascii")


def extract(source: Path, documents: Path | None = None) -> dict:
    """Extract versioned records from an explicitly selected offline SQLite file."""
    source = private_path(source)
    folder = private_path(documents) if documents is not None else None
    if not source.is_file() or (folder is not None and not folder.is_dir()):
        raise ValueError(
            "Supply an existing SQLite snapshot and, optionally, an existing documents directory."
        )
    if any(
        _mode(source.with_name(source.name + suffix)) is not None
        for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ValueError("Use a complete offline SQLite backup without WAL, SHM or journal sidecars.")
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            snapshot = _Snapshot(db)
            jobs = snapshot.jobs()
            snapshot.job_events(jobs)
            snapshot.answers_and_knowledge()
            selections = snapshot.settings()
            snapshot.documents(folder, selections)
            snapshot.registrations()
            contacts = snapshot.contacts(jobs)
            snapshot.correspondence(jobs, contacts)
    except sqlite3.Error:
        raise ValueError("The SQLite snapshot is unreadable or corrupt.") from None
    document_ids = {record["id"] for record in snapshot.records["documents"]}
    for category, field in (("applications", "document_id"), ("documents", "parent_id")):
        for record in snapshot.records[category]:
            if field in record and record[field] not in document_ids:
                del record[field]
    snapshot.warnings.extend(
        f"{category}: {count} incompatible or unavailable records omitted."
        for category, count in sorted(snapshot.skipped.items())
    )
    return {
        "format": FORMAT,
        "version": VERSION,
        "records": snapshot.records,
        "warnings": snapshot.warnings,
    }


def export_snapshot(source: Path, destination: Path, documents: Path | None = None) -> dict:
    """Publish the export atomically without replacing any existing destination."""
    target = private_path(destination)
    if _mode(target) is not None:
        raise ValueError("The export destination already exists.")
    if not target.parent.is_dir():
        raise ValueError("Choose an existing private destination directory.")
    snapshot = extract(source, documents)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=target.parent, delete=False
    ) as stream:
        temp = Path(stream.name)
        try:
            json.dump(snapshot, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.link(temp, target)
        except FileExistsError:
            raise ValueError("The export destination already exists.") from None
        finally:
            stream.close()
            temp.unlink(missing_ok=True)
    return snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--documents", type=Path)
    args = parser.parse_args()
    try:
        snapshot = export_snapshot(args.source, args.destination, args.documents)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    except OSError:
        parser.exit(1, "Unable to read the private snapshot or write the private export.\n")
    print(
        json.dumps(
            {
                "counts": {key: len(rows) for key, rows in snapshot["records"].items()},
                "warnings": snapshot["warnings"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
