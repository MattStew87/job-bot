from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from factory import configured, enable, posting, queued

from jobbot import applications as apps
from jobbot import config, graph, jobs, knowledge
from jobbot.db import Problem, Store, one
from jobbot.knowledge import Field


def claim(store, job_id):
    return apps.claim_application(store, job_id, "worker")["token"]


def form(store, job_id, token):
    return apps.get_candidate_context(store, job_id, token, [Field(prompt="Full name", field="name")])


def reserve(store, job_id, token):
    form(store, job_id, token)
    return apps.reserve_submission(store, job_id, token, posting()["url"], ["name"], True)["attempt_id"]


def test_default_off_and_claim_excludes_stopped_and_duplicate_work(store):
    configured(store, active=False)
    job_id = queued(store)
    assert graph.get_work(store) == []
    with pytest.raises(Problem):
        claim(store, job_id)
    enable(store)

    def compete(_):
        try:
            return claim(store, job_id)
        except Problem:
            return None

    with ThreadPoolExecutor(8) as pool:
        tokens = [t for t in pool.map(compete, range(8)) if t]
    assert len(tokens) == 1
    jobs.skip_job(store, job_id)
    with pytest.raises(Problem):
        form(store, job_id, tokens[0])
    with pytest.raises(Problem):
        apps.retry_application(store, job_id, True)
    result = jobs.import_job(store, posting(url=posting()["url"] + "?utm_source=elsewhere"))
    assert result["job_id"] == job_id and not result["created"]


def test_uncertain_attempt_survives_post_click_verification_and_restart(store):
    configured(store)
    job_id = queued(store)
    token = claim(store, job_id)
    attempt = reserve(store, job_id, token)
    with pytest.raises(Problem):
        reserve(store, job_id, token)
    apps.begin_dispatch(store, job_id, token, attempt)
    apps.record_submission_evidence(store, attempt, "verification")
    store = Store(store.root)
    with pytest.raises(Problem):
        apps.begin_dispatch(store, job_id, token, attempt)
    with pytest.raises(Problem):
        claim(store, job_id)
    with pytest.raises(Problem):
        apps.retry_application(store, job_id, True)
    assert apps.inspect_application(store, job_id)["stage"] == "awaiting_confirmation"
    apps.resolve_submission(store, job_id, "confirmed", "Verified employer receipt #B42", True)
    assert apps.inspect_application(store, job_id)["stage"] == "applied"
    with pytest.raises(Problem):
        apps.resolve_submission(store, job_id, "not_submitted", "This cannot undo a receipt", True)


def test_reservation_rechecks_permissions_evidence_and_caps(store):
    configured(store, employer_daily_limit=1)
    a, b = queued(store), queued(store, 348)
    first, second = claim(store, a), claim(store, b)
    knowledge.add_fact(store, "Full name", "Approved Alias")
    attempt = reserve(store, a, first)
    form(store, b, second)
    with pytest.raises(Problem):
        apps.reserve_submission(store, b, second, posting(348)["url"], ["name"], True)
    fact = knowledge.saved_answers(store)[0]
    knowledge.correct_answer(store, fact["id"], "Updated Alias")
    with pytest.raises(Problem):
        apps.begin_dispatch(store, a, first, attempt)
    apps.resolve_submission(store, a, "not_submitted", "Previous browser stopped before dispatch", True)
    new = claim(store, a)
    assert form(store, a, new)[0]["answer"] == "Updated Alias"
    attempt = reserve(store, a, new)
    config.save_profile(store, config.Profile(name="New Name"))
    with pytest.raises(Problem):
        apps.begin_dispatch(store, a, new, attempt)
    with store.tx(write=False) as db:
        assert jobs.outstanding(db, a)["state"] == "reserved"


def test_recovery_handoff_has_bound_and_expired_browser_needs_owner(store):
    configured(store, route="browser")
    job_id = queued(store)
    with pytest.raises(Problem):
        claim(store, job_id)
    with store.tx() as db:
        lease = apps.take(db, job_id, "browser", "local")
    apps.record_application_progress(store, job_id, lease["token"], "technical", "Layout changed")
    token = claim(store, job_id)
    with store.tx() as db:
        db.execute("UPDATE nodes SET expires=0 WHERE token=?", (token,))
        graph.expire(db)
    with pytest.raises(Problem):
        claim(store, job_id)
    with pytest.raises(Problem):
        apps.retry_application(store, job_id, False)
    apps.retry_application(store, job_id, True)
    for _ in range(2):
        token = claim(store, job_id)
        apps.record_application_progress(
            store, job_id, token, "technical", "Unable to confirm the current posting identity"
        )
    assert not graph.get_work(store)
    assert apps.inspect_application(store, job_id)["blocker"]
    with pytest.raises(Problem):
        form(store, job_id, lease["token"])


