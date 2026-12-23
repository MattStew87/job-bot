from datetime import UTC, datetime

import pytest
from factory import configured, enable, posting, queued

from jobbot import applications as apps
from jobbot import config, graph, jobs, knowledge, scheduler, worker
from jobbot.db import Problem, Store
from jobbot.qualification import grade


def reserve(store, job_id):
    lease = apps.claim_application(store, job_id, "tester")
    token = lease["token"]
    field = knowledge.Field(prompt="Full name", field="name")
    apps.get_candidate_context(store, job_id, token, [field])
    attempt = apps.reserve_submission(store, job_id, token, posting()["url"], ["name"], True)
    return token, attempt["attempt_id"]


@pytest.mark.parametrize(
    "path", ["/jobs/../jobs/347", "/jobs/%2E%2e/jobs/347", "/jobs/./347", "/jobs/3%347"]
)
def test_browser_equivalent_path_cannot_duplicate_an_uncertain_attempt(store, path):
    configured(store)
    job_id = queued(store)
    apps.begin_dispatch(store, job_id, *reserve(store, job_id))
    store = Store(store.root)
    alias = posting(url="https://boards.example" + path, requisition="")
    with store.tx() as db:
        second, _ = jobs.record_job(db, alias, trusted=True)
        assert second == job_id
    with pytest.raises(Problem, match="previously attempted"), store.tx() as db:
        jobs.queue_application(db, second)


def test_verification_wait_keeps_new_qualification_requirements(store):
    configured(store)
    job_id = queued(store)
    token = apps.claim_application(store, job_id, "tester")["token"]
    apps.record_application_progress(store, job_id, token, "verification")
    with store.tx() as db:
        updated = posting(required_years=20)
        assert jobs.evaluate_job(db, updated)["decision"] == "unsuitable"
        jobs.record_job(db, updated, trusted=True)
    store = Store(store.root)
    with pytest.raises(Problem, match="changed requirements"):
        apps.retry_application(store, job_id, True)
    assert not graph.get_work(store)


def test_closure_while_uncertain_prevents_requeue_after_disproval(store):
    configured(store)
    job_id = queued(store)
    apps.begin_dispatch(store, job_id, *reserve(store, job_id))
    with store.tx() as db:
        jobs.record_job(db, posting(closed=True), trusted=True)
    store = Store(store.root)
    assert apps.inspect_application(store, job_id)["attempt"] == "uncertain"
    apps.resolve_submission(store, job_id, "not_submitted", "Portal confirms no application", True)
    assert apps.inspect_application(store, job_id)["stage"] == "closed"
    assert not graph.get_work(store)


def test_revised_destination_respects_dot_only_routing(store):
    configured(
        store,
        route="browser",
        approved_hosts=["boards.example", "dot.example"],
        dot_hosts=["dot.example"],
    )
    queued(store)
    with store.tx() as db:
        jobs.record_job(db, posting(apply_url="https://dot.example/jobs/347"), trusted=True)
    assert worker.next_browser(Store(store.root), "tester") is None
    assert graph.get_work(store)[0]["step"] == "apply"


def test_owner_answer_superseding_profile_requires_new_review(store):
    configured(store)
    job_id = queued(store)
    token, attempt = reserve(store, job_id)
    knowledge.add_fact(store, "Full name", "Revised Name")
    with pytest.raises(Problem):
        apps.begin_dispatch(Store(store.root), job_id, token, attempt)


def test_changed_preferences_reassign_idle_work_and_stop_running_browser(store):
    configured(store, route="browser")
    first = queued(store)
    second = queued(store, 348)
    lease = worker.next_browser(store, "tester")
    assert lease["subject"] == first
    preferences = config.candidate_settings(store)["preferences"]
    config.save_preferences(
        store, config.Preferences(**{**preferences, "dot_hosts": ["boards.example"]})
    )
    assert not graph.get_work(store)
    enable(store)
    assert worker.next_browser(store, "tester") is None
    assert [item["subject"] for item in graph.get_work(store)] == [second]
    with pytest.raises(Problem):
        apps.get_candidate_context(store, first, lease["token"], [knowledge.Field(prompt="Full name")])
    apps.retry_application(store, first, True)
    assert apps.claim_application(store, first, "dot")["subject"] == first
    with store.tx(write=False) as db:
        assert jobs.application(db, first)["strategy"] == "dot"


@pytest.mark.parametrize(("day", "hours"), [("2026-03-08", 23), ("2026-11-01", 25)])
def test_limits_and_reports_share_daylight_saving_boundaries(store, day, hours):
    scheduler.save_schedules(store, scheduler.Schedules(timezone="America/New_York"))
    with store.tx(write=False) as db:
        window = scheduler.period(db, at=datetime.fromisoformat(day).replace(hour=18, tzinfo=UTC))
    assert window["date"] == day
    assert window["end"] - window["begin"] == hours * 3600


@pytest.mark.parametrize("dispatched", [True, False])
def test_disproving_a_cancelled_application_does_not_restart_it(store, dispatched):
    configured(store)
    job_id = queued(store)
    token, attempt = reserve(store, job_id)
    if dispatched:
        apps.begin_dispatch(store, job_id, token, attempt)
    with store.tx(write=False) as db:
        run = db.execute("SELECT run_id FROM nodes WHERE subject=?", (job_id,)).fetchone()[0]
    graph.control_run(store, run, "cancel")
    assert (
        apps.resolve_submission(store, job_id, "not_submitted", "Nondelivery proven by employer", True)[
            "stage"
        ]
        == "skipped"
    )
    assert not graph.get_work(store)
    with store.tx(write=False) as db:
        assert jobs.application(db, job_id)["stopped"]
        assert db.execute("SELECT state FROM nodes WHERE run_id=?", (run,)).fetchone()[0] == "cancelled"


@pytest.mark.parametrize(
    "requirement",
    [
        "Candidates must have the legal right to work in the United States.",
        "You must have a valid work permit.",
        "Valid work authorization required.",
        "Must be eligible to work in the US.",
        "Candidates require the right to work in the US.",
        "This position requires a valid security clearance.",
    ],
)
def test_explicit_eligibility_requirements_cannot_be_dropped(requirement):
    result = grade(
        posting(description="Build software. " + requirement),
        {"authorized": False, "clearance": "none", "country": "US"},
        {"roles": ["Systems Engineer"]},
    )
    assert result["decision"] != "eligible"
