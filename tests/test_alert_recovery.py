import pytest
from test_inbox import ACCOUNT, letter

from jobbot import inbox
from jobbot.db import Problem, now, one, save_setting, setting


def test_recover_only_missed_verified_alerts_and_preserve_history(store, monkeypatch):
    cursor = {"history_id": "123"}
    with store.tx() as db:
        save_setting(db, "mailbox", ACCOUNT)
        save_setting(db, "mail_cursor", cursor)
        save_setting(db, "permissions", {"labels": True})
        inbox.ingest(db, letter(7, "New jobs this week", "Existing"))
        inbox.ingest(db, letter(8, "New jobs this week", "Existing without a Gmail label"))
        db.execute("DELETE FROM pending_labels")

    class Recent:
        mailbox = ACCOUNT

        def recent_alert_candidates(self, since, label):
            assert label == "Job alerts"
            assert abs(now() - since - 2 * inbox.DAY) < 5
            return [
                letter(1, "New jobs this week", "Example", sender_verified=False, alert_verified=True),
                letter(2, "New jobs this week", "Unverified", sender_verified=False),
                letter(3, "New jobs this week", "Other", recipient="other@example.test"),
                letter(4, "New jobs this week", "Old", received_at=since - 1),
                letter(5, "We received your application", "Example"),
                letter(7, "New jobs this week", "Existing", alert_labeled=True),
                letter(8, "New jobs this week", "Existing without a Gmail label"),
            ]

    monkeypatch.setattr(inbox, "connect", lambda store: Recent())
    assert inbox.recover_recent_alerts(store) == {
        "checked": 7,
        "missing": 2,
        "labeled": 1,
        "queued": 0,
        "unverified": 2,
    }
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM pending_labels")[0] == 0
    assert inbox.recover_recent_alerts(store, apply=True)["queued"] == 2
    assert inbox.recover_recent_alerts(store, apply=True)["queued"] == 0
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM mail_messages")[0] == 3
        assert {tuple(r) for r in db.execute("SELECT message_id,category FROM pending_labels")} == {
            ("m1", "alert"),
            ("m8", "alert"),
        }
        assert setting(db, "mail_cursor") == cursor


def test_alert_recovery_does_not_grant_access(store):
    with pytest.raises(Problem, match="label"):
        inbox.recover_recent_alerts(store, apply=True)
