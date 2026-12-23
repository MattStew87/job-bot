"""Validate an offline version 1 Career Desk export before import."""

import base64
import hashlib
import json
import re
from datetime import date
from pathlib import Path

from .legacy import (
    CATEGORIES,
    FORMAT,
    HISTORICAL_STATUSES,
    INTERVIEW_STAGES,
    MAIL_CATEGORIES,
    PDF_LIMIT,
    PREFERENCE_FIELDS,
    PROFILE_FIELDS,
    SOURCE_KINDS,
    SUBMISSION_STATES,
    VERSION,
    _url,
    private_path,
)

MAX_EXPORT_BYTES = 128 * 1024 * 1024
MAX_RECORDS = 250_000
MAX_BASE64 = ((PDF_LIMIT + 2) // 3) * 4
INVALID_TEXT = re.compile(r"[\x00\ud800-\udfff]")
PREFERENCE_TYPES = {
    name: kind
    for fields in (PROFILE_FIELDS, PREFERENCE_FIELDS)
    for kind, names in fields.items()
    for name in names
}


def _text(limit: int, *, empty: bool = False):
    def valid(value: object) -> bool:
        return (
            isinstance(value, str)
            and len(value) <= limit
            and (empty or bool(value.strip()))
            and INVALID_TEXT.search(value) is None
        )

    return valid


_identity = _text(256)
_label = _text(4096)
_body = _text(2 * 1024 * 1024)


def _integer(value: object) -> bool:
    return type(value) is int and 0 <= value < 2**53


def _timestamp(value: object) -> bool:
    return _integer(value) and value < 253402300800


def _boolean(value: object) -> bool:
    return type(value) is bool


def _one_of(choices):
    return lambda value: isinstance(value, str) and value in choices


def _web_url(value: object) -> bool:
    return _label(value) and _url(value) == value


def _date(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 10:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _filename(value: object) -> bool:
    return _label(value) and value not in {".", ".."} and "/" not in value and "\\" not in value


def _identity_list(value: object) -> bool:
    return isinstance(value, list) and len(value) <= MAX_RECORDS and all(map(_identity, value))


SCHEMAS = {
    "jobs": (
        {"company": _label, "title": _label, "url": _web_url, "closed": _boolean},
        {
            "apply_url": _web_url,
            "location": _label,
            "description": _body,
            "source": _label,
            "requisition": _identity,
            "posted_at": _date,
            "salary_min": _integer,
            "salary_max": _integer,
        },
    ),
    "applications": (
        {
            "job_id": _identity,
            "status": _one_of(HISTORICAL_STATUSES),
            "submission_state": _one_of(SUBMISSION_STATES),
        },
        {"applied_at": _timestamp, "updated_at": _timestamp, "document_id": _identity},
    ),
    "evidence": (
        {"job_id": _identity, "kind": _one_of({"submitted", "email_receipt", "reconciled"})},
        {"text": _body, "url": _web_url, "message_id": _identity, "created_at": _timestamp},
    ),
    "interviews": (
        {"job_id": _identity, "kind": _one_of({"interview", "assessment", "interview_stage"})},
        {
            "stage": _one_of(INTERVIEW_STAGES),
            "message_id": _identity,
            "created_at": _timestamp,
            "received_at": _timestamp,
            "updated_at": _timestamp,
        },
    ),
    "answers": (
        {"prompt": _body, "answer": _body, "scope": lambda value: value == {}, "approved": _boolean},
        {"source": _label, "updated_at": _timestamp},
    ),
    "knowledge": (
        {"category": _label, "text": _body, "source": _label},
        {"updated_at": _timestamp},
    ),
    "documents": (
        {
            "name": _filename,
            "kind": _one_of({"pdf", "docx"}),
            "approved": lambda value: value is True,
            "purpose": _one_of({"resume"}),
        },
        {
            "sha256": _digest,
            "created_at": _timestamp,
            "parent_id": _identity,
            "slot": _one_of({"ai", "general"}),
            "text": _body,
            "content_base64": _text(MAX_BASE64),
        },
    ),
    "preferences": ({"key": _one_of(PREFERENCE_TYPES), "value": lambda _: True}, {}),
    "sources": (
        {"kind": _one_of(SOURCE_KINDS), "name": _label, "locator": _label, "enabled": _boolean},
        {"last_checked": _timestamp},
    ),
    "contacts": (
        {"name": _label, "url": _web_url, "job_ids": _identity_list},
        {
            "role": _label,
            "company": _label,
            "status": _label,
            "email": _label,
            "created_at": _timestamp,
            "updated_at": _timestamp,
        },
    ),
    "correspondence": (
        {"category": _one_of(MAIL_CATEGORIES | {"networking"})},
        {
            "thread_id": _identity,
            "message_id": _identity,
            "job_id": _identity,
            "contact_id": _identity,
            "channel": _label,
            "status": _label,
            "received_at": _timestamp,
            "created_at": _timestamp,
        },
    ),
    "employers": (
        {"company": _label, "url": _web_url},
        {"created_at": _timestamp, "last_checked": _timestamp},
    ),
}


def _preference(record: dict) -> bool:
    key, value = record["key"], record["value"]
    kind = PREFERENCE_TYPES[key]
    if record["id"] != key or type(value) is not kind:
        return False
    if kind is str:
        return _text(65_536, empty=True)(value)
    if kind is list:
        return len(value) <= 1000 and all(map(_label, value))
    if kind is int:
        return -(2**53) <= value <= 2**53
    return True


def _attachment(record: dict) -> bool:
    if record["kind"] != "pdf" or "sha256" not in record:
        return False
    try:
        content = base64.b64decode(record["content_base64"], validate=True)
    except ValueError:
        return False
    return (
        len(content) <= PDF_LIMIT
        and content.startswith(b"%PDF-")
        and hashlib.sha256(content).hexdigest() == record["sha256"]
    )


def _semantics(category: str, record: dict) -> bool:
    if category == "applications":
        return record["id"] == record["job_id"]
    if category == "interviews" and record["kind"] == "interview_stage":
        return "stage" in record and "message_id" not in record
    if category == "answers":
        return not record["approved"] or record.get("source") == "user"
    if category == "documents" and "content_base64" in record:
        return _attachment(record)
    if category == "preferences":
        return _preference(record)
    if category == "sources":
        locator = record["locator"]
        if record["kind"] in {"rss", "careers"}:
            return _web_url(locator)
        return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", locator) is not None
    if category == "correspondence":
        if record["category"] == "networking":
            return "contact_id" in record
        return "message_id" in record
    return True


def _records(category: str, rows: list) -> set[str]:
    required, optional = SCHEMAS[category]
    fields = {"id": _identity, **required, **optional}
    known = {}
    for record in rows:
        if (
            not isinstance(record, dict)
            or "id" not in record
            or not required.keys() <= record.keys() <= fields.keys()
            or not all(fields[field](value) for field, value in record.items())
            or not _semantics(category, record)
        ):
            raise ValueError(f"Invalid {category} record in the Career Desk export.")
        previous = known.setdefault(record["id"], record)
        if previous != record:
            raise ValueError(f"Conflicting {category} record IDs in the Career Desk export.")
    return set(known)


def _links(records: dict, ids: dict[str, set[str]]) -> None:
    references = {
        "job_id": "jobs",
        "document_id": "documents",
        "parent_id": "documents",
        "contact_id": "contacts",
    }
    for category, rows in records.items():
        for record in rows:
            if any(
                field in record and record[field] not in ids[dest] for field, dest in references.items()
            ):
                raise ValueError(f"Missing referenced record for {category} in the Career Desk export.")
            if any(job_id not in ids["jobs"] for job_id in record.get("job_ids", ())):
                raise ValueError("Missing referenced job for contacts in the Career Desk export.")
    mail = {row["message_id"] for row in records["correspondence"] if row["category"] != "networking"}
    if any("message_id" in row and row["message_id"] not in mail for row in records["interviews"]):
        raise ValueError("Missing referenced message for interviews in the Career Desk export.")


def _unique_keys(pairs: list[tuple]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("The Career Desk export contains duplicate JSON keys.")
    return data


def _invalid_constant(_: str):
    raise ValueError("The Career Desk export contains an invalid JSON number.")


def load_export(path: Path) -> dict:
    """Read, validate, and return the exact version 1 export records."""
    try:
        source = private_path(path)
        if not source.is_file():
            raise ValueError("Choose an existing private Career Desk JSON export.")
        if source.stat().st_size > MAX_EXPORT_BYTES:
            raise ValueError("The Career Desk export exceeds the size limit.")
        with source.open("rb") as stream:
            raw = stream.read(MAX_EXPORT_BYTES + 1)
    except OSError:
        raise ValueError("Unable to read the private Career Desk export.") from None
    if len(raw) > MAX_EXPORT_BYTES:
        raise ValueError("The Career Desk export exceeds the size limit.")
    try:
        snapshot = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_keys, parse_constant=_invalid_constant
        )
    except (ValueError, RecursionError):
        raise ValueError("The Career Desk export contains invalid JSON or duplicate keys.") from None
    if (
        not isinstance(snapshot, dict)
        or snapshot.keys() != {"format", "version", "warnings", "records"}
        or snapshot["format"] != FORMAT
        or type(snapshot["version"]) is not int
        or snapshot["version"] != VERSION
    ):
        raise ValueError("Unsupported Career Desk export format or version.")
    warnings, records = snapshot["warnings"], snapshot["records"]
    if not isinstance(warnings, list) or len(warnings) > 1000 or not all(map(_label, warnings)):
        raise ValueError("Invalid warnings in the Career Desk export.")
    if not isinstance(records, dict) or records.keys() != set(CATEGORIES):
        raise ValueError("Invalid record categories in the Career Desk export.")
    if not all(isinstance(rows, list) for rows in records.values()):
        raise ValueError("Invalid record lists in the Career Desk export.")
    if sum(map(len, records.values())) > MAX_RECORDS:
        raise ValueError("The Career Desk export exceeds the record limit.")
    ids = {category: _records(category, rows) for category, rows in records.items()}
    _links(records, ids)
    return snapshot
