import pytest
from factory import configured, posting
from test_inbox import Mailbox, letter

from jobbot import activation, guided, inbox, jobs, mail_rules
from jobbot.__main__ import parser
from jobbot.commands import commands
from jobbot.db import Store, one, save_setting, setting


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


def test_one_time_transfer_is_retired():
    assert not {"imported_records", "accept_record", "link_message"} & commands.keys()
    assert "migrate" not in parser().format_help()


def test_enrollment_keeps_current_preferences(store):
    resume = configured(store, active=False)
    with store.tx() as db:
        save_setting(db, "career_rules", {"review_roles": "Current only"})
    guided.configure_guided(store, resume, resume, [], [], [], [])
    with store.tx(write=False) as db:
        assert setting(db, "career_rules") == {"review_roles": "Current only"}


@pytest.mark.parametrize("query", ["req_id=R-123", "posting_id=123", "jk=abcf123456789abc"])
def test_saved_submission_survives_rediscovery(store, query):
    configured(store)
    data = posting(url="https://jobs.example.com/viewjob?" + query)
    with store.tx() as db:
        job_id, _ = jobs.record_job(db, data, trusted=False)
        db.execute("UPDATE applications SET stopped=1,stage='applied',applied_at=200")
        assert jobs.record_job(db, data, trusted=True) == (job_id, False)
        assert jobs.application(db, job_id)["applied_at"] == 200


def test_sync_keeps_existing_message_and_accepts_new_mail_in_same_thread(store):
    configured(store)
    mid, thread = map(mail_rules.legacy_mail_id, ("m1", "t1"))
    with store.tx() as db:
        db.execute("INSERT INTO mail_threads VALUES(?,10,10)", (thread,))
        db.execute(
            """INSERT INTO mail_messages(id,thread_id,sender,verified,received_at,subject,
                   body,links,category,review,linked_by)
                   VALUES(?,?,'',0,10,'Saved','','[]','receipt',0,'career_desk')""",
            (mid, thread),
        )
    result = inbox.sync_once(store, client=Mailbox([([letter(1), letter(2)], "42")]))
    assert result["state"] == "ok" and result["received"] == 1
    saved = inbox.list_mail(store)
    assert {m["id"] for m in saved} == {mid, "m2"}
    assert next(m for m in saved if m["id"] == mid)["subject"] == "Application confirmation"
