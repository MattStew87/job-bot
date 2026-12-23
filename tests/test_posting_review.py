import json

import pytest
from factory import configured, posting

from jobbot import applications, config, dashboard, graph, jobs, knowledge
from jobbot.commands import dispatch, schemas
from jobbot.db import Problem, Store, one


def detail(store, job_id):
    return dashboard.application_detail(store, job_id)


def new(store, number=347, **values):
    return jobs.import_job(store, posting(number, **values))["job_id"]


def decision(
    store, job_id, question=None, note="I hold the required credential.", view=None, owner=True
):
    item = view or detail(store, job_id)
    if question is None:
        [question] = item["grade"]["confirmable"]
    payload = dict(job_id=job_id, revision=item["review"]["revision"], question=question, note=note)
    return dispatch(store, "set_requirement_evidence", payload, owner=owner)


DEGREE = "A degree in applied mathematics is required."
LANGUAGE = "German fluency is mandatory."
SCHEDULE = "Must be available on Sundays for maintenance."


@pytest.mark.parametrize(
    "requirement", [DEGREE, LANGUAGE, SCHEDULE, "Applicants must attach two writing samples."]
)
def test_owner_can_confirm_specific_missing_evidence_without_creating_form_answers(store, requirement):
    configured(store)
    job = new(store, description=requirement)
    first = detail(store, job)
    assert first["grade"]["decision"] == "clarify"
    [q] = first["grade"]["confirmable"]
    assert q in first["grade"]["questions"]
    assert "set_requirement_evidence" not in schemas()
    with pytest.raises(Problem, match="restricted"):
        decision(store, job, owner=False)
    for invalid in ["   ", "verification code supplied", "x" * 1501]:
        with pytest.raises(Problem):
            decision(store, job, note=invalid)
    note = "Private synthetic qualification evidence."
    decision(store, job, note=note)
    store = Store(store.root)
    current = detail(store, job)
    assert current["grade"]["decision"] == "eligible"
    assert current["grade"]["questions"] == []
    assert current["review"]["evidence"] == {q: note}
    assert current["application"]["stage"] == "review"
    assert not knowledge.saved_answers(store)
    with pytest.raises(Problem, match="changed"):
        decision(store, job, view=first)
    with pytest.raises(Problem):
        decision(store, job, question="Can I ignore work authorization?")
    assert jobs.reassess_job(store, job)["decision"] == "eligible"
    assert jobs.prepare_application(store, job)["stage"] == "ready"
    assert graph.get_work(store)[0]["subject"] == job
    claim = applications.claim_application(store, job, "researcher")
    assert note not in json.dumps(claim)
    unanswered = applications.get_candidate_context(
        store,
        job,
        claim["token"],
        [knowledge.Field(prompt="State the exact degree and graduation date.", field="degree")],
    )
    assert unanswered[0]["needs_answer"]
    assert note not in json.dumps(unanswered)


def test_cannot_waive_a_hard_filter_or_employer_eligibility(store):
    configured(store)
    job = new(store, description=DEGREE + " " + LANGUAGE, required_years=15)
    assert detail(store, job)["grade"]["decision"] == "unsuitable"
    with pytest.raises(Problem):
        decision(store, job, question="I want to continue anyway")
    with pytest.raises(Problem):
        jobs.prepare_application(store, job)
    missing = new(store, 348, description="")
    [question] = detail(store, missing)["grade"]["questions"]
    with pytest.raises(Problem):
        decision(store, missing, question=question)
    job = new(store, 349, description=DEGREE + " " + LANGUAGE, required_skills=["Rust"])
    grade = detail(store, job)["grade"]
    assert len(grade["confirmable"]) == 2
    for q in grade["confirmable"]:
        decision(store, job, q)
    result = jobs.reassess_job(store, job)
    assert result["decision"] == "clarify" and "rust" in str(result["questions"]).lower()
    with pytest.raises(Problem):
        jobs.prepare_application(store, job)


