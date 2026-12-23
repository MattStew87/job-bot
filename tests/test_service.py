import json
import socket
import subprocess
import sys
from unittest.mock import Mock

import pytest
from test_dashboard import running

from jobbot.__main__ import parser, run
from jobbot.db import Problem, Store, now, one, save_setting, setting
from jobbot.system import set_pause
from jobbot.worker import Worker


def invoke(store, port, action):
    return run(parser().parse_args(["--home", str(store.root), "--port", str(port), action]))


def test_open_and_stop_are_bound_to_the_selected_store_and_port(store, tmp_path, monkeypatch):
    launch = Mock(return_value=True)
    monkeypatch.setattr("webbrowser.open", launch)
    with running(store) as origin:
        port = int(origin.rsplit(":", 1)[1])
        other = Store(tmp_path / "different")
        with store.tx(write=False) as db, other.tx() as second:
            save_setting(second, "worker", {**setting(db, "worker"), "id": "previous"})
        with pytest.raises(Problem):
            invoke(other, port, "open")
        with pytest.raises(Problem):
            invoke(store, port - 1, "open")
        with pytest.raises(Problem):
            invoke(store, port - 1, "stop")
        launch.assert_not_called()
        assert invoke(other, port, "probe") == {"ready": False}
        assert invoke(store, port, "probe") == {"ready": True}
        with other.tx(write=False) as db:
            assert not one(db, "SELECT 1 FROM logins")
        invoke(store, port, "open")
        assert launch.call_count == 1
        assert launch.call_args.args[0].startswith(origin + "/#login=")


def test_occupied_port_does_not_start_work(store):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        result = subprocess.run(
            [sys.executable, "-m", "jobbot", "--port", str(port), "serve"],
            capture_output=True,
            timeout=20,
        )
        assert result.returncode != 0
        with store.tx(write=False) as db:
            assert not setting(db, "worker")
            assert not one(db, "SELECT 1 FROM events WHERE kind='worker_stopped'")
        assert json.loads(result.stderr)["error"] == "Dashboard port is already in use."


def test_immediate_recovery_after_worker_crash(store):
    set_pause(store, True)
    crashed = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os, time
from jobbot.db import Store
from jobbot.worker import Worker
from jobbot.system import system_status
store = Store()
worker = Worker(store)
worker.start()
while system_status(store)['worker'] != 'online':
    time.sleep(.02)
os._exit(17)
""",
        ],
        timeout=15,
    )
    assert crashed.returncode == 17
    with store.tx(write=False) as db:
        previous = setting(db, "worker")
        assert previous["at"] > now() - 30
    with running(store) as origin:
        assert invoke(store, int(origin.rsplit(":", 1)[1]), "probe")["ready"]
        with store.tx(write=False) as db:
            assert setting(db, "paused") and setting(db, "worker")["id"] != previous["id"]


def test_a_second_worker_cannot_replace_a_live_owner_after_a_clock_jump(store):
    first = Worker(store)
    second = Worker(Store(store.root))
    first.start()
    try:
        with store.tx() as db:
            save_setting(db, "worker", {"at": now() - 600, "id": first.id})
        with pytest.raises(Problem, match="already running"):
            second.start()
    finally:
        second.stop()
        first.stop()


def test_stop_waits_for_worker_after_dashboard_goes_offline(store):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing

    port = 8720
    with store.tx() as db:
        save_setting(db, "worker", {"id": "ending", "at": now(), "port": port})
    with ThreadPoolExecutor(max_workers=1) as pool:
        with closing(store.worker_lock()):
            stop = pool.submit(invoke, store, port, "stop")
            with pytest.raises(TimeoutError):
                stop.result(timeout=1)
            with store.tx(write=False) as db:
                assert setting(db, "shutdown") == "ending"
        assert stop.result(timeout=5)["stopped"] is True
    with store.tx(write=False) as db:
        assert not setting(db, "worker")


def test_stop_without_server_remains_safe_to_repeat(store):
    assert invoke(store, 8787, "stop") == {"requested": False, "stopped": True}
