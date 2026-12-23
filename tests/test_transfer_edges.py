import sqlite3
from contextlib import closing

import pytest
from test_legacy import snapshot as snapshot
from test_migration import historical, old_posting, write_export

from jobbot import activation, jobs, legacy, migration, postings
from jobbot.db import Problem, Store, one, save_setting, setting


def test_failed_restore_never_exposes_a_runnable_copy(store, tmp_path, monkeypatch):
    with store.tx() as db:
        save_setting(db, "permissions", {"outreach": True, "channels": ["linkedin"]})
        save_setting(db, "schedules", {"daily": True})
        db.execute("INSERT INTO logins VALUES('synthetic','session',123)")
    snapshot = store.backup()
    destination = tmp_path / "recovery"

    def interrupted(db):
        raise OSError("interrupted restore")

    monkeypatch.setattr(activation, "quarantine", interrupted)
    with pytest.raises(OSError, match="interrupted restore"):
        Store.restore(snapshot, destination)
    if (destination / "jobbot.sqlite3").exists():
        with Store(destination).tx(write=False) as db:
            assert setting(db, "paused") and setting(db, "restored")
            assert not setting(db, "permissions") and not setting(db, "schedules")
            assert not one(db, "SELECT 1 FROM logins")


@pytest.mark.parametrize("query", ["req_id=R-123", "posting_id=123", "jk=abcf123456789abc"])
def test_rediscovery_matches_imported_submission_by_query_identity(snapshot, store, tmp_path, query):
    source, _ = snapshot
    url = "https://jobs.example.com/viewjob?" + query
    with closing(sqlite3.connect(source)) as db, db:
        db.execute(
            """UPDATE job SET url=?, apply_url='', requirements='{}' WHERE id='job1'""",
            (url,),
        )
    path = tmp_path / "source.json"
    legacy.export_snapshot(source, path)
    migration.migrate(store, path, apply=True)
    with store.tx() as db:
        job_id, created = jobs.record_job(
            db, {"company": "Example Employer", "title": "Data Engineer", "url": url}, trusted=True
        )
        assert not created
        assert jobs.application(db, job_id)["applied_at"] == 200


def test_only_a_public_board_embedding_can_keep_a_numeric_token(snapshot, store, tmp_path, monkeypatch):
    monkeypatch.setattr(postings, "GREENHOUSE", {"boards.example"})
    source, _ = snapshot
    embed = "https://boards.example/embed/job_app?for=example&token=123"
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE job SET url=? WHERE id='job1'", (embed + "&session=private",))
        db.execute("UPDATE job SET url=? WHERE id='job2'", (embed.replace("boards.", "other."),))
    path = tmp_path / "source.json"
    records = legacy.export_snapshot(source, path)["records"]
    assert [job["url"] for job in records["jobs"]] == [embed, "https://other.example/embed/job_app"]
    migration.migrate(store, path, apply=True)
    with store.tx(write=False) as db:
        assert one(db, "SELECT 1 FROM identities WHERE alias='greenhouse:example:123'")


def test_manual_session_receipt_survives_export(snapshot, store, tmp_path):
    source, _ = snapshot
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE job SET submission_state='confirmed_manual' WHERE id='job1'")
        db.execute(
            """UPDATE event SET kind='reconciled',text='Manual application confirmed',
               details='{"manual":true,"receipt":"Your application has been received."}' WHERE id='e1'"""
        )
    path = tmp_path / "source.json"
    legacy.export_snapshot(source, path)
    migration.migrate(store, path, apply=True)
    with store.tx(write=False) as db:
        assert one(db, "SELECT applied_at FROM applications WHERE stage='interview'")[0] == 200


@pytest.mark.parametrize(
    "status,state,received_at,category,confirmed",
    [
        ("applied", "confirmed", 1400000000, "receipt", False),
        ("applied", "confirmed", 1500000000, "question", False),
        ("uncertain", "confirmed", 1500000000, "receipt", False),
        ("interview", "pending", 1500000000, "receipt", False),
        ("rejected", "confirmed", 1500000000, "receipt", True),
    ],
)
def test_mail_proof_requires_consistent_history(
    store, tmp_path, status, state, received_at, category, confirmed
):
    path = write_export(
        tmp_path / "source.json",
        jobs=[old_posting()],
        applications=[historical(status=status, state=state)],
        evidence=[
            {
                "id": "proof",
                "job_id": "old",
                "kind": "email_receipt",
                "message_id": "m",
                "created_at": 1500000001,
            }
        ],
        correspondence=[
            {
                "id": "mail:m",
                "message_id": "m",
                "job_id": "old",
                "received_at": received_at,
                "category": category,
            }
        ],
    )
    migration.migrate(store, path, apply=True)
    with store.tx(write=False) as db:
        assert bool(one(db, "SELECT 1 FROM proofs")) is confirmed
        app = one(db, "SELECT * FROM applications")
        assert app["stopped"] and bool(app["applied_at"]) is confirmed
        if status in {"interview", "rejected"}:
            assert app["stage"] == status


