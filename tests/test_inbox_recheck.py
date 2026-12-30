from factory import configured
from test_inbox import ACCOUNT, Mailbox, letter, uncertain

from jobbot import applications, inbox, outcomes
from jobbot.db import one, save_setting, setting


def test_followups_are_visible_without_creating_interviews_or_approval_work(store):
    configured(store)
    job = uncertain(store)
    with store.tx() as db:
        save_setting(db, "mailbox", ACCOUNT)
        save_setting(db, "permissions", {"labels": True})
        inbox.ingest(db, letter(1))
        assert inbox.ingest(db, letter(2, "Re: Engineering interview", "Thanks for checking in."))
        assert inbox.ingest(
            db,
            letter(3, "Re: Interview follow up", "Could you send your availability?", thread_id="new"),
        )
        assert not inbox.ingest(
            db,
            letter(
                4, "Automatic reply: interview confirmation", "I am out of office.", thread_id="away"
            ),
        )
        assert one(db, "SELECT category FROM pending_labels WHERE message_id='m2'")[0] == "followup"
    assert applications.inspect_application(store, job)["stage"] == "applied"
    assert [(m["category"], m["job_id"]) for m in inbox.list_mail(store)] == [
        ("followup", None),
        ("followup", job),
        ("receipt", job),
    ]
    assert [m["id"] for m in inbox.list_mail(store, review=True)] == ["m3"]
    with store.tx() as db:
        inbox.ingest(db, letter(5, "Re: Technical interview", "Could you send your availability?"))
    linked = inbox.list_mail(store, review=True)[0]
    assert linked["job_id"] == job and linked["id"] == "m5"
    outcomes.link_message(store, linked["id"], job, "followup")
    assert inbox.list_mail(store, job_id=job)[0]["review"] == 0
    assert applications.inspect_application(store, job)["stage"] == "applied"


def test_filled_position_and_real_interview_confirmation_are_not_ignored(store):
    configured(store)
    with store.tx() as db:
        assert inbox.ingest(
            db,
            letter(
                1,
                "Thank you for your interest",
                "Unfortunately we just hired someone for this role, so the position is no longer available.",
            ),
        )
        assert inbox.ingest(
            db, letter(2, "Interview confirmation", "See you tomorrow.", thread_id="next")
        )
    assert [m["category"] for m in inbox.list_mail(store, review=True)] == ["interview", "rejection"]


def prepare(store, monkeypatch):
    configured(store)
    job = uncertain(store)
    message = letter(2, "Decision", "We decided not to proceed. Requisition: 347", thread_id="t2")
    previous = dict(message, sender_verified=False)
    inbox.sync_once(store, client=Mailbox([([letter(1), previous], "31")]))
    with store.tx() as db:
        save_setting(db, "permissions", {"labels": True})
        db.execute("UPDATE mail_messages SET category='receipt' WHERE id='m2'")

    class Recheck:
        mailbox = ACCOUNT

        def get_message(self, mid):
            assert mid == "m2"
            return message

    monkeypatch.setattr(inbox, "connect", lambda store: Recheck())
    return job, message


def test_verified_recheck_is_preview_first_and_idempotent(store, monkeypatch):
    job, _ = prepare(store, monkeypatch)
    with store.tx(write=False) as db:
        cursor = setting(db, "mail_cursor")
    assert inbox.recheck_rejections(store) == {"checked": 1, "matched": 1, "corrected": 0}
    assert applications.inspect_application(store, job)["stage"] == "applied"
    assert inbox.recheck_rejections(store, apply=True)["corrected"] == 1
    assert not inbox.list_mail(store, review=True)
    assert applications.inspect_application(store, job)["stage"] == "rejected"
    assert inbox.recheck_rejections(store, apply=True)["corrected"] == 0
    with store.tx(write=False) as db:
        assert setting(db, "mail_cursor") == cursor
        assert one(db, "SELECT count(*) FROM outcome_events WHERE kind='rejection'")[0] == 1
        assert one(db, "SELECT category FROM pending_labels WHERE message_id='m2'")[0] == "rejection"
        assert one(db, "SELECT state FROM nodes WHERE subject='m2' AND step='review_mail'")[0] == "done"
        assert one(db, "SELECT count(*) FROM proofs WHERE kind='gmail'")[0] == 1


def test_recheck_leaves_uncertain_changed_and_owner_decisions_alone(store, monkeypatch):
    job, m = prepare(store, monkeypatch)
    for change in [
        {"sender_verified": False},
        {"recipient": "elsewhere@example.test"},
        {"body": "different"},
        {"thread_id": "different"},
        {"id": "other"},
    ]:
        original = m.copy()
        m.update(change)
        assert inbox.recheck_rejections(store, apply=True)["corrected"] == 0
        m.update(original)
    outcomes.link_message(store, "m2", None, "other")
    assert inbox.recheck_rejections(store, apply=True)["checked"] == 0
    assert applications.inspect_application(store, job)["stage"] == "applied"
