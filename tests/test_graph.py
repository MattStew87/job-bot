import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from jobbot import graph
from jobbot.db import Problem, Store, one, rows


def fixture(db, trigger="day"):
    run, fresh = graph.start(db, "daily", trigger, {})
    assert fresh
    return run


def test_parallel_children_join_on_success_and_permanent_failure(store):
    with store.tx() as db:
        run = fixture(db)
        children = [graph.add(db, run, "fetch", n, max_failures=1) for n in ("one", "two")]
        join = graph.add(db, run, "join", run, needs=children)
        assert graph.start(db, "daily", "day", {}) == (run, False)
        a = graph.claim(db, "a")
        b = graph.claim(db, "b")
        assert {a["id"], b["id"]} == set(children)
        assert not graph.claim(db, "c")
        graph.advance(db, b["id"], b["token"], state="retry", reason="Source unavailable")
        assert not graph.claim(db, "c")
        graph.advance(db, a["id"], a["token"], checkpoint={"accepted": 2})
        c = graph.claim(db, "c")
        assert c["id"] == join
        graph.advance(db, join, c["token"])
        assert not graph.claim(db, "d")
    report = graph.workflow_status(store)[0]
    assert (report["control"], report["completed"], report["failed"]) == ("complete", 2, 1)


def test_atomic_claims_and_browser_lease_expiry(store, monkeypatch):
    monkeypatch.setattr(graph, "now", lambda: 1000)
    with store.tx() as db:
        run = fixture(db)
        node = graph.add(db, run, "apply", "job", resource="browser:job", route="dot")
        graph.add(db, fixture(db, "second"), "apply", "job", resource="browser:job", route="dot")

    def race(n):
        with store.tx() as db:
            return graph.claim(db, str(n), node_id=node, route="dot")

    with ThreadPoolExecutor(max_workers=6) as pool:
        winners = [i for i in pool.map(race, range(12)) if i]
    assert len(winners) == 1
    monkeypatch.setattr(graph, "now", lambda: 1121)
    assert graph.get_work(store) == []
    with store.tx() as db:
        with pytest.raises(Problem):
            graph.advance(db, node, winners[0]["token"])
        assert one(db, "SELECT state FROM nodes WHERE id=?", (node,))[0] == "blocked"


def test_crash_backoff_expiry_and_checkpoint(store, monkeypatch):
    monkeypatch.setattr(graph, "now", lambda: 100)
    with store.tx() as db:
        run = fixture(db)
        node = graph.add(db, run, "collect", "sample")
        old = graph.claim(db, "lost", ttl=10)
    monkeypatch.setattr(graph, "now", lambda: 111)
    with Store(store.root).tx() as db:
        assert graph.claim(db, "restored") is None
    monkeypatch.setattr(graph, "now", lambda: 116)
    with store.tx() as db:
        new = graph.claim(db, "restored")
        assert new["token"] != old["token"]
        with pytest.raises(Problem):
            graph.advance(db, node, old["token"])
        graph.advance(db, node, new["token"], state="waiting_person", checkpoint={"page": 2})
    graph.control_run(store, run, "pause")
    with Store(store.root).tx() as db:
        graph.resume(db, node, "waiting_person")
        assert not graph.claim(db, "blocked")
    graph.control_run(store, run, "resume")
    with store.tx() as db:
        assert graph.claim(db, "final")["checkpoint"] == {"page": 2}
    graph.control_run(store, run, "cancel")
    with store.tx() as db:
        assert not graph.claim(db, "after")
        assert rows(db, "SELECT * FROM transitions WHERE node_id=?", (node,))[-1]["state"] == "cancelled"


def test_unavailable_dot_and_model_do_not_block_local_work(store):
    with store.tx() as db:
        run = fixture(db)
        task = graph.add(db, run, "investigate", "route", route="dot", payload={"site": "example.test"})
        graph.add(db, run, "model", "ambiguous", route="model")
        graph.add(db, run, "poll", "mail")
        assert graph.claim(db, "worker")["step"] == "poll"

    def cli(name, **data):
        r = subprocess.run(
            [sys.executable, "-m", "jobbot", "tool", name, "--stdin"],
            input=json.dumps(data),
            text=True,
            capture_output=True,
            check=True,
        )
        return json.loads(r.stdout)

    assert cli("get_work")[0]["id"] == task
    lease = cli("claim_task", node_id=task, owner="local-skill")
    assert lease["payload"] == {"site": "example.test"}
    assert cli(
        "report_task", node_id=task, token=lease["token"], outcome="complete", note="Checked public role"
    )["recorded"]
    assert graph.get_work(store) == []


def test_resource_budget_no_longer_dispatches(store):
    with store.tx() as db:
        run, _ = graph.start(db, "scan", "limit", {}, budget=1)
        n = graph.add(db, run, "one", "a")
        graph.add(db, run, "two", "b")
        graph.advance(db, n, graph.claim(db, "a")["token"])
        assert graph.claim(db, "a") is None
    assert graph.workflow_status(store)[0]["failed"] == 1


def test_pausing_daily_work_freezes_running_supplements_and_preserves_individual_pause(store):
    with store.tx() as db:
        daily = fixture(db)
        graph.add(db, daily, "rank_search", "local")
        run, _ = graph.start(db, "supplement", "day", {"search": daily})
        first = graph.add(db, run, "supplement", "first", route="dot")
        second = graph.add(db, run, "supplement", "second", route="dot")
    token = graph.claim_task(store, first, "assistant")["token"]
    graph.control_run(store, daily, "pause")
    with pytest.raises(Problem):
        graph.heartbeat(store, first, token)
    with pytest.raises(Problem):
        graph.report_task(store, first, token, "complete", "Finished")
    graph.control_run(store, run, "pause")
    graph.control_run(store, daily, "resume")
    assert not graph.get_work(store)
    graph.control_run(store, run, "resume")
    assert [node["id"] for node in graph.get_work(store)] == [second]
    graph.control_run(store, daily, "cancel")
    assert all(item["control"] == "cancelled" for item in graph.workflow_status(store))
    with pytest.raises(Problem):
        graph.report_task(store, first, token, "complete", "Late")


def test_dot_budget_can_run_out_without_an_active_local_worker(store):
    with store.tx() as db:
        run, _ = graph.start(db, "supplement", "limit", {}, budget=1)
        first = graph.add(db, run, "investigate", "first", route="dot")
        graph.add(db, run, "investigate", "second", route="dot")
    token = graph.claim_task(store, first, "assistant")["token"]
    graph.report_task(store, first, token, "complete", "Verified")
    assert not graph.get_work(store)
    status = graph.workflow_status(store)[0]
    assert status["control"] == "complete" and status["failed"] == 1


def test_overview_agrees_with_disabled_and_paused_dot_queue(store):
    from factory import configured, queued

    from jobbot import dashboard, system

    configured(store, active=False)
    queued(store)
    with store.tx() as db:
        run = fixture(db)
        graph.add(db, run, "investigate", "example", route="dot")
    assert len(graph.get_work(store)) == dashboard.get_daily_summary(store)["work"]["waiting_dot"] == 1
    system.set_pause(store, True)
    assert not graph.get_work(store) and not dashboard.get_daily_summary(store)["work"]["waiting_dot"]
