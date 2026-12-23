import pytest
from factory import configured, queued

from jobbot import graph
from jobbot.commands import dispatch
from jobbot.db import Problem


def test_application_workflow_identifies_the_posting(store):
    configured(store, active=False)
    job_id = queued(store, company="Example Labs")

    [run] = graph.workflow_status(store)
    assert (run.get("title"), run.get("company"), run.get("job_id")) == (
        "Systems Engineer",
        "Example Labs",
        job_id,
    )
    assert run["kind"] == "application" and run["total"] == 1


def test_workflow_pages_keep_old_pauses_and_full_history_accessible(store):
    with store.tx() as db:
        paused, _ = graph.start(db, "daily", "2026-12-01", {})
        for i in range(61):
            run, _ = graph.start(db, "gmail", f"test-sync-{i}", {})
            graph.settle(db, run)
        active, _ = graph.start(db, "supplement", "2026-12-02", {})
    graph.control_run(store, paused, "pause")
    assert paused not in {run["id"] for run in graph.workflow_status(store)}

    first = dispatch(store, "workflow_page", {"limit": 1}, owner=True)
    assert first["total"] == 2
    assert [run["id"] for run in first["items"]] == [paused]
    assert first["items"][0]["search_date"] == "2026-12-01"
    second = dispatch(store, "workflow_page", {"offset": 1, "limit": 1}, owner=True)
    assert [run["id"] for run in second["items"]] == [active]

    history = {"view": "history", "limit": 60}
    recent = dispatch(store, "workflow_page", history, owner=True)
    older = dispatch(store, "workflow_page", {**history, "offset": 60}, owner=True)
    assert recent["total"] == older["total"] == 61
    assert len(recent["items"]) == 60
    assert len(older["items"]) == 1
    assert older["items"][0]["id"] not in {run["id"] for run in recent["items"]}

    graph.control_run(store, active, "cancel")
    clamped = dispatch(store, "workflow_page", {"offset": 1, "limit": 1}, owner=True)
    assert clamped["offset"] == 0
    assert [run["id"] for run in clamped["items"]] == [paused]
    [cancelled] = dispatch(store, "workflow_page", {"view": "history", "limit": 1}, owner=True)["items"]
    assert (cancelled["id"], cancelled["control"]) == (active, "cancelled")
    with pytest.raises(Problem, match="restricted tool"):
        dispatch(store, "workflow_page", {})
