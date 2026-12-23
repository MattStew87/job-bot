import base64
import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from jobbot import legacy

PDF = b"%PDF-1.4\n% Synthetic approved resume\n%%EOF\n"
SCHEMA = """
CREATE TABLE job (
    id TEXT PRIMARY KEY, external_key TEXT UNIQUE NOT NULL, company TEXT NOT NULL, title TEXT NOT NULL,
    url TEXT NOT NULL, apply_url TEXT NOT NULL, description TEXT NOT NULL, location TEXT NOT NULL,
    source TEXT NOT NULL, status TEXT NOT NULL, salary_min REAL, salary_max REAL, currency TEXT NOT NULL,
    salary_period TEXT NOT NULL, fit TEXT NOT NULL, requirements TEXT NOT NULL, answers TEXT NOT NULL,
    notes TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL, last_seen REAL NOT NULL,
    applied_at REAL, posted_at TEXT, document_id TEXT, submission_state TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE event (id TEXT PRIMARY KEY, job_id TEXT, kind TEXT, text TEXT, details TEXT, created_at REAL);
CREATE TABLE answer (id TEXT PRIMARY KEY, question TEXT UNIQUE, answer TEXT, source TEXT, updated_at REAL);
CREATE TABLE answer_review (answer_id TEXT PRIMARY KEY, state TEXT, note TEXT, sources TEXT);
CREATE TABLE evidence (id TEXT PRIMARY KEY, category TEXT, text TEXT, source TEXT, state TEXT, updated_at REAL);
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE secret (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE session (hash TEXT PRIMARY KEY, expires REAL NOT NULL);
CREATE TABLE document (id TEXT PRIMARY KEY, name TEXT, kind TEXT, path TEXT, text TEXT, sha256 TEXT,
    created_at REAL, email TEXT, approved INTEGER, parent_id TEXT, purpose TEXT, deleted_at REAL);
CREATE TABLE source (id TEXT PRIMARY KEY, kind TEXT, name TEXT, locator TEXT, enabled INTEGER,
    last_checked REAL, last_error TEXT, count INTEGER);
CREATE TABLE employer_portal (id TEXT PRIMARY KEY, company TEXT, url TEXT UNIQUE, last_checked REAL,
    next_check REAL, created_at REAL);
CREATE TABLE person (id TEXT PRIMARY KEY, name TEXT, role TEXT, company TEXT, url TEXT UNIQUE, reason TEXT,
    angle TEXT, status TEXT, notes TEXT, sources TEXT, draft TEXT, created_at REAL, updated_at REAL);
CREATE TABLE job_person (job_id TEXT, person_id TEXT, reason TEXT, referral TEXT, PRIMARY KEY(job_id, person_id));
CREATE TABLE contact_email (person_id TEXT PRIMARY KEY, state TEXT, address TEXT, source_url TEXT, quote TEXT,
    checked_at REAL, next_check REAL);
CREATE TABLE network_event (id INTEGER PRIMARY KEY, person_id TEXT, channel TEXT, status TEXT, method TEXT,
    message TEXT, subject TEXT, address TEXT, message_id TEXT UNIQUE, created_at REAL);
CREATE TABLE message (id TEXT PRIMARY KEY, thread_id TEXT, sender TEXT, subject TEXT, body TEXT,
    received_at REAL, job_id TEXT, category TEXT, details TEXT, processed INTEGER);
"""


