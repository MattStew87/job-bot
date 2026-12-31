import pytest
from factory import configured, posting
from test_inbox import ACCOUNT, letter

from jobbot import dashboard, inbox, jobs, mail_rules
from jobbot.db import one, save_setting


def historical(store, category="receipt", *, verified=True, missing=False):
    configured(store)
    with store.tx() as db:
        save_setting(db, "mailbox", ACCOUNT)
        job, _ = jobs.record_job(db, posting(), trusted=False)
        db.execute("UPDATE applications SET stage='applied',applied_at=10,stopped=1")
        message = letter(1, id="abcde12345678901", thread_id="abcde12345678900", received_at=20)
        mid, thread = (mail_rules.legacy_mail_id(message[k]) for k in ("id", "thread_id"))
        db.execute("INSERT INTO mail_threads VALUES(?,20,20)", (thread,))
        db.execute(
            """INSERT INTO mail_messages(id,thread_id,sender,verified,received_at,subject,body,links,
               category,job_id,review,linked_by) VALUES(?,?,?,?,20,?,?,'[]',?,?,0,'career_desk')""",
            (
                mid,
                thread,
                "" if missing else message["sender"],
                verified and not missing,
                "" if missing else message["subject"],
                "" if missing else message["body"],
                category,
                job,
            ),
        )
    return job, message


def test_original_message_is_not_replayed_as_an_outcome_or_proof(store):
    job, message = historical(store)
    (stored,) = inbox.list_mail(store, job_id=job)
    assert stored["verified"] and stored["subject"] == message["subject"]
    assert stored["body"] == message["body"] and stored["sender"] == message["sender"]
    with store.tx() as db:
        assert not inbox.ingest(db, message)
        assert not one(db, "SELECT 1 FROM pending_labels")
    detail = dashboard.application_detail(store, job)
    assert detail["message_count"] == 1 and not detail["proofs"] and not detail["outcomes"]
    assert detail["application"]["stage"] == "applied"


def test_missing_message_does_not_invent_a_sender_or_receipt(store):
    job, _ = historical(store, "interview", missing=True)
    (stored,) = inbox.list_mail(store, job_id=job)
    assert stored["subject"] == "Interview correspondence"
    assert not stored["sender"] and not stored["verified"] and not stored["matched_job_id"]


@pytest.mark.parametrize(
    "verified,sender,linked",
    [
        (True, "jobs@example.test", True),
        (False, "jobs@example.test", False),
        (True, "other@example.test", False),
    ],
)
def test_old_verified_threads_retain_their_followups(store, monkeypatch, verified, sender, linked):
    job, msg = historical(store, verified=verified)
    monkeypatch.setattr("jobbot.mail_rules._ATS_DOMAINS", ("example.test",))
    with store.tx() as db:
        inbox.ingest(
            db,
            letter(
                2,
                "Re: Engineering interview",
                "Thanks for checking in.",
                thread_id=msg["thread_id"],
                sender=sender,
            ),
        )
        inbox.ingest(
            db,
            letter(
                3,
                "Application received",
                "Thank you for applying.",
                thread_id=msg["thread_id"],
                sender=sender,
            ),
        )
        assert not one(db, "SELECT 1 FROM proofs")
    messages = {m["id"]: m for m in inbox.list_mail(store)}
    assert messages["m2"]["job_id"] == (job if linked else None)
    assert messages["m3"]["receipt_job_id"] is None
