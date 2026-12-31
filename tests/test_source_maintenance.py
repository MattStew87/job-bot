import json

import pytest
from factory import configured, posting

from jobbot import graph, readers, sources, system
from jobbot.db import Problem, one, save_setting

BOARD = "https://boards.example/jobs"


def setup_failure(store, *, duplicate=False, trusted=False):
    configured(store)
    target = sources.Source(name="Example", kind="ashby", locator="example", enabled=True)
    with store.tx() as db:
        save_setting(db, "catalog_loaded", True)
        save_setting(db, "automatic_applications", True)
        first = sources.register(
            db,
            sources.Source(name="Example", kind="careers", locator=BOARD, enabled=True, trusted=trusted),
            "private",
        )
        if duplicate:
            sources.register(db, target, "private")
        run, _ = graph.start(db, "daily", "2026-01-01", {})
        node = graph.add(db, run, "fetch_source", first, payload={"name": "Example"})
        graph.transition(db, node, "failed", reason="HTTP 404")
        db.execute("UPDATE sources SET failure='HTTP 404' WHERE id=?", (first,))
    return node, first, target


@pytest.mark.parametrize("duplicate", [True, False])
def test_review_only_feed_repair_preserves_failures_permissions_and_registration_count(
    store, monkeypatch, duplicate
):
    node, first, target = setup_failure(store, duplicate=duplicate)
    monkeypatch.setattr(readers, "fetch_source", lambda row: [posting()])
    result = sources.recheck_failed(store, first, target, "Corrected board")
    assert result["received"] == 1 and result["combined"] == duplicate
    (after,) = sources.list_sources(store)
    assert after["kind"] == "ashby" and after["enabled"] and not after["trusted"]
    assert after["last_success"] and not after["failure"]
    assert system.system_status(store)["automatic"]
    (run,) = graph.workflow_page(store, view="history")["items"]
    assert run["steps"][0]["name"] == "Example"
    with store.tx(write=False) as db:
        failed = one(db, "SELECT * FROM nodes WHERE id=?", (node,))
        assert failed["state"] == "failed" and failed["reason"] == "HTTP 404"
        assert "1 job" in json.loads(failed["checkpoint"])["recheck"]
        assert not one(db, "SELECT 1 FROM jobs")
        assert not one(db, "SELECT 1 FROM search_batches")


def test_recheck_avoids_live_sources_and_racing_edits(store, monkeypatch):
    _, first, target = setup_failure(store)
    with pytest.raises(Problem):
        sources.recheck_failed(store, first, target.model_copy(update={"trusted": True}), "Not allowed")

    def changed(row):
        with store.tx() as db:
            db.execute("UPDATE sources SET trusted=1")
        return [posting()]

    monkeypatch.setattr(readers, "fetch_source", changed)
    with pytest.raises(Problem):
        sources.recheck_failed(store, first, target, "Changed board")
    with pytest.raises(Problem):
        sources.recheck_failed(store, first, target, "Changed board")
    (after,) = sources.list_sources(store)
    assert after["trusted"] and after["locator"] == BOARD


def test_recheck_cannot_promote_failed_or_invalid_feeds(store, monkeypatch):
    _, first, target = setup_failure(store, duplicate=True)

    def unavailable(_):
        raise readers.ReadError("provider-secret", status=429)

    monkeypatch.setattr(readers, "fetch_source", unavailable)
    with pytest.raises(Problem):
        sources.recheck_failed(store, first, target, "No results")
    assert len(sources.list_sources(store)) == 2
    assert all(not item["last_success"] for item in sources.list_sources(store))


def test_listing_page_is_review_only_and_cannot_take_a_private_url(store):
    configured(store)
    with store.tx() as db:
        page = next(iter(readers.LISTING_PAGES))
        for trusted, url in [(True, page), (False, "http://localhost/"), (False, BOARD)]:
            with pytest.raises(ValueError):
                sources.register(
                    db,
                    sources.Source(kind="listing_page", name="Example", locator=url, trusted=trusted),
                    "private",
                )
        sources.register(
            db, sources.Source(kind="listing_page", name="Example", locator=page), "private"
        )


def test_second_recheck_preserves_the_original_board_error_and_reports_recovery(store, monkeypatch):
    node, old, target = setup_failure(store)

    def not_ready(row):
        raise readers.ReadError(readers.Issue.EMPTY)

    monkeypatch.setattr(readers, "fetch_source", not_ready)
    sources.recheck_failed(store, old, target, "Board moved")
    (fixed,) = sources.list_sources(store)
    assert fixed["id"] != old
    monkeypatch.setattr(readers, "fetch_source", lambda row: [])
    sources.recheck_failed(store, fixed["id"], target, "Board moved, no open roles")
    with store.tx(write=False) as db:
        row = one(db, "SELECT * FROM nodes WHERE id=?", (node,))
        assert row["reason"] == "HTTP 404"
        assert "0 jobs read" in json.loads(row["checkpoint"])["recheck"]