@pytest.fixture
def snapshot(tmp_path):
    source = tmp_path / "career-backup.sqlite3"
    documents = tmp_path / "documents"
    documents.mkdir()
    (documents / "approved.pdf").write_bytes(PDF)
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript(SCHEMA)
        db.execute(
            "INSERT INTO job VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "job1",
                "key1",
                "Example Employer",
                "Data Engineer",
                "https://jobs.example.com/?gh_jid=12&token=secret-value",
                "https://jobs.example.com/apply?job_id=12#secret-value",
                "Build data systems.",
                "Remote",
                "greenhouse:fixture",
                "interview",
                110000.0,
                140000.0,
                "USD",
                "year",
                "{}",
                '{"posting":{"requisition":"R-12","provenance":"secret-value"},"interview":{"stage":"scheduled"}}',
                '{"opaque":"secret-value"}',
                "secret-value",
                100.8,
                600.4,
                450.1,
                200.9,
                "2026-09-03T12:00:00Z",
                "approved",
                "confirmed",
                0,
            ),
        )
        db.execute(
            "INSERT INTO job SELECT 'job2','key2',company,title,'https://jobs.example.com/2',apply_url,description,"
            "location,source,'uncertain',salary_min,salary_max,'EUR','month',fit,'{}',answers,notes,created_at,"
            "updated_at,last_seen,NULL,NULL,'archived','pending',0 FROM job WHERE id='job1'"
        )
        db.executemany(
            "INSERT INTO event VALUES (?,?,?,?,?,?)",
            [
                (
                    "e1",
                    "job1",
                    "submitted",
                    "Application receipt confirmed",
                    '{"receipt":"Received","url":"https://jobs.example.com/confirmation?token=secret-value","page_text":"secret-value"}',
                    201.8,
                ),
                (
                    "e2",
                    "job1",
                    "interview_stage",
                    "Interview stage updated",
                    '{"stage":"scheduled"}',
                    475.3,
                ),
                ("e3", "job2", "submitting", "secret-value", "{}", 220),
            ],
        )
        db.executemany(
            "INSERT INTO answer VALUES (?,?,?,?,?)",
            [
                ("a1", "Which tools?", "Python", "user", 101.9),
                ("a2", "Which stack?", "SQLite", "user", 102.9),
            ],
        )
        db.executemany(
            "INSERT INTO answer_review VALUES (?,?,?,?)",
            [
                ("a1", "ready", "secret-value", "[]"),
                ("a2", "ready", "", '["document:old"]'),
            ],
        )
        db.executescript("""
            INSERT INTO evidence VALUES ('k1','technical','Built a data tool','Owner reviewed','verified',100.1);
            INSERT INTO evidence VALUES ('k2','technical','secret-value','Unknown','draft',100.1);
            INSERT INTO setting VALUES ('profile','{"remote_only":true,"salary_min":110000,"phone":"secret-value","auto_submit":true}');
            INSERT INTO setting VALUES ('preferences','{"min_score":75,"telegram_enabled":true,"model_api":"secret-value"}');
            INSERT INTO setting VALUES ('resume_pair','{"ai":"approved"}');
            INSERT INTO secret VALUES ('gmail_tokens','secret-value');
            INSERT INTO session VALUES ('secret-value',650.0);
            INSERT INTO source VALUES ('s1','greenhouse','Example Employer','fixture',1,350.8,'secret-value',2);
            INSERT INTO employer_portal VALUES ('p1','Example Employer','https://jobs.example.com/candidates',350.1,999,80.4);
            INSERT INTO person VALUES ('c1','Taylor Example','Engineer','Example Employer','https://people.example.com/taylor','',
                '', 'contacted','secret-value','[]','secret-value',100,200);
            INSERT INTO job_person VALUES ('job1','c1','','secret-value');
            INSERT INTO contact_email VALUES ('c1','found','taylor@people.example.com','','secret-value',200,300);
            INSERT INTO network_event VALUES (1,'c1','gmail','replied','email','secret-value','secret-value','', 'm1',403.1);
            INSERT INTO message VALUES ('m1','thread1','recruiter@jobs.example.com','secret-value','secret-value',410.8,'job1','interview','{}',1);
            INSERT INTO message VALUES ('m2','thread1','recruiter@jobs.example.com','secret-value','secret-value',412.8,'job1','verification','{}',1);
        """)
        db.executemany(
            "INSERT INTO document VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    "approved",
                    "Example Resume.pdf",
                    "pdf",
                    "documents/approved.pdf",
                    "Synthetic resume",
                    hashlib.sha256(PDF).hexdigest(),
                    200.2,
                    "secret-value",
                    1,
                    None,
                    "resume",
                    None,
                ),
                (
                    "archived",
                    "Archived.pdf",
                    "pdf",
                    "documents/archived.pdf",
                    "secret-value",
                    "",
                    100,
                    "secret-value",
                    0,
                    None,
                    "resume_archive",
                    None,
                ),
            ],
        )
    return source, documents