def test_evidence_bound_to_opening_text_and_policy_at_claim_and_dispatch(store):
    configured(store)
    job = new(store, description=DEGREE)
    other = new(store, 348, description=DEGREE)
    decision(store, job)
    assert detail(store, other)["grade"]["decision"] == "clarify"
    jobs.prepare_application(store, job)
    claim = applications.claim_application(store, job, "researcher")
    with store.tx() as db:
        jobs.record_job(db, posting(description=DEGREE + " " + SCHEDULE), trusted=True)
    assert not detail(store, job)["review"]["evidence"]
    with pytest.raises(Problem):
        applications.reserve_submission(store, job, claim["token"], posting()["url"], ["name"], True)
    decision(store, other)
    config.save_profile(store, config.Profile(name="New synthetic candidate"))
    assert jobs.reassess_job(store, other)["decision"] == "clarify"
    assert not detail(store, other)["review"]["evidence"]


def test_withdrawing_evidence_on_queued_application_stops_work(store):
    configured(store)
    job = new(store, description=LANGUAGE)
    [question] = detail(store, job)["grade"]["confirmable"]
    decision(store, job, question)
    jobs.prepare_application(store, job)
    decision(store, job, question, note=None)
    assert not graph.get_work(store)
    assert detail(store, job)["application"]["stage"] == "review"
    with pytest.raises(Problem):
        applications.claim_application(store, job, "researcher")
    decision(store, job, question)
    assert not graph.get_work(store)
    jobs.prepare_application(store, job)
    assert len(graph.get_work(store)) == 1
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM nodes WHERE subject=?", (job,))[0] == 1


def correct(store, job, *, snapshot=None, owner=True, distinct=False, stopped=False, **changes):
    item = snapshot or detail(store, job)
    return dispatch(
        store,
        "correct_posting",
        {
            "job_id": job,
            "revision": item["review"]["revision"],
            "changes": changes,
            "same_opening": True,
            "distinct_opening": distinct,
            "previous_browser_stopped": stopped,
        },
        owner=owner,
    )


def test_owner_repairs_same_opening_keeps_aliases_and_requires_fresh_trust(store):
    configured(store)
    job = new(store, description="")
    before = detail(store, job)
    target = "https://boards.example/jobs/347/apply"
    repair = {
        "url": "https://boards.example/positions/347",
        "apply_url": target,
        "description": posting()["description"],
        "location": "Example City",
    }
    with pytest.raises(Problem, match="restricted"):
        correct(store, job, owner=False, **repair)
    assert "correct_posting" not in schemas()
    correct(store, job, **repair)
    with pytest.raises(Problem, match="changed"):
        correct(store, job, snapshot=before, description="Other")
    current = detail(store, job)
    assert current["application"]["stage"] == "review"
    assert current["grade"]["decision"] == "eligible"
    assert not current["posting"]["trusted_source"]
    assert current["review"]["changes"][0]["fields"] == sorted(repair)
    for url in [posting()["url"], target, repair["url"]]:
        assert jobs.import_job(store, posting(url=url, requisition=""))["job_id"] == job
    assert not graph.get_work(store)
    jobs.prepare_application(store, job)
    lease = applications.claim_application(store, job, "browser")
    assert lease["job"]["apply_url"] == target
    with pytest.raises(Problem):
        correct(store, job, stopped=True, description="Other")
    applications.record_application_progress(
        store, job, lease["token"], "technical", "Destination changed"
    )
    correct(store, job, apply_url="https://boards.example/apply/347")
    assert not graph.get_work(store)
    assert detail(store, job)["application"]["stage"] == "review"
    with pytest.raises(Problem):
        applications.record_application_progress(store, job, lease["token"], "release")
    jobs.prepare_application(store, job)
    assert len(graph.get_work(store)) == 1