def test_new_mapping_cannot_reassign_an_imported_receipt(store, tmp_path):
    records = {
        "jobs": [old_posting()],
        "applications": [historical()],
        "evidence": [
            {
                "id": "receipt",
                "job_id": "old",
                "kind": "email_receipt",
                "message_id": "m",
                "created_at": 1500000001,
            }
        ],
    }
    migration.migrate(store, write_export(tmp_path / "first.json", **records), apply=True)
    records["jobs"].append(old_posting("other", url="https://jobs.example/other", requisition="other"))
    records["correspondence"] = [
        {
            "id": "mail:m",
            "message_id": "m",
            "job_id": "other",
            "category": "receipt",
            "received_at": 1500000000,
        }
    ]
    path = write_export(tmp_path / "second.json", **records)
    with pytest.raises(Problem, match="receipt"):
        migration.migrate(store, path, apply=True)
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM proofs")[0] == 1
        assert one(db, "SELECT count(*) FROM jobs")[0] == 1


def test_prospect_is_suppressed_only_after_history_arrives(store, tmp_path):
    prospect = {
        "id": "prospect",
        "name": "Taylor Example",
        "url": "https://people.example.com/taylor",
        "status": "to_contact",
        "job_ids": ["old"],
    }
    path = write_export(tmp_path / "first.json", jobs=[old_posting()], contacts=[prospect])
    migration.migrate(store, path, apply=True)
    with store.tx(write=False) as db:
        assert one(db, "SELECT 1 FROM networking_contacts")
        assert not one(db, "SELECT 1 FROM networking_conversations")
    path = write_export(
        tmp_path / "second.json",
        jobs=[old_posting()],
        contacts=[prospect],
        correspondence=[
            {
                "id": "network:1",
                "category": "networking",
                "contact_id": "prospect",
                "status": "contacted",
            }
        ],
    )
    migration.migrate(store, path, apply=True)
    with store.tx(write=False) as db:
        assert one(db, "SELECT 1 FROM networking_conversations n JOIN jobs j ON n.job_id=j.id")


@pytest.mark.parametrize("timing", ["before_review", "during_review", "after_review"])
def test_older_address_cannot_override_current_profile(store, tmp_path, timing):
    from jobbot import config, knowledge
    from jobbot.db import Problem

    path = write_export(
        tmp_path / "source.json",
        answers=[
            {
                "id": "a",
                "prompt": "Email address",
                "answer": "past@example.test",
                "scope": {},
                "approved": True,
                "source": "user",
            }
        ],
    )
    migration.migrate(store, path, apply=True)
    profile = config.Profile(email="current@example.test")
    if timing == "before_review":
        config.save_profile(store, profile)
    item = migration.imported_records(store)["items"][0]
    if timing == "during_review":
        config.save_profile(store, profile)
    if timing == "after_review":
        migration.accept_record(store, "answers", "a", item["digest"])
        config.save_profile(store, profile)
    else:
        with pytest.raises(Problem):
            migration.accept_record(store, "answers", "a", item["digest"])
        reviewed = migration.imported_records(store)["items"][0]
        assert reviewed["action"] is None
        assert reviewed["details"]["current_profile"] == profile.email
    with store.tx(write=False) as db:
        value, source = knowledge.retrieve(db, knowledge.Field(prompt="Email"), "any", "company")
        assert value == profile.email and source.startswith("profile:")
    assert not knowledge.saved_answers(store)


def test_import_requires_exclusive_access_even_when_heartbeat_is_late(store, tmp_path, monkeypatch):
    import threading

    from jobbot.db import Problem
    from jobbot.worker import Worker

    path = write_export(tmp_path / "source.json", jobs=[old_posting()])
    worker = Worker(store)
    ready = threading.Event()
    resume = threading.Event()

    def processing():
        ready.set()
        resume.wait(15)

    monkeypatch.setattr(worker, "tick", processing)
    worker.start()
    try:
        assert ready.wait(5)
        with store.tx() as db:
            save_setting(db, "worker", {"id": worker.id, "at": 10})
        assert migration.migrate(store, path)["mode"] == "dry_run"
        with pytest.raises(Problem, match="worker"):
            migration.migrate(store, path, apply=True)
    finally:
        resume.set()
        worker.stop()
    assert migration.migrate(store, path, apply=True)["mode"] == "imported"