def test_equivalent_questions_resume_together_and_distinct_commitments_stay_separate(store):
    configured(store)
    ids = [queued(store, n) for n in (347, 348)]
    for job in ids:
        token = claim(store, job)
        fields = [
            Field(prompt="Email", field="email"),
            Field(
                prompt="Yes", description="I agree to weekend work", kind="radio", options=["Yes", "No"]
            ),
            Field(prompt="I agree to weekend work", kind="radio", options=["Yes", "No"]),
            Field(prompt="Full name", field="name"),
        ]
        answers = apps.get_candidate_context(store, job, token, fields)
        assert answers[-1]["answer"] == "Test Candidate"
        assert sum(bool(x.get("needs_answer")) for x in answers) == 3
        with pytest.raises(Problem):
            apps.reserve_submission(store, job, token, posting()["url"], ["name"], True)
        apps.record_application_progress(store, job, token, "questions")
    pending = knowledge.needs_answer(store)
    assert sorted(len(q["jobs"]) for q in pending) == [1, 1, 2]
    common = next(q for q in pending if q["scope"] == "global")
    specific = [q for q in pending if q["scope"] == "job"]
    with pytest.raises(Problem):
        knowledge.answer_question(store, specific[0]["id"], "Yes", True, [q["id"] for q in specific])
    knowledge.answer_question(
        store, common["id"], "candidate@example.invalid", True, [q["id"] for q in common["jobs"]]
    )
    assert not graph.get_work(store)
    fact = knowledge.answer_question(store, specific[0]["id"], "Yes")
    with pytest.raises(Problem):
        knowledge.correct_answer(store, fact["answer_id"], "maybe")
    assert len(knowledge.needs_answer(store)) == 1
    assert len(graph.get_work(store)) == 1
    job = specific[0]["jobs"][0]["job_id"]
    token = claim(store, job)
    response = apps.get_candidate_context(
        store,
        job,
        token,
        [
            Field(
                prompt="Yes",
                description="I agree to weekend work",
                kind="radio",
                options=["Yes", "No"],
                citation="bad-citation",
            )
        ],
    )
    assert response[0]["evidence"] == "answer:" + fact["answer_id"]
    with pytest.raises(Problem):
        apps.get_candidate_context(store, job, token, [Field(prompt="SMS verification code")])
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM questions")[0] == 4


def test_referral_hold_requires_release_and_manual_saic_cannot_be_queued(store):
    configured(store, referral_companies=["Example Works"])
    job = queued(store)
    with pytest.raises(Problem):
        claim(store, job)
    jobs.release_hold(store, job)
    assert claim(store, job)
    manual = jobs.import_job(store, posting(999, company="SAIC"))
    with pytest.raises(Problem):
        jobs.prepare_application(store, manual["job_id"])


def test_approved_document_only_during_live_claim_and_separate_tenure(store):
    configured(store)
    config.save_profile(
        store,
        config.Profile(
            name="Test",
            years_coding=8,
            years_professional=4,
            tool_years={"Python": 5},
            professional_tool_years={"Python": 1},
            authorized=True,
        ),
    )
    enable(store)
    job = queued(store)
    token = claim(store, job)
    uploaded = Path(apps.stage_resume(store, job, token)["file"])
    apps.clean_uploads(store)
    assert uploaded.read_bytes().startswith(b"%PDF-") and store.root in uploaded.parents
    prompts = [
        "Years of coding experience",
        "Years of professional experience",
        "How many years of experience do you have with Python?",
        "Years of professional experience in Python",
        "Years of production experience in Python",
        "Years of production experience in SQL",
        "Are you legally authorized to work in the United States?",
    ]
    answers = apps.get_candidate_context(store, job, token, [Field(prompt=p) for p in prompts])
    assert [r.get("answer") for r in answers] == ["8", "4", "5", "1", None, None, None]
    apps.record_application_progress(store, job, token, "questions")
    apps.clean_uploads(store)
    assert not uploaded.exists()
    with pytest.raises(Problem):
        apps.stage_resume(store, job, token)


def test_reuse_of_authorization_requires_explicit_exact_standing_scope(store):
    configured(store)
    config.save_profile(store, config.Profile(name="Test", authorized=True, reuse_work_status=True))
    enable(store)
    job = queued(store)
    token = claim(store, job)
    question = "Are you legally authorized to work in the United States?"
    results = apps.get_candidate_context(
        store,
        job,
        token,
        [
            Field(prompt=question, kind="radio", options=["Yes", "No"]),
            Field(
                prompt=question,
                kind="radio",
                options=["Yes", "No"],
                description="Without any future sponsorship",
            ),
        ],
    )
    assert results[0]["answer"] == "Yes" and results[1]["needs_answer"]


def test_employer_closure_between_reservation_and_dispatch_stops_the_claim(store):
    configured(store)
    job = queued(store)
    token = claim(store, job)
    attempt = reserve(store, job, token)
    with store.tx() as db:
        jobs.record_job(db, posting(closed=True), trusted=True)
    with pytest.raises(Problem):
        apps.begin_dispatch(store, job, token, attempt)
    apps.resolve_submission(store, job, "not_submitted", "Native form never dispatched", True)
    assert apps.inspect_application(store, job)["stage"] == "closed"
    assert not graph.get_work(store)
