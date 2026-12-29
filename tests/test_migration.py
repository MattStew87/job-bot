import hashlib
import json
import subprocess
import sys

import pytest
from factory import pdf, posting
from test_legacy import snapshot as snapshot

from jobbot import (
    applications,
    config,
    dashboard,
    graph,
    jobs,
    knowledge,
    legacy,
    migration,
    sources,
    system,
)
from jobbot.commands import dispatch
from jobbot.db import Problem, Store, dump, one, save_setting, setting


def write_export(path, **kinds):
    records = {kind: kinds.get(kind, []) for kind in legacy.CATEGORIES}
    path.write_text(
        dump({"format": legacy.FORMAT, "version": 1, "records": records, "warnings": []}),
        encoding="utf-8",
    )
    return path


def historical(job="old", status="applied", state="confirmed", **changes):
    return {
        "id": job,
        "job_id": job,
        "status": status,
        "submission_state": state,
        "applied_at": 1500000000,
        "updated_at": 1500000001,
        **changes,
    }


def old_posting(identifier="old", **changes):
    return {"id": identifier, "closed": False, **posting(**changes)}


@pytest.fixture
def exported(snapshot, tmp_path):
    source, documents = snapshot
    path = tmp_path / "export.json"
    legacy.export_snapshot(source, path, documents)
    return path


def counts(store):
    with store.tx(write=False) as db:
        return {
            table: one(db, "SELECT count(*) FROM " + table)[0]
            for table in (
                "events",
                "jobs",
                "applications",
                "proofs",
                "attempts",
                "legacy_records",
                "legacy_imports",
                "documents",
                "knowledge",
                "sources",
                "networking_contacts",
                "networking_conversations",
                "outreach_drafts",
                "mail_messages",
                "runs",
            )
        }


def test_dry_run_and_reimport_preserve_history_and_suppress_duplicate_actions(store, exported, tmp_path):
    before = counts(store)
    dry = migration.migrate(store, exported)
    assert dry["mode"] == "dry_run" and dry["counts"]["jobs"]["new"] == 2
    assert not dry["backup"] and counts(store) == before
    assert "Example Employer" not in dump(dry) and "secret-value" not in dump(dry)
    assert not (store.root / "backups").exists()
    result = migration.migrate(store, exported, apply=True)
    assert result["mode"] == "imported" and result["counts"] == dry["counts"]
    assert all(item["new"] for item in result["counts"].values())
    assert result["counts"]["documents"]["review"] == 1
    restored = Store.restore(store.root / "backups" / result["backup"], tmp_path / "restored")
    assert counts(restored)["jobs"] == 0 and system.system_status(restored)["paused"]
    assert not graph.get_work(store)
    assert all(
        not system.system_status(store)["permissions"][k] for k in ("applications", "models", "outreach")
    )
    assert not knowledge.saved_answers(store)
    assert not config.candidate_settings(store)["resume"]
    assert not config.candidate_settings(store)["preferences"]["min_salary"]
    assert not any(s["enabled"] for s in sources.list_sources(store) if s["locator"] == "fixture")
    after = counts(store)
    assert (
        after["jobs"] == 2
        and after["networking_contacts"] == 1
        and after["runs"] == after["outreach_drafts"] == 0
    )
    assert dashboard.get_daily_summary(store)["today"]["confirmed"] == 0
    job_id = dashboard.list_applications(store, view="interview")["items"][0]["job_id"]
    detail = dashboard.application_detail(store, job_id)
    assert detail["application"]["interview_stage"] == "scheduled"
    assert detail["application"]["applied_at"] == 200
    assert detail["proofs"][0]["kind"] == "career_desk"
    assert "Received" in dump(detail["proofs"]) and "secret-value" not in dump(detail)
    assert detail["message_count"] == 1
    pending = dashboard.list_applications(store, view="awaiting_confirmation")["items"][0]
    assert pending["job_id"] != job_id
    assert applications.inspect_application(store, pending["job_id"])["attempt"] == "uncertain"
    again = migration.migrate(Store(store.root), exported, apply=True)
    assert again["mode"] == "unchanged" and not again["backup"]
    assert again["counts"]["jobs"]["duplicates"] == 2
    assert counts(store) == after
    with store.tx(write=False) as db:
        assert not setting(db, "mailbox") and not setting(db, "schedules")
        assert not db.execute("SELECT * FROM mail_messages WHERE verified OR body<>''").fetchall()
        assert one(db, "SELECT count(*) FROM networking_conversations")[0] == 1
        assert not one(db, "SELECT * FROM logins")
    with pytest.raises(Problem), store.tx() as db:
        jobs.queue_application(db, pending["job_id"])
    assert not any(store.root.glob("*.dpapi"))


