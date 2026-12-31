from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from factory import posting
from test_discovery import drain, source_setup

from jobbot import discovery, graph, jobs, scheduler
from jobbot.commands import dispatch
from jobbot.db import Problem, Store, one
from jobbot.saic import ListingChanged


def due_today(store):
    time = scheduler.local_time(scheduler.Schedules(), "saic").replace(hour=14)
    return scheduler.due(store, at=time)


def test_check_now_is_owner_only_and_reuses_in_flight_scan_with_schedule_off(store):
    source_setup(store)
    with pytest.raises(Problem, match="restricted"):
        dispatch(store, "check_saic_now", {})

    with ThreadPoolExecutor(4) as pool:
        checks = list(pool.map(lambda _: dispatch(store, "check_saic_now", {}, owner=True), range(4)))
    run = checks[0]["id"]
    assert {check["id"] for check in checks} == {run}
    assert sum(check["created"] for check in checks) == 1
    assert discovery.get_saic_review(store)["attempt"]["status"] == "queued"
    assert not scheduler.get_schedules(store)["saic"]
    assert due_today(store) == []
    with store.tx(write=False) as db:
        trigger = one(db, "SELECT trigger_key FROM runs WHERE id=?", (run,))[0]
        assert trigger.startswith(checks[0]["date"] + ":manual:")

    store = Store(store.root)
    lease = discovery.claim_search(store, "test")
    assert discovery.get_saic_review(store)["attempt"]["status"] == "checking"
    assert discovery.check_saic_now(store)["id"] == run
    discovery.process(store, lease, fetch=lambda _: [posting(company="SAIC")])
    drain(store, lambda _: pytest.fail("Completed source was read again"))
    review = discovery.get_saic_review(store)
    assert review["attempt"]["status"] == "complete"
    assert review["date"] == checks[0]["date"]
    assert review["qualified"] == 1
    assert review["jobs"][0]["route"] == "manual"
    with pytest.raises(Problem):
        jobs.prepare_application(store, review["jobs"][0]["job_id"])

    failed = discovery.check_saic_now(store)
    assert failed["created"] and failed["id"] != run
    assert discovery.get_saic_review(store)["id"] == run

    def changed(_):
        raise ListingChanged("count changed twice")

    drain(store, changed)
    review = discovery.get_saic_review(store)
    assert review["id"] == run
    assert review["attempt"]["id"] == failed["id"]
    assert review["attempt"]["status"] == "failed"
    assert review["attempt"]["reason"]
    assert review["qualified"] == 1
    assert discovery.check_saic_now(store)["created"]


def test_check_now_can_replace_completed_scheduled_scan_without_resetting_it(store):
    source_setup(store)
    scheduler.save_schedules(store, scheduler.Schedules(saic=True))
    scheduled = due_today(store)[0]
    assert discovery.check_saic_now(store)["id"] == scheduled["id"]
    drain(store, lambda _: [posting(company="SAIC")])

    manual = discovery.check_saic_now(store)
    assert manual["created"] and manual["id"] != scheduled["id"]
    drain(store, lambda _: [posting(348, company="SAIC")])
    assert due_today(store) == []
    assert discovery.get_saic_review(store)["id"] == manual["id"]


def test_same_date_scheduled_scan_can_publish_after_manual_scan(store):
    source_setup(store)
    manual = discovery.check_saic_now(store)
    drain(store, lambda _: [posting(company="SAIC")])

    scheduler.save_schedules(store, scheduler.Schedules(saic=True))
    scheduled = due_today(store)[0]
    drain(store, lambda _: [posting(348, company="SAIC")])
    assert discovery.get_saic_review(store)["id"] == scheduled["id"]
    assert discovery.get_saic_review(store)["attempt"]["id"] == scheduled["id"]
    assert discovery.get_search_results(store, manual["id"])["date"] == scheduled["date"]


def test_older_manual_scan_cannot_overwrite_newer_scan_on_same_date(store):
    source_setup(store)
    previous = discovery.check_saic_now(store)
    lease = discovery.claim_search(store, "worker")
    discovery.process(store, lease, fetch=lambda _: [posting(company="SAIC")])
    graph.control_run(store, previous["id"], "pause")

    current = discovery.check_saic_now(store)
    assert current["created"]
    drain(store, lambda _: [posting(348, company="SAIC")])
    latest = discovery.get_saic_review(store)
    graph.control_run(store, previous["id"], "resume")
    drain(store, lambda _: pytest.fail("Completed source was read again"))
    assert discovery.get_saic_review(store) == latest
    assert discovery.get_search_results(store, previous["id"])["status"] == "superseded"


def test_check_now_reuses_unfinished_scan_across_the_eastern_date_boundary(store):
    source_setup(store)
    scheduler.save_schedules(store, scheduler.Schedules(saic=True))
    yesterday = scheduler.local_time(scheduler.Schedules(), "saic").replace(hour=14) - timedelta(days=1)
    previous = scheduler.due(store, at=yesterday)[0]
    assert discovery.check_saic_now(store)["id"] == previous["id"]
    current = due_today(store)[0]
    assert current["id"] != previous["id"]
    assert discovery.check_saic_now(store)["id"] == current["id"]
    assert not due_today(store)