def test_route_correction_preserves_a_networking_hold_and_paused_run(store):
    configured(store, referral_companies=["Example Works"])
    job = new(store)
    assert jobs.prepare_application(store, job)["stage"] == "held"
    [run] = [r for r in graph.workflow_status(store) if r["kind"] == "application"]
    graph.control_run(store, run["id"], "pause")
    correct(store, job, apply_url=posting()["url"] + "/apply")
    assert detail(store, job)["application"]["stage"] == "held"
    jobs.release_hold(store, job)
    assert detail(store, job)["application"]["stage"] == "review"
    jobs.prepare_application(store, job)
    assert not any(x["step"] == "apply" for x in graph.get_work(store))
    graph.control_run(store, run["id"], "resume")
    assert any(x["step"] == "apply" for x in graph.get_work(store))


def test_cross_posting_edits_and_attempts_are_rejected_without_partial_changes(store):
    configured(store)
    job = new(store)
    new(store, 348)
    before = detail(store, job)["review"]
    for patch in [
        {"url": posting(348)["url"]},
        {"apply_url": posting(348)["url"]},
        {"apply_url": "https://boards.example/jobs"},
        {"manual": False},
        {"trusted_source": True},
        {"requisition": "348"},
        {"company": "Other"},
        {"expires": "yesterday"},
        {"expires": "2001-04-15"},
        {"url": "https://boards.example/jobs/123?password=foo"},
        {"title": "New title"},
        {"salary_min": 200000, "salary_max": 100000},
    ]:
        with pytest.raises(ValueError):
            correct(store, job, **patch)
    assert detail(store, job)["review"] == before
    jobs.prepare_application(store, job)
    lease = applications.claim_application(store, job, "browser")
    applications.record_application_progress(store, job, lease["token"], "prior_application")
    with pytest.raises(Problem):
        correct(store, job, stopped=True, apply_url=posting()["url"] + "/apply")
    skipped = new(store, 349)
    jobs.skip_job(store, skipped)
    with pytest.raises(Problem):
        correct(store, skipped, description="A different role.")


def test_owner_can_distinguish_a_similar_posting_without_merging_the_other_history(store):
    configured(store)
    copy = "Build systems for scientific simulations across multiple locations. Design and test calculation pipelines. "
    original = new(store, description=copy + "Post 1", requisition="")
    similar = new(store, 348, description=copy + "Post 2", requisition="")
    assert original != similar and detail(store, similar)["posting"]["possible_repost"]
    correct(store, similar, location="Remote")
    assert detail(store, similar)["grade"]["decision"] == "insufficient"
    correct(store, similar, distinct=True, requisition="R348")
    assert detail(store, similar)["grade"]["decision"] == "eligible"
    assert detail(store, original)["posting"]["description"] == copy + "Post 1"


def test_new_terms_retire_old_confirmations_and_previous_urls_cannot_overwrite_owner_repair(store):
    configured(store)
    job = new(store, description=DEGREE)
    decision(store, job)
    correct(store, job, description=DEGREE + " " + SCHEDULE)
    assert not detail(store, job)["review"]["evidence"]
    with store.tx() as db:
        jobs.record_job(db, posting(description=DEGREE), trusted=True)
    assert detail(store, job)["posting"]["description"] == DEGREE + " " + SCHEDULE
    assert detail(store, job)["grade"]["decision"] == "clarify"


def test_live_queue_blockers_explain_missing_work_and_clear_with_the_cause(store):
    from factory import enable, queued

    configured(store, active=False)
    good = queued(store)
    other = queued(store, 348, url="https://other.example/jobs/348")
    before = dashboard.list_applications(store, view="setup")
    assert before["total"] == 2
    assert "permission" in detail(store, good)["queue_issue"].lower()
    enable(store)
    broken = dashboard.list_applications(store, view="setup")
    [item] = broken["items"]
    assert broken["total"] == 1
    assert item["job_id"] == other and "destination" in item["queue_issue"]
    assert item["queue_issue"] == detail(store, other)["queue_issue"]
    assert not detail(store, good)["queue_issue"]
    assert graph.get_work(store)[0]["subject"] == good
    prefs = config.candidate_settings(store)["preferences"]
    config.save_preferences(
        store,
        config.Preferences(**{**prefs, "approved_hosts": prefs["approved_hosts"] + ["other.example"]}),
    )
    enable(store)
    assert dashboard.list_applications(store, view="setup")["total"] == 0
    assert len(graph.get_work(store)) == 2