def test_repeated_legacy_ids_and_rejection_keep_only_proven_history(store, tmp_path):
    reject = old_posting()
    data = write_export(
        tmp_path / "source.json",
        jobs=[reject, reject],
        applications=[historical(status="rejected")],
        evidence=[
            {
                "id": "receipt",
                "kind": "email_receipt",
                "job_id": "old",
                "message_id": "proof",
                "created_at": 1500000000,
            }
        ],
    )
    result = migration.migrate(store, data, apply=True)
    assert result["counts"]["jobs"]["duplicates"] == 1
    assert dashboard.list_applications(store, view="rejected")["total"] == 1
    assert counts(store)["proofs"] == 1
    with store.tx() as db:
        job_id, created = jobs.record_job(db, posting(), trusted=True)
        assert not created and jobs.application(db, job_id)["stage"] == "rejected"


def test_first_sync_preserves_imported_receipt_and_reads_new_mail_in_same_thread(store, tmp_path):
    from test_inbox import Mailbox, letter

    from jobbot import inbox

    path = write_export(
        tmp_path / "mail.json",
        jobs=[old_posting()],
        correspondence=[
            {
                "id": "mail:m1",
                "message_id": "m1",
                "thread_id": "t1",
                "job_id": "old",
                "category": "receipt",
            }
        ],
    )
    migration.migrate(store, path, apply=True)
    result = inbox.sync_once(store, client=Mailbox([([letter(1), letter(2)], "42")]))
    assert result["state"] == "ok"
    assert result["received"] == 1
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM mail_messages")[0] == 2
        assert one(db, "SELECT linked_by FROM mail_messages WHERE linked_by='career_desk'")
        assert one(db, "SELECT id FROM mail_messages WHERE id='m2'")


def test_pipeline_keeps_outcomes_and_leaves_skipped_jobs_out_of_work(store, tmp_path):
    data = write_export(
        tmp_path / "history.json",
        jobs=[old_posting(), old_posting("skip", closed=True, **posting(348))],
        applications=[historical(status="rejected")],
    )
    migration.migrate(store, data, apply=True)
    assert dashboard.list_applications(store)["total"] == 2
    assert dashboard.list_applications(store, view="closed")["total"] == 1
    assert dashboard.list_applications(store, view="archive")["total"] == 1
    assert dashboard.list_applications(store, view="attention")["total"] == 0
    (item,) = dashboard.list_applications(store, view="pipeline")["items"]
    assert item["stage"] == "rejected" and item["imported"] and item["career_desk_score"] is None
    with store.tx() as db:
        db.execute(
            "UPDATE jobs SET grade=json_set(grade,'$.career_desk_score',92) WHERE id=?",
            (item["job_id"],),
        )
        skipped, created = jobs.record_job(db, posting(348), trusted=True)
        assert not created and jobs.application(db, skipped)["stopped"]
    (scored,) = dashboard.list_applications(store, view="pipeline")["items"]
    assert scored["career_desk_score"] == 92 and scored["score"] == 0
    grade = dashboard.application_detail(store, item["job_id"])["grade"]
    assert grade["imported"] and grade["career_desk_score"] == 92
    assert grade["decision"] == "insufficient"


def test_application_list_preserves_source_status_without_inventing_confirmation(store, tmp_path):
    data = write_export(
        tmp_path / "history.json",
        jobs=[
            old_posting(),
            old_posting("pending", **posting(348, company="Pending Company")),
            old_posting("other", **posting(349, company="Other Company")),
        ],
        applications=[historical(state="manual"), historical("pending", "uncertain", "pending")],
    )
    migration.migrate(store, data, apply=True)
    result = dashboard.list_applications(store, view="pipeline")
    assert result["total"] == 1
    assert len(result["employers"]) == 1
    (item,) = result["items"]
    assert item["stage"] == "awaiting_confirmation" and item["display_stage"] == "applied"
    assert item["applied_at"] is None and item["legacy_applied_at"] == 1500000000
    assert dashboard.list_applications(store, view="applied")["items"] == [item]
    detail = dashboard.application_detail(store, item["job_id"])
    assert detail["application"]["legacy_applied_at"] == 1500000000
    assert detail["attempts"][0]["state"] == "uncertain" and not detail["proofs"]
    assert dashboard.get_daily_summary(store)["waiting"]["uncertain"] == 0
    assert dashboard.list_applications(store, view="awaiting_confirmation")["total"] == 2
    with pytest.raises(Problem), store.tx() as db:
        jobs.queue_application(db, item["job_id"])


