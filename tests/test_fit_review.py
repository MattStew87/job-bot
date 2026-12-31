import pytest
from test_shortlist import ranked

from jobbot import applications, dashboard, discovery, jobs, knowledge, shortlist
from jobbot.commands import dispatch
from jobbot.db import Problem, one, save_setting, setting


def warning(store, **fields):
    job, run = ranked(store, active=True, **fields)
    with store.tx() as db:
        rank = setting(db, "rank:" + job)
        rank.update(essential_gap=True, gaps=["Backend tenure is unclear"], score=44)
        save_setting(db, "rank:" + job, rank)
        save_setting(db, "automatic_applications", True)
        jobs.refresh_grade(db, job)
    return job, run


def payload(store, job):
    detail = dashboard.application_detail(store, job)
    return dict(job_id=job, revision=detail["review"]["revision"], destination="boards.example")


def test_continue_is_an_owner_decision_without_claiming_experience(store):
    job, _ = warning(store)
    args = payload(store, job)
    with store.tx() as db:
        shortlist.queue_automatic(db)
        assert jobs.application(db, job)["stage"] == "review"
    with pytest.raises(Problem, match="restricted"):
        dispatch(store, "continue_with_warning", args)
    assert dashboard.application_detail(store, job)["grade"]["fit_warning"]
    result = dispatch(store, "continue_with_warning", args, owner=True)
    assert result["stage"] == "ready"
    info = dashboard.application_detail(store, job)
    assert not info["review"]["evidence"] and not info["review"]["clarifications"]
    assert not knowledge.saved_answers(store)
    assert info["grade"]["score"] == 44
    applications.claim_application(store, job, "test")
    shortlist.revoke_shortlist(store, [job])
    with store.tx(write=False) as db:
        assert not shortlist.authorized(db, job)
    (item,) = shortlist.get_shortlist(store)["jobs"]
    assert not item["approved"] and not item["automatic"]
    shortlist.approve_shortlist(store, {job: item["revision"]})
    with store.tx(write=False) as db:
        assert shortlist.authorized(db, job)


def test_real_application_questions_still_stop_after_a_fit_warning(store):
    job, _ = warning(store)
    shortlist.continue_with_warning(store, **payload(store, job))
    token = applications.claim_application(store, job, "test")["token"]
    question = knowledge.Field(prompt="Email address", field="email")
    (answer,) = applications.get_candidate_context(store, job, token, [question])
    assert answer["needs_answer"]
    applications.record_application_progress(store, job, token, "questions")
    assert dashboard.application_detail(store, job)["application"]["stage"] == "needs_answer"


@pytest.mark.parametrize("policy", ["review", "excluded"])
def test_owner_must_decide_preference_but_cannot_override_exclusion(store, policy):
    job, _ = warning(store)
    with store.tx() as db:
        rank = setting(db, "rank:" + job)
        rank.update(policy=policy, reason="Includes customer advisory duties.")
        save_setting(db, "rank:" + job, rank)
        jobs.refresh_grade(db, job)
        shortlist.queue_automatic(db)
        assert jobs.application(db, job)["stage"] == "review"
    args = payload(store, job)
    with pytest.raises(Problem):
        shortlist.continue_with_warning(store, **args)
    if policy == "review":
        assert dashboard.application_detail(store, job)["grade"]["preference_review"]
        assert shortlist.continue_with_warning(store, **args, accept_preference=True)["stage"] == "ready"
    else:
        with pytest.raises(Problem):
            shortlist.continue_with_warning(store, **args, accept_preference=True)


@pytest.mark.parametrize(
    "block", ["changed", "policy", "hold", "site", "manual", "paused", "approval", "form"]
)
def test_warning_cannot_bypass_other_checks(store, block):
    job, run = warning(
        store, **({"description": "German fluency is mandatory."} if block == "form" else {})
    )
    args = payload(store, job)
    with store.tx() as db:
        rank = setting(db, "rank:" + job)
        if block in {"changed", "policy"}:
            rank.update({"score": 62} if block == "changed" else {"policy": "review"})
            save_setting(db, "rank:" + job, rank)
        if block == "hold":
            db.execute("UPDATE applications SET hold='Wait' WHERE job_id=?", (job,))
        if block == "manual":
            db.execute("UPDATE jobs SET data=json_set(data,'$.manual',json('true'))")
        if block == "site":
            args["destination"] = "wrong.test"
        if block == "paused":
            db.execute("UPDATE runs SET control='paused' WHERE id=?", (run,))
        if block == "approval":
            save_setting(db, "permissions", {})
    if block in {"manual", "policy"}:
        args = payload(store, job)
    with pytest.raises(Problem):
        dispatch(store, "continue_with_warning", args, owner=True)
    with store.tx(write=False) as db:
        assert not setting(db, "shortlist_approval:" + job)
        assert jobs.application(db, job)["stage"] == "review"


