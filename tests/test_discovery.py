import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from factory import configured, posting

from jobbot import discovery, graph, jobs, scheduler, sources, system
from jobbot.db import Problem, Store, one, rows, save_setting, setting
from jobbot.saic import ListingChanged


def source_setup(store, *names, **preferences):
    configured(store, active=False, **preferences)
    with store.tx() as db:
        save_setting(db, "catalog_loaded", True)
    for name in names:
        sources.save_source(
            store,
            sources.Source(
                name=name, locator=name.lower(), kind="greenhouse", enabled=True, trusted=True
            ),
        )


def drain(store, fetch):
    for _ in range(40):
        lease = discovery.claim_search(store, "test")
        if not lease:
            return
        discovery.process(store, lease, fetch=fetch)
    raise AssertionError("Did not settle")


def test_parallel_fanout_single_daily_trigger_and_retained_history(store):
    source_setup(store, "Science", "Systems", daily_target=5, referral_companies=["Example Works"])
    with ThreadPoolExecutor(4) as pool:
        started = list(pool.map(lambda _: discovery.start_daily_search(store), range(4)))
    assert sum(r["created"] for r in started) == 1
    run = started[0]["id"]
    barrier = threading.Barrier(2, timeout=5)

    def fetch(src):
        barrier.wait()
        if src["name"] == "Science":
            return [
                posting(),
                posting(348, title="Architect"),
                posting(349, required_skills=["COBOL"]),
                posting(350, company="Other Works", preferred_skills=["Fortran"]),
            ]
        return [posting(url=posting()["url"] + "?utm_source=abc"), posting(351, closed=True)]

    leases = [discovery.claim_search(store, "test") for _ in range(2)]
    assert not discovery.claim_search(store, "race")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda x: discovery.process(store, x, fetch=fetch), leases))
    store = Store(store.root)
    drain(store, lambda _: pytest.fail("Repeated a completed fetch"))
    result = discovery.get_search_results(store, run)
    assert result["status"] == "complete"
    assert result["evaluated"] == 5
    assert result["qualified"] == 2 and result["shortfall"] == 3
    assert result["duplicates"] == 1 and result["failures"] == 0
    assert set(row["route"] for row in result["jobs"]) == {
        "held",
        "ready",
        "clarify",
        "unsuitable",
        "closed",
    }
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM jobs")[0] == 5
        assert one(db, "SELECT count(*) FROM attempts")[0] == 0
        assert len(rows(db, "SELECT * FROM applications WHERE stage='held'")) == 1
        assert not setting(db, "permissions", {}).get("applications")
    assert discovery.start_daily_search(store)["id"] == run
    assert not discovery.claim_search(store, "test")


def test_bounded_sources_priority_cap_failure_and_zero_results(store):
    source_setup(store, "Incomplete", "Useful", "Spare", max_sources=2, max_grades=1)

    def fetch(src):
        if src["name"] == "Incomplete":
            raise ValueError("Synthetic private parsing failure")
        return [posting(351, title="President"), posting(352), posting(353)]

    r = discovery.start_daily_search(store)
    drain(store, fetch)
    with store.tx() as db:
        db.execute("UPDATE nodes SET due=0 WHERE state='retry'")
    drain(store, fetch)
    result = discovery.get_search_results(store, r["id"])
    assert result["status"] == "complete" and result["failures"] == 1
    assert result["evaluated"] == 1 and result["qualified"] == 1 and result["truncated"] == 2
    assert result["jobs"][0]["title"] == "Systems Engineer"
    assert "private" not in str(result)
    assert discovery.claim_search(store, "test") is None


def test_private_sources_disabled_and_no_auto_expansion(store):
    catalog = sources.list_sources(store)
    assert len(catalog) == 168
    assert [s["kind"] for s in catalog].count("hn") == 1
    imported = sources.save_source(
        store, sources.Source(kind="careers", name="New Source", locator="https://jobs.example/careers")
    )
    assert not imported["enabled"]
    jobs.import_job(store, posting())
    assert len(sources.list_sources(store)) == 169
    with pytest.raises(ValueError):
        sources.save_source(
            store, sources.Source(kind="rss", name="Unsupported", locator="http://localhost/feed")
        )
    with pytest.raises(Problem):
        discovery.start_daily_search(store)


def test_saic_atomic_publication_time_and_disabled_default(store):
    source_setup(store, "Science")
    date = datetime(2026, 7, 13, 12, 59, tzinfo=UTC)
    with pytest.raises(Problem):
        discovery.start_saic_review(store)
    assert scheduler.due(store, at=date.replace(hour=14)) == []
    scheduler.save_schedules(store, scheduler.Schedules(saic=True))
    assert scheduler.due(store, at=date) == []
    result = scheduler.due(store, at=date.replace(hour=13))[0]
    assert scheduler.due(store, at=date.replace(hour=14)) == []
    assert discovery.get_saic_review(store)["jobs"] == []

    def first(src):
        assert src["kind"] == "saic"
        return [posting(company="SAIC"), posting(360, company="SAIC", clearance_required=True)]

    drain(store, first)
    old = discovery.get_saic_review(store)
    assert old["id"] == result["id"] and len(old["jobs"]) == 1
    assert old["jobs"][0]["route"] == "manual"
    with pytest.raises(Problem):
        jobs.prepare_application(store, old["jobs"][0]["job_id"])

    def changed(src):
        raise ListingChanged("count changed twice")

    later = scheduler.due(store, at=date.replace(day=14, hour=14))[0]
    drain(store, changed)
    assert discovery.get_saic_review(store)["id"] == old["id"]
    assert discovery.get_search_results(store, later["id"])["status"] == "failed"
    assert not discovery.claim_search(store, "test")
    system.set_pause(store, True)
    assert not scheduler.due(Store(store.root), at=date.replace(day=15, hour=14))


def test_supplement_is_optional_and_does_not_hold_local_join(store):
    source_setup(
        store, "Science", excluded_title_terms=["Senior"], search_notes="Prefer simulation tools."
    )
    prefs = scheduler.Schedules(platforms=["linkedin", "indeed", "wellfound", "handshake"])
    scheduler.save_schedules(store, prefs)
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting()])
    assert discovery.get_search_results(store, run)["status"] == "complete"
    work = [w for w in graph.get_work(store) if w["step"] == "supplement"]
    assert len(work) == 4
    task = graph.claim_task(store, work[0]["id"], "agent")
    assert task["payload"]["search_notes"] == "Prefer simulation tools."
    assert task["payload"]["excluded_title_terms"] == ["Senior"]
    found = discovery.add_supplement(store, task["id"], task["token"], [posting(349)])
    assert found["added"] == 1
    assert discovery.get_search_results(store, run)["qualified"] == 2
    with store.tx(write=False) as db:
        assert not jobs.job_data(db, found["jobs"][0])["trusted_source"]
        assert jobs.application(db, found["jobs"][0])["stage"] == "review"
    graph.report_task(store, task["id"], task["token"], "complete", "One confirmed public posting.")
    with pytest.raises(Problem):
        discovery.add_supplement(store, task["id"], task["token"], [posting(350)])


def test_late_receipt_or_skip_blocks_new_daily_intent(store):
    source_setup(store, "Science")
    prior = jobs.import_job(store, posting())
    jobs.skip_job(store, prior["job_id"])
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting()])
    result = discovery.get_search_results(store, run)
    assert result["qualified"] == 0 and result["jobs"][0]["route"] == "history"
    assert not graph.get_work(store)