def test_no_receipt_or_inconsistent_markers_never_create_new_confirmation(store, tmp_path):
    jobs_list = [
        old_posting(str(i), url=f"https://boards.example/jobs/{i}", requisition=str(i)) for i in range(4)
    ]
    apps = [
        historical(str(i), state=state)
        for i, state in enumerate(["confirmed", "pending", "none", "manual"])
    ]
    path = write_export(tmp_path / "source.json", jobs=jobs_list, applications=apps)
    migration.migrate(store, path, apply=True)
    assert counts(store)["proofs"] == 0
    assert dashboard.list_applications(store, view="awaiting_confirmation")["total"] == 4
    assert not graph.get_work(store)


def test_rollback_on_error_and_no_live_store_import(store, exported, monkeypatch):
    before = counts(store)
    with store.tx() as db:
        save_setting(db, "permissions", {"outreach": True})
    with pytest.raises(Problem, match="permissions"):
        migration.migrate(store, exported, apply=True)
    with store.tx() as db:
        save_setting(db, "permissions", {})

    def fail(db):
        raise Problem("Bad import")

    monkeypatch.setattr(migration, "verify", fail)
    with pytest.raises(Problem, match="Bad import"):
        migration.migrate(store, exported, apply=True)
    assert counts(store) == before
    assert len(list((store.root / "backups").glob("*.sqlite3"))) == 1


def test_changed_export_does_not_overwrite_previous_records(store, exported):
    migration.migrate(store, exported, apply=True)
    before = counts(store)
    data = json.loads(exported.read_text(encoding="utf-8"))
    data["records"]["jobs"][0]["title"] = "A different role"
    exported.write_text(dump(data), encoding="utf-8")
    with pytest.raises(Problem, match="conflict"):
        migration.migrate(store, exported, apply=True)
    assert counts(store) == before


def test_owner_can_review_dormant_facts_and_preferences(store, exported):
    migration.migrate(store, exported, apply=True)
    with pytest.raises(Problem):
        dispatch(store, "imported_records", {"category": "answers"})
    answers = dispatch(store, "imported_records", {"category": "answers"}, owner=True)
    first = next(x for x in answers["items"] if x["legacy_id"] == "a1")
    assert first["state"] == "review" and first["action"] == "save_answer"
    second = next(x for x in answers["items"] if x["legacy_id"] == "a2")
    assert not second["action"]
    with pytest.raises(Problem):
        migration.accept_record(store, "answers", second["legacy_id"], second["digest"])
    with pytest.raises(Problem):
        migration.accept_record(store, "answers", first["legacy_id"], "stale")
    migration.accept_record(store, "answers", first["legacy_id"], first["digest"])
    assert knowledge.saved_answers(store)[0]["answer"] == "Python"
    entry = next(
        x
        for x in migration.imported_records(store, "preferences")["items"]
        if x["legacy_id"] == "salary_min"
    )
    migration.accept_record(store, "preferences", entry["legacy_id"], entry["digest"])
    assert config.candidate_settings(store)["preferences"]["min_salary"] == 110000
    assert not config.candidate_settings(store)["preferences"]["arrangements"]
    assert not system.system_status(store)["permissions"]["applications"]
    assert not graph.get_work(store)


def test_existing_facts_and_application_work_are_preserved(store, exported):
    knowledge.add_fact(store, "Which tools?", "Other confirmed skill")
    migration.migrate(store, exported, apply=True)
    first = next(
        x for x in migration.imported_records(store, "answers")["items"] if x["legacy_id"] == "a1"
    )
    with pytest.raises(Problem, match="existing"):
        migration.accept_record(store, "answers", "a1", first["digest"])
    assert knowledge.saved_answers(store)[0]["answer"] == "Other confirmed skill"
    assert not counts(store)["runs"]


def test_pdf_is_pending_and_deduped_by_content(store, tmp_path):
    import base64

    raw = pdf()
    digest = hashlib.sha256(base64.b64decode(raw)).hexdigest()
    document = {
        "id": "resume",
        "kind": "pdf",
        "name": "Example.pdf",
        "purpose": "resume",
        "approved": True,
        "content_base64": raw,
        "sha256": digest,
    }
    path = write_export(tmp_path / "source.json", documents=[document, {**document, "id": "resume2"}])
    migration.migrate(store, path, apply=True)
    candidate = config.candidate_settings(store)
    assert (
        not candidate["resume"]
        and len(candidate["documents"]) == 1
        and not candidate["documents"][0]["approved"]
    )
    assert config.get_document(store, candidate["documents"][0]["id"])["content"] == raw
    assert "content_base64" not in dump(migration.imported_records(store, "documents"))


def test_cli_defaults_to_dry_run_and_only_writes_report_metadata(store, exported):
    cmd = [sys.executable, "-m", "jobbot", "--home", str(store.root), "migrate", str(exported)]
    dry = subprocess.run(cmd, capture_output=True, check=True)
    assert json.loads(dry.stdout)["mode"] == "dry_run"
    assert counts(store)["jobs"] == 0
    live = subprocess.run([*cmd, "--apply"], capture_output=True, check=True)
    assert json.loads(live.stdout)["mode"] == "imported"
    assert counts(store)["jobs"] == 2
    assert b"Example Employer" not in dry.stdout + live.stdout


