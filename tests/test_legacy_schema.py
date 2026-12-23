import base64
import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from jobbot import legacy, legacy_schema

PDF = b"%PDF-1.7\n% Synthetic resume\n%%EOF"


@pytest.fixture
def export():
    snapshot = {
        "format": "jobbot.career-desk",
        "version": 1,
        "warnings": [],
        "records": {name: [] for name in legacy.CATEGORIES},
    }
    snapshot["records"].update(
        {
            "jobs": [
                {
                    "id": "j1",
                    "company": "Example Employer",
                    "title": "Data Engineer",
                    "closed": False,
                    "url": "https://jobs.example.com/apply?gh_jid=17",
                    "posted_at": "2026-02-28",
                }
            ],
            "applications": [
                {
                    "id": "j1",
                    "job_id": "j1",
                    "status": "uncertain",
                    "submission_state": "pending",
                    "document_id": "d1",
                }
            ],
            "evidence": [
                {
                    "id": "event1",
                    "job_id": "j1",
                    "kind": "submitted",
                    "text": "Confirmation received",
                    "message_id": "external-message",
                }
            ],
            "interviews": [
                {"id": "event2", "job_id": "j1", "kind": "interview_stage", "stage": "scheduled"}
            ],
            "answers": [
                {
                    "id": "a1",
                    "prompt": "Which programming language?",
                    "answer": "Python",
                    "scope": {},
                    "approved": True,
                    "source": "user",
                }
            ],
            "knowledge": [
                {"id": "k1", "category": "technical", "text": "Built a data tool", "source": "owner"}
            ],
            "documents": [
                {
                    "id": "d1",
                    "name": "Example Résumé.pdf",
                    "kind": "pdf",
                    "approved": True,
                    "purpose": "resume",
                    "sha256": hashlib.sha256(PDF).hexdigest(),
                    "content_base64": base64.b64encode(PDF).decode("ascii"),
                }
            ],
            "preferences": [
                {"id": "nonremote_locations", "key": "nonremote_locations", "value": ["Example City"]},
                {"id": "employment", "key": "employment", "value": ""},
            ],
            "sources": [
                {
                    "id": "s1",
                    "kind": "greenhouse",
                    "name": "Example Employer",
                    "locator": "example",
                    "enabled": True,
                }
            ],
            "contacts": [
                {
                    "id": "c1",
                    "name": "Taylor Example",
                    "url": "https://people.example.com/taylor",
                    "job_ids": ["j1"],
                }
            ],
            "correspondence": [
                {"id": "network:1", "category": "networking", "contact_id": "c1", "status": "replied"},
                {"id": "mail:m1", "category": "interview", "message_id": "m1", "job_id": "j1"},
            ],
            "employers": [
                {"id": "e1", "company": "Example Employer", "url": "https://jobs.example.com/portal"}
            ],
        }
    )
    return snapshot


def _write(tmp_path, snapshot):
    path = tmp_path / "export.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    return path


def test_validates_export_without_changing_records(tmp_path, export):
    export["records"]["jobs"].append(dict(export["records"]["jobs"][0]))
    export["records"]["interviews"].append(
        {"id": "mail:m1", "kind": "interview", "job_id": "j1", "message_id": "m1"}
    )
    assert legacy_schema.load_export(_write(tmp_path, export)) == export


def test_loads_legacy_exporter_output(tmp_path):
    source = tmp_path / "career.sqlite3"
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript("""
            CREATE TABLE job (id TEXT PRIMARY KEY, company TEXT, title TEXT, url TEXT,
                apply_url TEXT, location TEXT, status TEXT, submission_state TEXT, requirements TEXT);
            INSERT INTO job VALUES ('j1','Example Employer','Data Engineer','https://jobs.example.com/posted',
                'https://jobs.example.com/apply?tracking=removed','Example City','interview','confirmed',
                '{"interview":{"stage":"awaiting_outcome"}}');
            CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO setting VALUES ('profile','{"remote_only":false,"travel":"","salary_min":100000}');
        """)
    destination = tmp_path / "export.json"
    snapshot = legacy.export_snapshot(source, destination)
    assert legacy_schema.load_export(destination) == snapshot


