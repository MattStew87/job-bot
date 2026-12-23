import pytest
from factory import configured, posting, queued
from test_browser_flow import FORM, ready

from jobbot import applications, graph, jobs, knowledge
from jobbot.qualification import grade


@pytest.mark.parametrize(
    "requirement",
    [
        "Only U.S. citizens will be considered.",
        "You must have authorization to work in the United States.",
        "Applicants must be legally permitted to work in the US.",
    ],
)
def test_explicit_work_requirements_cannot_be_ignored(requirement):
    result = grade(
        posting(description="Build tools. " + requirement),
        {"authorized": False, "us_citizen": False},
        {"roles": ["Systems Engineer"]},
    )
    assert result["decision"] != "eligible"


@pytest.mark.parametrize("prompt", ["Have you previously worked for us?", "Can you work night shifts?"])
def test_reusable_answers_do_not_cross_employers_for_personal_questions(store, prompt):
    configured(store)
    question = knowledge.Field(prompt=prompt, kind="radio", options=["Yes", "No"])
    first = queued(store)
    token = applications.claim_application(store, first, "tester")["token"]
    applications.get_candidate_context(store, first, token, [question])
    applications.record_application_progress(store, first, token, "questions")
    pending = knowledge.needs_answer(store)[0]
    knowledge.answer_question(store, pending["id"], "Yes", reuse=True)
    second = queued(store, 348, company="Other Works")
    token = applications.claim_application(store, second, "tester")["token"]
    answer = applications.get_candidate_context(store, second, token, [question])[0]
    assert answer.get("needs_answer"), answer


def test_unconfirmed_posting_cannot_restart_via_direct_apply_url(store):
    configured(store)
    first = queued(store, requisition="")
    applications.resolve_submission(
        store, first, "uncertain", "No receipt after portal submission", True
    )
    direct = posting(url=posting()["url"] + "/apply", requisition="")
    with store.tx() as db:
        second, _ = jobs.record_job(db, direct, trusted=True)
        if (
            second != first
            and jobs.evaluate_job(db, jobs.job_data(db, second))["decision"] == "eligible"
        ):
            jobs.queue_application(db, second)
    assert not graph.get_work(store)


def test_report_of_prior_application_freezes_dispatch_without_logging_a_new_send(store):
    from jobbot import dashboard
    from jobbot.commands import dispatch
    from jobbot.db import Problem, Store

    configured(store)
    job_id = queued(store)
    token = applications.claim_application(store, job_id, "tester")["token"]
    result = dispatch(
        store,
        "record_application_progress",
        {
            "job_id": job_id,
            "token": token,
            "outcome": "prior_application",
            "blocker": "This employer says you have already applied.",
        },
    )
    assert result["stage"] == "awaiting_confirmation"
    store = Store(store.root)
    recap = dashboard.get_daily_summary(store)
    assert recap["waiting"]["uncertain"] == 1
    assert recap["today"]["attempted"] == recap["today"]["confirmed"] == 0
    assert graph.get_work(store) == []
    with pytest.raises(Problem):
        applications.retry_application(store, job_id, True)
    applications.resolve_submission(
        store, job_id, "not_submitted", "Owner checked history with employer.", True
    )
    assert graph.get_work(store)[0]["subject"] == job_id


@pytest.mark.parametrize("reverse", [True, False])
def test_equivalent_form_links_do_not_change_distinct_posting_urls(store, reverse):
    canonical = posting(requisition="")
    form = {**canonical, "url": canonical["url"] + "/application/?utm_source=example"}
    with store.tx() as db:
        first, _ = jobs.record_job(db, form if reverse else canonical, trusted=True)
        again, _ = jobs.record_job(db, canonical if reverse else form, trusted=True)
        other, _ = jobs.record_job(db, posting(348, requisition=""), trusted=True)
        assert first == again and other != first


@pytest.mark.browser
@pytest.mark.parametrize(
    "change,stage",
    [
        (("<h1>", "<p>You have already applied for this position.</p><h1>"), "awaiting_confirmation"),
        (("<h1>", "<div><strong>Already applied</strong></div><h1>"), "awaiting_confirmation"),
        (("</legend>", "</legend><span>You must also work every Sunday.</span>"), "needs_answer"),
        (("</legend>", "</legend>Additional obligation: <b>night shifts</b>."), "needs_answer"),
    ],
)
def test_prior_application_or_new_attestation_condition_blocks_post(store, chromium, change, stage):
    _, posted, visit = ready(store, chromium)
    result = visit(FORM.replace(*change))
    assert len(posted) == 0
    assert result["stage"] == stage


@pytest.mark.browser
def test_hidden_conditions_and_recommendation_history_do_not_block_current_application(store, chromium):
    _, posted, visit = ready(store, chromium)
    updated = FORM.replace("</legend>", "</legend><span hidden>Work every Sunday.</span>")
    updated = updated.replace("<h1>", "<p>Already applied? Check your status here.</p><h1>")
    updated = updated.replace("</aside>", "<p>You have already applied for this job.</p></aside>")
    assert visit(updated)["stage"] == "applied"
    assert len(posted) == 1


@pytest.mark.browser
@pytest.mark.parametrize(
    "notice",
    [
        "<p>You must verify your email address before your application can be submitted.</p>",
        "<div>Email verification required to finish your application.</div>",
    ],
)
def test_unfinished_email_verification_is_not_a_receipt(store, chromium, notice):
    _, posted, visit = ready(store, chromium)
    result = visit(response="<h2>Thank you for applying!</h2>" + notice)
    assert len(posted) == 1
    assert result["stage"] == "awaiting_confirmation"


def test_rechecked_field_with_new_evidence_does_not_block_the_existing_claim(store):
    configured(store)
    job_id = queued(store)
    token = applications.claim_application(store, job_id, "tester")["token"]
    fields = [knowledge.Field(prompt="Email", field="email")]
    assert applications.get_candidate_context(store, job_id, token, fields)[0]["needs_answer"]
    knowledge.add_fact(store, "Email address", "user@example.test")
    matching = applications.get_candidate_context(store, job_id, token, fields)
    assert matching[0]["answer"] == "user@example.test"
    reservation = applications.reserve_submission(
        store, job_id, token, posting()["url"], ["email"], True
    )
    assert reservation["state"] == "reserved"


@pytest.mark.browser
@pytest.mark.parametrize(
    "notice",
    [
        "<span>Application not yet submitted.</span>",
        "<p>To submit your application, click Submit.</p>",
    ],
)
def test_second_step_or_error_after_generic_thanks_is_not_a_receipt(store, chromium, notice):
    _, posted, visit = ready(store, chromium)
    result = visit(response="<h2>Thank you for applying!</h2>" + notice)
    assert len(posted) == 1
    assert result["stage"] == "awaiting_confirmation"