def test_owner_reviews_changed_terms_after_a_blocked_claim_and_must_verify_the_previous_browser(store):
    from factory import queued

    configured(store)
    job = queued(store)
    lease = applications.claim_application(store, job, "review")
    with store.tx() as db:
        jobs.record_job(db, posting(description=DEGREE), trusted=True)
    item = detail(store, job)
    assert item["review"]["check_browser"] and item["review"]["editable"]
    with pytest.raises(Problem, match="browser"):
        correct(store, job, description=LANGUAGE)
    correct(store, job, description=LANGUAGE, stopped=True)
    decision(store, job, note="I speak the required language fluently.")
    with pytest.raises(Problem, match="changed"):
        jobs.prepare_application(store, job, revision=item["review"]["revision"])
    jobs.prepare_application(store, job, revision=detail(store, job)["review"]["revision"])
    with pytest.raises(Problem):
        applications.record_application_progress(store, job, lease["token"], "release")
    assert graph.get_work(store)[0]["subject"] == job


def test_stale_reviewer_cannot_change_saved_evidence_after_reservation(store):
    from test_revalidation import reserve

    configured(store)
    job = new(store, description=DEGREE)
    [q] = detail(store, job)["grade"]["confirmable"]
    decision(store, job, q)
    jobs.prepare_application(store, job)
    earlier = detail(store, job)
    token, attempt = reserve(store, job)
    with pytest.raises(Problem):
        decision(store, job, q, view=earlier, note=None)
    assert not detail(store, job)["review"]["editable"]
    with store.tx() as db:
        db.execute("UPDATE requirement_evidence SET retired=1 WHERE job_id=?", (job,))
    with pytest.raises(Problem, match="eligibility"):
        applications.begin_dispatch(store, job, token, attempt)
    assert applications.inspect_application(store, job)["attempt"] == "reserved"


@pytest.mark.parametrize("hold", [False, True])
def test_repaired_opening_returns_to_its_unanswered_questions(store, hold):
    from factory import queued

    configured(store)
    job = queued(store)
    claim = applications.claim_application(store, job, "browser")
    applications.get_candidate_context(
        store, job, claim["token"], [knowledge.Field(prompt="What is your availability?", field="start")]
    )
    applications.record_application_progress(store, job, claim["token"], "verification")
    correct(store, job, stopped=True, apply_url=posting()["url"] + "/apply")
    if hold:
        prefs = config.candidate_settings(store)["preferences"]
        config.save_preferences(
            store, config.Preferences(**{**prefs, "referral_companies": ["Example Works"]})
        )
        from factory import enable

        enable(store)
    result = jobs.prepare_application(store, job)
    if hold:
        assert result["stage"] == "held"
        jobs.release_hold(store, job)
    assert applications.inspect_application(store, job)["stage"] == "needs_answer"
    [q] = knowledge.needs_answer(store)
    assert not [x for x in graph.get_work(store) if x["step"] == "apply"]
    knowledge.answer_question(store, q["id"], "Available in two weeks")
    assert [x["subject"] for x in graph.get_work(store) if x["step"] == "apply"] == [job]