@pytest.mark.parametrize(
    ("category", "field", "value"),
    [
        ("jobs", "token", "synthetic-secret"),
        ("jobs", "closed", 1),
        ("jobs", "posted_at", "2026-02-30"),
        ("jobs", "title", "x" * 4097),
        ("jobs", "url", "https://example.com?token=synthetic-secret"),
        ("jobs", "url", "https://synthetic-secret@example.com/jobs"),
        ("jobs", "url", "file:///example.json"),
        ("jobs", "url", "https://example.com/jobs#fragment"),
        ("preferences", "value", [{"password": "dummy"}]),
        ("preferences", "key", "auto_submit"),
        ("applications", "status", "queued"),
        ("answers", "scope", {"authorize": True}),
        ("answers", "source", "suggestion"),
        ("correspondence", "category", "verification"),
        ("sources", "locator", "https://example.com/invalid-board-locator"),
    ],
)
def test_refuses_unknown_or_invalid_fields(tmp_path, export, category, field, value):
    export["records"][category][0][field] = value
    with pytest.raises(ValueError, match=f"Invalid {category} record") as error:
        legacy_schema.load_export(_write(tmp_path, export))
    assert "synthetic-secret" not in str(error.value)


@pytest.mark.parametrize(
    ("category", "field", "value"),
    [
        ("applications", "document_id", "missing"),
        ("documents", "parent_id", "missing"),
        ("contacts", "job_ids", ["missing"]),
        ("correspondence", "contact_id", "missing"),
        ("interviews", "job_id", "missing"),
    ],
)
def test_refuses_dangling_record_references(tmp_path, export, category, field, value):
    export["records"][category][0][field] = value
    with pytest.raises(ValueError, match="Missing referenced"):
        legacy_schema.load_export(_write(tmp_path, export))


def test_refuses_dangling_interview_message_reference(tmp_path, export):
    export["records"]["interviews"].append(
        {"id": "mail:missing", "kind": "interview", "job_id": "j1", "message_id": "missing"}
    )
    with pytest.raises(ValueError, match="Missing referenced message"):
        legacy_schema.load_export(_write(tmp_path, export))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("content_base64", "not-base64!"),
        ("content_base64", base64.b64encode(b"%PDF-1.7\n% Unrelated synthetic file").decode("ascii")),
        ("sha256", "f" * 64),
        ("kind", "docx"),
        ("name", "../resume.pdf"),
    ],
)
def test_refuses_invalid_attachments(tmp_path, export, field, value):
    export["records"]["documents"][0][field] = value
    with pytest.raises(ValueError, match="Invalid documents record"):
        legacy_schema.load_export(_write(tmp_path, export))


def test_conflicting_duplicate_ids_are_rejected(tmp_path, export):
    row = export["records"]["jobs"][0]
    export["records"]["jobs"].append({**row, "title": "Backend Engineer"})
    with pytest.raises(ValueError, match="Conflicting jobs record IDs"):
        legacy_schema.load_export(_write(tmp_path, export))


@pytest.mark.parametrize(
    "raw",
    [
        b'{"records":{"id":"synthetic-secret","id":"other"}}',
        b'{"warnings": [NaN]}',
        b'{"warnings": ["\xff"]}',
        b"[" * 10000 + b"]" * 10000,
    ],
)
def test_rejects_bad_json_safely(tmp_path, raw):
    path = tmp_path / "export.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="invalid JSON or duplicate keys") as error:
        legacy_schema.load_export(path)
    assert "synthetic-secret" not in str(error.value)


def test_rejects_unexpected_version_and_categories(tmp_path, export):
    with pytest.raises(ValueError, match="format or version"):
        legacy_schema.load_export(_write(tmp_path, {**export, "version": True}))
    export["records"]["sessions"] = []
    with pytest.raises(ValueError, match="record categories"):
        legacy_schema.load_export(_write(tmp_path, export))


def test_file_and_record_limits(tmp_path, export, monkeypatch):
    path = _write(tmp_path, export)
    with monkeypatch.context() as limits:
        limits.setattr(legacy_schema, "MAX_EXPORT_BYTES", 30)
        with pytest.raises(ValueError, match="size limit"):
            legacy_schema.load_export(path)
    monkeypatch.setattr(legacy_schema, "MAX_RECORDS", 1)
    with pytest.raises(ValueError, match="record limit"):
        legacy_schema.load_export(path)


def test_rejects_git_and_link_paths(tmp_path, export):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").touch()
    inside = _write(checkout, export)
    with pytest.raises(ValueError, match="outside Git"):
        legacy_schema.load_export(inside)
    link = tmp_path / "linked.json"
    try:
        link.symlink_to(inside)
    except OSError:
        pytest.skip("Symlink creation requires OS permission")
    with pytest.raises(ValueError, match="links or junctions"):
        legacy_schema.load_export(link)