def test_stale_review_reassessed_once_before_asking_owner(store):
    job, _ = warning(store)
    with store.tx() as db:
        save_setting(db, "career_rules", {"updated": True})
        discovery.refresh_reviews(db)
        discovery.refresh_reviews(db)
        assert one(db, "SELECT count(*) FROM nodes WHERE step='rank_opening'")[0] == 1
    assert dashboard.list_applications(store, view="clarify")["total"] == 0
    assert dashboard.get_daily_summary(store)["waiting"]["clarify"] == 0


@pytest.mark.parametrize("direct", [True, False])
def test_trust_must_be_explicit_before_continuing(store, direct):
    job, _ = warning(store)
    with store.tx() as db:
        if direct:
            db.execute("UPDATE jobs SET data=json_set(data,'$.trusted_source',json('false'))")
        else:
            db.execute("UPDATE applications SET review_required=1")
    args = payload(store, job)
    with pytest.raises(Problem, match="trust"):
        dispatch(store, "continue_with_warning", args, owner=True)
    result = dispatch(store, "continue_with_warning", {**args, "trust_opening": True}, owner=True)
    assert result["stage"] == "ready"


def test_local_exception_matches_exact_city_in_choice_but_not_different_state(store):
    from factory import posting
    from test_guided_ranking import setup

    setup(store)
    with store.tx() as db:
        for place, expected in [
            ("Sample City or Other City", "eligible"),
            ("Sample City, AA", "unsuitable"),
            ("New Sample City", "unsuitable"),
        ]:
            item = posting(
                location=place, description="Build tools. Must work in the office three days per week."
            )
            assert jobs.assess(db, item, frozenset())["decision"] == expected


def test_missing_assessment_scheduled_on_active_guided_review(store):
    job, _ = warning(store, required_skills=["Rust"])
    with store.tx() as db:
        db.execute("DELETE FROM settings WHERE name=?", ("rank:" + job,))
        discovery.refresh_reviews(db)
        assert one(db, "SELECT 1 FROM nodes WHERE step='rank_opening'")
    assert dashboard.application_detail(store, job)["grade"]["assessment_pending"]


@pytest.mark.parametrize(
    "state", ["stale", "missing", "paused", "skipped", "unchanged", "pending", "lost_pending"]
)
def test_active_eligible_openings_get_fresh_scoring_without_reopening_closed_or_paused_work(
    store, state
):
    job, run = ranked(store, active=True)
    with store.tx() as db:
        assert one(db, "SELECT decision FROM jobs WHERE id=?", (job,))[0] == "eligible"
        if state != "unchanged":
            save_setting(db, "career_rules", {"updated": True})
        if state in {"missing", "lost_pending"}:
            db.execute("DELETE FROM settings WHERE name=?", ("rank:" + job,))
        if state == "lost_pending":
            db.execute(
                "INSERT INTO search_hits SELECT ?,id,'review',score,decision,grade,'site',0 FROM jobs WHERE id=?",
                (run, job),
            )
        if state == "paused":
            save_setting(db, "usage_pause:" + run, {"run_id": run, "reason": "Paused"})
        if state == "skipped":
            db.execute("UPDATE applications SET stage='skipped',stopped=1 WHERE job_id=?", (job,))
        if state in {"pending", "lost_pending"}:
            db.execute(
                """UPDATE runs SET result='{"status":"waiting"}',control='active' WHERE id=?""", (run,)
            )
        discovery.refresh_reviews(db)
        discovery.refresh_reviews(db)
        assert one(db, "SELECT count(*) FROM nodes WHERE step='rank_opening'")[0] == int(
            state in {"stale", "missing"}
        )


@pytest.mark.parametrize(
    "stage", ["interview", "closed", "rejected", "awaiting_confirmation", "applied", "offer", "skipped"]
)
def test_one_click_skip_cannot_overwrite_a_concurrent_decision(store, stage):
    job, _ = ranked(store)
    with store.tx() as db:
        db.execute("UPDATE applications SET stage=?,stopped=1 WHERE job_id=?", (stage, job))
    with pytest.raises(Problem, match="no longer open"):
        jobs.skip_job(store, job)
    with store.tx(write=False) as db:
        assert jobs.application(db, job)["stage"] == stage
        assert not one(db, "SELECT 1 FROM events WHERE kind='job_skipped'")


def test_skip_binds_to_the_opening_displayed_by_the_dashboard(store):
    job, _ = ranked(store)
    old = payload(store, job)["revision"]
    with store.tx() as db:
        save_setting(db, "career_rules", {"updated": True})
        db.execute("UPDATE applications SET review_required=1-review_required WHERE job_id=?", (job,))
    with pytest.raises(Problem, match="changed"):
        jobs.skip_job(store, job, revision=old)
    current = payload(store, job)["revision"]
    assert dispatch(store, "skip_job", dict(job_id=job, revision=current), owner=True)["skipped"]