def test_old_browser_confirmation_is_not_valid_for_new_session(store):
    from factory import queued

    configured(store)
    job = queued(store)

    def interrupt():
        claim = applications.claim_application(store, job, "browser")
        applications.record_application_progress(store, job, claim["token"], "verification")

    interrupt()
    old = detail(store, job)
    applications.retry_application(store, job, True)
    interrupt()
    with pytest.raises(Problem, match="changed"):
        correct(store, job, snapshot=old, stopped=True, apply_url=posting()["url"] + "/apply")


def test_feed_replay_after_trust_keeps_a_corrected_link_and_honors_new_requirements(store):
    from factory import queued

    configured(store)
    job = queued(store)
    target = posting()["url"] + "/apply"
    correct(store, job, apply_url=target, description=LANGUAGE)
    decision(store, job)
    jobs.prepare_application(store, job)
    with store.tx() as db:
        jobs.record_job(db, posting(), trusted=True)
    item = detail(store, job)
    assert item["posting"].get("apply_url") == target
    assert item["review"]["evidence"]
    with store.tx() as db:
        jobs.record_job(db, posting(description=DEGREE, required_years=15), trusted=True)
    item = detail(store, job)
    assert item["posting"].get("apply_url") == target
    assert item["grade"]["decision"] == "unsuitable"
    assert not graph.get_work(store)
    with store.tx() as db:
        jobs.record_job(db, posting(closed=True), trusted=True)
    assert applications.inspect_application(store, job)["stage"] == "closed"


def test_queue_reads_reuse_current_assessments_but_claims_recheck_the_opening(store, monkeypatch):
    from factory import enable, queued

    configured(store)
    job = queued(store)
    calls = []
    grade = jobs.grade

    def measure(*args, **kwargs):
        calls.append(args[0]["url"])
        return grade(*args, **kwargs)

    monkeypatch.setattr(jobs, "grade", measure)
    for _ in range(2):
        assert dashboard.overview(store)["work"]["setup"] == 0
        assert len(graph.get_work(store)) == 1
        assert dashboard.list_applications(store, view="setup")["total"] == 0
    assert not calls
    lease = applications.claim_application(store, job, "connected")
    assert len(calls) == 1
    applications.record_application_progress(store, job, lease["token"], "release")
    config.save_profile(store, config.Profile(name="New profile", years_professional=1))
    enable(store)
    graph.get_work(store)
    assert len(calls) > 1
    with store.tx() as db:
        jobs.record_job(db, posting(required_years=2), trusted=True)
    assert dashboard.overview(store)["work"]["setup"] == 1
    assert not graph.get_work(store)


def test_confirmations_corrections_and_review_are_recorded_owner_actions(store):
    from test_metrics import report
    from test_revalidation import reserve

    configured(store)
    job = new(store, description="")
    correct(store, job, description=DEGREE)
    decision(store, job)
    jobs.prepare_application(store, job)
    token, attempt = reserve(store, job)
    applications.begin_dispatch(store, job, token, attempt)
    from jobbot.db import now

    with store.tx() as db:
        applications.confirm(db, job, "browser", attempt, {}, now())
    metrics = report(store)
    assert metrics["recorded_owner_actions_per_completed_application"]["value"] == 3
    assert metrics["completed_without_recorded_owner_action"]["value"] == 0


def test_new_employer_requirements_are_seen_while_waiting_for_owner_review(store):
    configured(store)
    job = new(store, description="")
    correct(store, job, description=LANGUAGE)
    decision(store, job)
    existing = detail(store, job)
    with store.tx() as db:
        jobs.record_job(db, posting(description=""), trusted=True)
    assert detail(store, job)["review"]["revision"] == existing["review"]["revision"]
    with store.tx() as db:
        jobs.record_job(db, posting(description=LANGUAGE, required_years=8), trusted=True)
    current = detail(store, job)
    assert not current["review"]["evidence"]
    assert current["grade"]["decision"] == "unsuitable"
    with pytest.raises(Problem, match="changed"):
        jobs.prepare_application(store, job, revision=existing["review"]["revision"])
    assert not graph.get_work(store)
