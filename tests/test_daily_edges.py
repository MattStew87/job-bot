from datetime import UTC, datetime

import pytest
from factory import posting
from test_discovery import drain, source_setup

from jobbot import discovery, graph, jobs, scheduler, sources
from jobbot.db import Problem, Store


@pytest.mark.parametrize("action", ["pause", "cancel"])
def test_paused_or_cancelled_daily_search_stops_its_platform_work(store, action):
    source_setup(store, "Science")
    scheduler.save_schedules(store, scheduler.Schedules(platforms=["linkedin"]))
    run = discovery.start_daily_search(store)["id"]
    task = graph.get_work(store)[0]
    graph.control_run(store, run, action)
    store = Store(store.root)
    assert graph.get_work(store) == []
    with pytest.raises(Problem):
        graph.claim_task(store, task["id"], "researcher")
    if action == "pause":
        graph.control_run(store, run, "resume")
        assert graph.get_work(store) == [task]


def test_stale_saic_batch_cannot_replace_a_newer_completed_scan(store):
    source_setup(store)
    scheduler.save_schedules(store, scheduler.Schedules(saic=True))
    day = datetime(2026, 7, 13, 14, tzinfo=UTC)
    previous = scheduler.due(store, at=day)[0]
    lease = discovery.claim_search(store, "worker")
    discovery.process(store, lease, fetch=lambda _: [posting(company="SAIC")])
    graph.control_run(store, previous["id"], "pause")
    current = scheduler.due(store, at=day.replace(day=14))[0]
    drain(store, lambda _: [posting(348, company="SAIC")])
    review = discovery.get_saic_review(store)
    assert review["id"] == current["id"] and review["qualified"] == 1
    graph.control_run(store, previous["id"], "resume")
    drain(store, lambda _: pytest.fail("Completed source was read again"))
    assert discovery.get_saic_review(store) == review
    assert discovery.get_search_results(store, previous["id"])["status"] == "superseded"


def test_verified_employer_closure_beats_better_matching_feed_title(store):
    source_setup(store)
    sources.save_source(
        store,
        sources.Source(
            kind="posting", name="Example Works", locator=posting()["url"], enabled=True, trusted=True
        ),
    )
    sources.save_source(
        store,
        sources.Source(kind="rss", name="News", locator="https://feed.example/jobs", enabled=True),
    )
    discovery.start_daily_search(store)
    employer = posting(title="Systems Engineering Associate", closed=True)
    drain(store, lambda src: [employer if src["trusted"] else posting(requisition="")])
    result = discovery.get_search_results(store)
    assert result["counts"] == {"closed": 1}
    assert result["qualified"] == 0


@pytest.mark.parametrize("same_day", [True, False])
def test_duplicate_board_record_retains_its_url_alias(store, same_day):
    source_setup(store, "First", "Second", "Third")
    scheduler.save_schedules(store, scheduler.Schedules(daily=True, timezone="UTC"))
    day = datetime(2026, 7, 13, 14, tzinfo=UTC)
    scheduler.due(store, at=day)
    third = posting(348, requisition="")
    boards = {
        "First": [posting()],
        "Second": [posting(348, requisition=posting()["requisition"])],
        "Third": [third] if same_day else [],
    }
    drain(store, lambda src: boards[src["name"]])
    if not same_day:
        scheduler.due(store, at=day.replace(day=14))
        drain(store, lambda src: [third] if src["name"] == "Third" else [])
    applications = [run for run in graph.workflow_status(store) if run["kind"] == "application"]
    assert len(applications) == 1


@pytest.mark.parametrize("trusted, requisition", [(False, "347"), (True, "348")])
def test_untrusted_or_conflicting_links_cannot_attach_another_opening(store, trusted, requisition):
    source_setup(store, "Science")
    other = posting(348, requisition=requisition, apply_url=posting()["url"])
    sources.save_source(
        store,
        sources.Source(
            kind="posting", locator=other["url"], name="Example Works", enabled=True, trusted=trusted
        ),
    )
    discovery.start_daily_search(store)
    drain(store, lambda src: [other if src["kind"] == "posting" else posting()])
    assert jobs.import_job(store, posting(348))["created"]


def test_reject_unsupported_career_link_selector_when_saving_source(store):
    source_setup(store)
    source = sources.Source(
        kind="careers",
        name="Example Works",
        locator="https://boards.example/careers",
        selector="div.jobs a.opening",
        enabled=True,
    )
    with pytest.raises(Problem, match="(?i)selector"):
        sources.save_source(store, source)
    source.selector = "a.opening"
    assert sources.save_source(store, source)["selector"] == "a.opening"


def test_skipped_history_does_not_exhaust_grading_limit_before_new_match(store):
    source_setup(store, "Science", max_grades=1)
    prior = jobs.import_job(store, posting())
    jobs.skip_job(store, prior["job_id"])
    discovery.start_daily_search(store)
    drain(store, lambda _: [posting(), posting(348)])
    result = discovery.get_search_results(store)
    assert result["qualified"] == 1
    assert any(hit["url"] == posting(348)["url"] and hit["route"] == "ready" for hit in result["jobs"])
