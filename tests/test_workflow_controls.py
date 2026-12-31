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


def test_workflow_pages_describe_rechecks_waits_and_mail_without_payloads(store):
    with store.tx() as db:
        db.execute(
            "INSERT INTO sources(id,name,kind,locator,origin,enabled,trusted) VALUES(?,?,?,?,?,?,?)",
            ("board-id", "Example Labs", "greenhouse", "example", "private", 1, 1),
        )
        daily, _ = graph.start(db, "daily", "2026-12-29", {})
        fetch = graph.add(db, daily, "fetch_source", "board-id", payload={"private": "SECRET"})
        rank = graph.add(db, daily, "rank_search", daily, needs=[fetch])
        graph.transition(
            db,
            fetch,
            "failed",
            reason="Public server timed out.",
            checkpoint={"recheck": "Later recheck succeeded.", "private": "SECRET"},
        )
        graph.transition(db, rank, "retry", reason="Waiting for Codex usage.", due=2000000000)

        manual, _ = graph.start(db, "saic", "2026-12-29:manual:example", {})
        fetch_saic = graph.add(db, manual, "fetch_source", "saic")
        graph.transition(db, fetch_saic, "failed", reason="Could not connect.")

        mail, _ = graph.start(db, "mail_review", "mail-id", {})
        node = graph.add(db, mail, "review_mail", "mail-id", route="dot")
        db.execute("INSERT INTO mail_threads VALUES('thread-id',1,1)")
        db.execute(
            """INSERT INTO mail_messages(id,thread_id,sender,verified,received_at,subject,body,links,
            category,review,node_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "mail-id",
                "thread-id",
                "private@example.test",
                1,
                1,
                "SECRET SUBJECT",
                "SECRET BODY",
                "[]",
                "rejection",
                1,
                node,
            ),
        )

    items = {run["id"]: run for run in graph.workflow_page(store)["items"]}
    assert items[daily]["failed"] == 1 and items[daily]["total"] == 2
    [ranking, source] = items[daily]["steps"]
    assert (source["name"], source["reason"], source["recheck"]) == (
        "Example Labs",
        "Public server timed out.",
        "Later recheck succeeded.",
    )
    assert (ranking["state"], ranking["due"]) == ("retry", 2000000000)
    assert items[mail]["mail_category"] == "rejection"
    assert items[mail]["sender_domain"] == "example.test"
    assert items[mail]["steps"][0]["state"] == "waiting_dot"
    assert "private@example.test" not in repr(items)
    assert "SECRET" not in repr(items)
    assert "steps" not in graph.workflow_status(store)[0]

    [historical] = graph.workflow_page(store, view="history")["items"]
    assert historical["id"] == manual
    assert historical["search_date"] == "2026-12-29"
    assert historical["steps"][0]["name"] == "SAIC"
    assert historical["steps"][0]["reason"] == "Could not connect."