def test_export_legacy_snapshot(snapshot, tmp_path):
    source, documents = snapshot
    target = tmp_path / "legacy.json"
    original = source.read_bytes()
    exported = legacy.export_snapshot(source, target, documents)
    assert json.loads(target.read_text(encoding="utf-8")) == exported
    assert source.read_bytes() == original
    assert "secret-value" not in target.read_text(encoding="utf-8")
    assert exported["warnings"] == []
    records = exported["records"]
    assert {name: len(rows) for name, rows in records.items()} == {
        "jobs": 2,
        "applications": 2,
        "evidence": 1,
        "interviews": 3,
        "answers": 2,
        "knowledge": 1,
        "documents": 1,
        "preferences": 3,
        "sources": 1,
        "contacts": 1,
        "correspondence": 2,
        "employers": 1,
    }
    job, uncertain = records["jobs"]
    assert job["url"] == "https://jobs.example.com/?gh_jid=12"
    assert job["apply_url"] == "https://jobs.example.com/apply?job_id=12"
    assert job["requisition"] == "R-12"
    assert job["posted_at"] == "2026-09-03"
    assert job["salary_min"] == 110000
    assert "salary_min" not in uncertain
    assert records["applications"][0]["applied_at"] == 200
    assert records["applications"][1]["submission_state"] == "pending"
    assert "document_id" not in records["applications"][1]
    assert records["evidence"][0]["text"] == "Received"
    assert records["interviews"][0]["stage"] == "scheduled"
    assert records["answers"][0]["approved"] is True
    assert records["answers"][1]["approved"] is False
    resume = records["documents"][0]
    assert resume["slot"] == "ai"
    assert base64.b64decode(resume["content_base64"]) == PDF
    assert records["contacts"][0]["job_ids"] == ["job1"]
    assert records["correspondence"][1]["message_id"] == "m1"
    with pytest.raises(ValueError, match="already exists"):
        legacy.export_snapshot(source, target, documents)
    assert json.loads(target.read_text(encoding="utf-8")) == exported


def test_pdf_opt_in_and_digest_check(snapshot):
    source, documents = snapshot
    assert "content_base64" not in legacy.extract(source)["records"]["documents"][0]
    (documents / "approved.pdf").write_bytes(PDF + b"unrelated contents")
    exported = legacy.extract(source, documents)
    assert "content_base64" not in exported["records"]["documents"][0]
    assert any("PDF files: 1" in warning for warning in exported["warnings"])


def test_refuses_git_journal_and_document_escape(snapshot, tmp_path):
    source, documents = snapshot
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").touch()
    with pytest.raises(ValueError, match="Git"):
        legacy.export_snapshot(source, checkout / "legacy.json")
    wal = source.with_name(source.name + "-wal")
    wal.touch()
    with pytest.raises(ValueError, match="sidecars"):
        legacy.extract(source)
    wal.unlink()
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE document SET path='../approved.pdf' WHERE id='approved'")
    with pytest.raises(ValueError, match="outside the supplied"):
        legacy.extract(source, documents)


def test_refuses_link_traversal(snapshot, tmp_path):
    source, _ = snapshot
    target_folder = tmp_path / "target"
    target_folder.mkdir()
    link = tmp_path / "linked"
    try:
        link.symlink_to(target_folder, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation requires OS permission")
    with pytest.raises(ValueError, match="links or junctions"):
        legacy.export_snapshot(source, link / "legacy.json")
    assert not list(target_folder.iterdir())


def test_partial_and_incompatible_schemas(tmp_path):
    source = tmp_path / "partial.sqlite3"
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript("""
            CREATE TABLE job (id TEXT PRIMARY KEY, company TEXT, title TEXT, url TEXT);
            INSERT INTO job VALUES ('ok','Example Employer','Data Engineer','https://jobs.example.com');
            INSERT INTO job VALUES ('bad','Example Employer','Data Engineer','https://credential@jobs.example.com');
            CREATE TABLE document (id TEXT PRIMARY KEY);
            CREATE VIEW source AS SELECT id, title AS name FROM job;
        """)
    exported = legacy.extract(source)
    assert [job["id"] for job in exported["records"]["jobs"]] == ["ok"]
    assert "jobs: 1 incompatible or unavailable records omitted." in exported["warnings"]
    assert "documents: source schema incompatible." in exported["warnings"]
    assert "sources: source table unavailable." in exported["warnings"]