def test_live_duplicate_with_a_different_identity_never_replaces_approved_history(store, tmp_path):
    from factory import configured, queued

    configured(store, active=False)
    job = queued(store)
    path = write_export(tmp_path / "source.json", jobs=[old_posting()], applications=[historical()])
    with pytest.raises(Problem, match="existing"):
        migration.migrate(store, path, apply=True)
    assert applications.inspect_application(store, job)["stage"] == "ready"
    assert not counts(store)["legacy_records"]


def test_new_install_preview_writes_no_database_or_service_files(exported, tmp_path):
    root = tmp_path / "new-install"
    assert migration.run_import(root, exported)["mode"] == "dry_run"
    assert not root.exists()


def test_catalog_does_not_reenable_an_imported_registration(store, tmp_path):
    from jobbot import readers

    source = next(s for s in readers.load_catalog() if s["enabled"])
    path = write_export(tmp_path / "export.json", sources=[{**source, "id": "historic"}])
    migration.migrate(store, path, apply=True)
    record = next(
        s
        for s in sources.list_sources(store)
        if s["locator"] == source["locator"] and s["kind"] == source["kind"]
    )
    assert record["origin"] == "career_desk" and not record["enabled"] and not record["trusted"]


def test_evidence_requires_review_before_appearing_in_suggestions(store, exported):
    from jobbot import advice

    migration.migrate(store, exported, apply=True)
    job = dashboard.list_applications(store)["items"][0]["job_id"]

    def excerpts():
        with store.tx(write=False) as db:
            return [item["text"] for item in advice.excerpts(db, job, "Describe a data tool")]

    assert "Built a data tool" not in excerpts()
    item = migration.imported_records(store, "knowledge")["items"][0]
    migration.accept_record(store, "knowledge", item["legacy_id"], item["digest"])
    assert "Built a data tool" in excerpts()
    assert not knowledge.saved_answers(store)


@pytest.mark.parametrize(
    "key,value",
    [
        ("worker", {"at": 4102444799}),
        ("schedules", {"inbox": True}),
        ("permissions", {"applications": True}),
    ],
)
def test_import_requires_a_stopped_store_without_live_effects(store, exported, key, value):
    with store.tx() as db:
        save_setting(db, key, value)
    with pytest.raises(Problem):
        migration.migrate(store, exported, apply=True)
    assert counts(store)["jobs"] == 0
    assert not (store.root / "backups").exists()


@pytest.mark.parametrize(
    "text",
    [
        "Click Submit",
        "Waiting for a confirmation email",
        "Application hasn't been received",
        "Your application may be submitted after signing in",
        "Once submitted, your application will be reviewed",
        "Your receipt will be sent shortly",
    ],
)
def test_unknown_or_negative_receipt_stays_in_review(store, tmp_path, text):
    path = write_export(
        tmp_path / "source.json",
        jobs=[old_posting()],
        applications=[historical()],
        evidence=[{"id": "proof", "job_id": "old", "kind": "submitted", "text": text}],
    )
    result = migration.migrate(store, path, apply=True)
    assert result["notices"].get("verify_submission") == 1
    assert counts(store)["proofs"] == 0


def test_invalid_epoch_is_rejected(store, tmp_path):
    path = write_export(
        tmp_path / "source.json", jobs=[old_posting()], applications=[historical(updated_at=2**53)]
    )
    with pytest.raises(Problem, match="applications"):
        migration.migrate(store, path, apply=True)
    assert counts(store)["jobs"] == 0


def test_preference_changed_during_import_review_is_preserved(store, exported):
    migration.migrate(store, exported, apply=True)
    entry = next(
        i
        for i in migration.imported_records(store, "preferences")["items"]
        if i["legacy_id"] == "salary_min"
    )
    config.save_preferences(store, config.Preferences(min_salary=130000))
    with pytest.raises(Problem, match="Refresh"):
        migration.accept_record(store, "preferences", "salary_min", entry["digest"])
    assert config.candidate_settings(store)["preferences"]["min_salary"] == 130000


def test_conflicting_mail_history_is_not_sufficient_for_confirmation(store, tmp_path):
    path = write_export(
        tmp_path / "source.json",
        jobs=[
            old_posting(),
            old_posting("other", url="https://jobs.example/other", requisition="other"),
        ],
        applications=[historical()],
        correspondence=[{"id": "mail", "message_id": "same", "job_id": "other", "category": "receipt"}],
        evidence=[{"id": "proof", "job_id": "old", "kind": "email_receipt", "message_id": "same"}],
    )
    migration.migrate(store, path, apply=True)
    assert counts(store)["proofs"] == 0
