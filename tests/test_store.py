import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from jobbot import vault
from jobbot.db import Problem, Store, event, one, save_setting, setting, verify


def test_focused_verification_does_not_need_a_shared_cache_or_temp_root(tmp_path):
    blocked = tmp_path / "unavailable"
    blocked.write_text("reserved")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-W",
            "error",
            "-o",
            f"cache_dir={blocked / 'cache'}",
            f"{__file__}::test_rollback_and_private_paths",
        ],
        env=dict(os.environ, PYTEST_DEBUG_TEMPROOT=str(blocked)),
        text=True,
        capture_output=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert blocked.read_text() == "reserved"


def test_backup_and_restore_without_replacing_active_data(store, tmp_path):
    with store.tx() as db:
        event(db, "example", "demo")
        save_setting(db, "permissions", {"applications": True})
        save_setting(db, "schedules", {"daily": True})
        db.execute("INSERT INTO documents VALUES ('a','Sample','resume',X'01','d',1,1)")
        db.execute("INSERT INTO logins VALUES('sample','session',123)")
    snapshot = store.backup()
    with store.tx() as db:
        event(db, "later")
    restored = Store.restore(snapshot, tmp_path / "recovery")
    with restored.tx(write=False) as db:
        verify(db)
        assert setting(db, "paused") and setting(db, "restored")
        assert not setting(db, "schedules") and not setting(db, "permissions")
        assert one(db, "SELECT content FROM documents")[0] == bytes([1])
        assert not one(db, "SELECT * FROM logins")
        assert one(db, "SELECT * FROM events WHERE kind='example'")
        assert not one(db, "SELECT * FROM events WHERE kind='later'")
    with pytest.raises(Problem):
        Store.restore(snapshot, store.root)
    with Store(store.root).tx(write=False) as db:
        assert one(db, "SELECT * FROM events WHERE kind='later'")


def test_rollback_and_private_paths(store):
    with pytest.raises(Problem):
        Store(Path.cwd() / "private")
    with pytest.raises(sqlite3.IntegrityError), store.tx() as db:
        event(db, "temporary")
        db.execute("INSERT INTO logins VALUES('bad','other',1)")
    with store.tx(write=False) as db:
        assert one(db, "SELECT COUNT(*) FROM events")[0] == 0
        with pytest.raises(sqlite3.OperationalError):
            event(db, "read_only")


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_user_bound_credential_roundtrip(store):
    value = {"opaque": "synthetic value for protection test"}
    vault.put(store.root, "gmail-read", value)
    assert value["opaque"].encode() not in (store.root / "gmail-read.dpapi").read_bytes()
    assert vault.get(store.root, "gmail-read") == value
    assert vault.get(store.root, "gmail-send") is None
    assert value["opaque"].encode() not in store.backup().read_bytes()
