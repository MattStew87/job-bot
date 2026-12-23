import pytest
from factory import configured, posting, queued
from test_discovery import drain, source_setup

from jobbot import applications as apps
from jobbot import dashboard, discovery, graph, jobs, knowledge, scheduler
from jobbot.db import Store


def test_blocked_destinations_do_not_hide_available_dot_work(store):
    configured(store, daily_target=60)
    for number in range(100, 150):
        queued(store, number, url=f"https://unapproved.example/jobs/{number}")
    allowed = queued(store)
    assert [task["subject"] for task in graph.get_work(store)] == [allowed]
    assert apps.claim_application(store, allowed, "worker")["subject"] == allowed


def test_employer_cap_is_checked_before_advertising_dot_work(store):
    configured(store, employer_daily_limit=1)
    prior = queued(store)
    apps.resolve_submission(store, prior, "confirmed", "Employer receipt number 103", True)
    queued(store, 348)
    allowed = queued(store, 349, company="Other Works")
    assert [task["subject"] for task in graph.get_work(store)] == [allowed]


def disprove_manual_attempt(store, job_id):
    apps.resolve_submission(store, job_id, "uncertain", "Portal froze after the click", True)
    assert not any(t["subject"] == job_id and t["step"] == "apply" for t in graph.get_work(store))
    apps.resolve_submission(store, job_id, "not_submitted", "Employer confirms no submission", True)


def test_disproval_restores_questions_and_allows_corrected_answer_on_resume(store):
    configured(store)
    job_id = queued(store)
    token = apps.claim_application(store, job_id, "worker")["token"]
    fields = [knowledge.Field(prompt="Email", field="email")]
    apps.get_candidate_context(store, job_id, token, fields)
    apps.record_application_progress(store, job_id, token, "questions")
    disprove_manual_attempt(store, job_id)
    store = Store(store.root)
    assert dashboard.get_daily_summary(store)["waiting"]["questions"] == 1
    question = knowledge.needs_answer(store)[0]
    fact = knowledge.answer_question(store, question["id"], "original@example.test")
    knowledge.correct_answer(store, fact["answer_id"], "updated@example.test")
    token = apps.claim_application(store, job_id, "worker")["token"]
    assert (
        apps.get_candidate_context(store, job_id, token, fields)[0]["answer"] == "updated@example.test"
    )


def test_disproval_preserves_a_releasable_referral_hold(store):
    configured(store, referral_companies=["Example Works"])
    job_id = queued(store)
    disprove_manual_attempt(store, job_id)
    store = Store(store.root)
    assert dashboard.get_daily_summary(store)["waiting"]["holds"] == 1
    jobs.release_hold(store, job_id)
    assert apps.claim_application(store, job_id, "worker")["subject"] == job_id


@pytest.mark.parametrize("required_years, expected", [(3, "ready"), (20, "unsuitable")])
def test_early_supplement_cannot_freeze_employer_grade_or_route(store, required_years, expected):
    source_setup(store, "Science", daily_target=1)
    scheduler.save_schedules(store, scheduler.Schedules(platforms=["linkedin"]))
    run = discovery.start_daily_search(store)["id"]
    task = graph.claim_task(store, graph.get_work(store)[0]["id"], "worker")
    job_id = discovery.add_supplement(store, task["id"], task["token"], [posting()])["jobs"][0]
    drain(store, lambda _: [posting(required_years=required_years)])
    result = discovery.get_search_results(store, run)
    assert result["counts"] == {expected: 1}
    assert result["qualified"] == int(expected == "ready")
    assert apps.inspect_application(store, job_id)["stage"] == (
        "ready" if expected == "ready" else "review"
    )


def test_early_supplements_survive_replacement_and_share_the_daily_target(store):
    source_setup(store, "Science", daily_target=1)
    scheduler.save_schedules(store, scheduler.Schedules(platforms=["linkedin"]))
    run = discovery.start_daily_search(store)["id"]
    task = graph.claim_task(store, graph.get_work(store)[0]["id"], "worker")
    discovery.add_supplement(store, task["id"], task["token"], [posting(), posting(348)])
    drain(store, lambda _: [posting(required_years=20), posting(349)])
    result = discovery.get_search_results(store, run)
    assert result["counts"] == {"unsuitable": 1, "ready": 1, "outside_target": 1}
    assert result["qualified"] == 1
    assert result["duplicates"] == 1
    assert len(result["jobs"]) == 3
