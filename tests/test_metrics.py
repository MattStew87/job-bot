import json

import pytest
from factory import configured, posting, queued
from test_inbox import ACCOUNT, letter
from test_network import candidate, no_linkedin_profile, query

from jobbot import applications, delivery, gmail, inbox, jobs, metrics, network, outcomes, outreach
from jobbot.commands import dispatch, schemas
from jobbot.db import Problem, now, save_setting
from jobbot.knowledge import Field


def report(store):
    return metrics.operational_metrics(store)["metrics"]


def reserve(store, job, number):
    token = applications.claim_application(store, job, "fixture")["token"]
    applications.get_candidate_context(store, job, token, [Field(prompt="Full name", field="name")])
    attempt = applications.reserve_submission(store, job, token, posting(number)["url"], ["name"], True)
    return token, attempt["attempt_id"]


def begin(store, job, number):
    token, attempt = reserve(store, job, number)
    applications.begin_dispatch(store, job, token, attempt)
    return attempt


def test_metrics_are_owner_only_and_empty_cohorts_have_no_rates(store):
    assert "operational_metrics" not in schemas()
    with pytest.raises(Problem, match="restricted"):
        dispatch(store, "operational_metrics", {})
    for days in (0, 366, True, "1"):
        with pytest.raises(Problem):
            dispatch(store, "operational_metrics", {"days": days}, owner=True)
    result = dispatch(store, "operational_metrics", {"days": 1}, owner=True)
    assert json.loads(json.dumps(result)) == result
    assert result["window"]["end"] - result["window"]["start"] == 86400
    for entry in result["metrics"].values():
        assert set(entry) == {"value", "numerator", "denominator", "unit"}
    for key in (
        "confirmed_applications_per_eligible_attempt",
        "technical_recovery_success",
        "repeated_question_frequency",
        "automatic_email_link_correction_rate",
    ):
        entry = result["metrics"][key]
        assert (entry["value"], entry["numerator"], entry["denominator"]) == (None, 0, 0)


def test_dispatched_eligible_cohort_recovery_confirmation_and_retries(store, monkeypatch):
    configured(store, employer_daily_limit=20)
    recovered, still_blocked, pending, reserved, owner_only = [queued(store, n) for n in range(347, 352)]
    for job in (recovered, still_blocked):
        token = applications.claim_application(store, job, "fixture")["token"]
        applications.record_application_progress(store, job, token, "technical", "Changed form layout")
    begin(store, recovered, 347)
    applications.resolve_submission(
        store, recovered, "not_submitted", "Verified that no request was sent", True
    )
    attempt = begin(store, recovered, 347)
    confirmation = now()
    with store.tx() as db:
        applications.confirm(db, recovered, "browser", attempt, {}, confirmation)
        db.execute(
            """UPDATE events SET at=(SELECT resolved FROM attempts WHERE id=?)-30
               WHERE kind='application_claimed' AND subject=?""",
            (attempt, recovered),
        )
    begin(store, pending, 349)
    reserve(store, reserved, 350)
    applications.resolve_submission(
        store, owner_only, "confirmed", "Checked employer portal receipt", True
    )
    with store.tx() as db:
        db.execute("UPDATE jobs SET decision='unsuitable' WHERE id=?", (recovered,))
    result = report(store)
    assert result["confirmed_applications_per_eligible_attempt"] == {
        "value": 1 / 3,
        "numerator": 1,
        "denominator": 3,
        "unit": "fraction",
    }
    assert result["technical_recovery_success"]["value"] == 0.5
    assert result["completed_applications"]["value"] == 2
    assert result["unconfirmed_submissions"]["value"] == 1
    assert result["repeat_dispatch_attempts"]["value"] == 1
    assert result["duplicate_submissions"]["value"] is None
    assert result["time_per_application"]["value"] == 30
    assert result["time_per_application"]["denominator"] == 1
    assert result["completed_without_recorded_owner_action"]["value"] == 0
    assert result["recorded_owner_actions_per_completed_application"]["value"] == 1.0
    assert result["applications_completed_without_human_intervention"]["value"] is None
    assert result["human_interventions_per_application"]["value"] is None
    monkeypatch.setattr(metrics, "now", lambda: confirmation + 32 * 86400)
    assert report(store)["confirmed_applications_per_eligible_attempt"]["denominator"] == 0


def test_questions_compare_topic_and_scope_against_earlier_history(store):
    configured(store)
    for number in range(347, 350):
        job = queued(store, number)
        token = applications.claim_application(store, job, "fixture")["token"]
        field = Field(
            prompt="Describe experience in orchestration", scope="job" if number == 349 else "global"
        )
        applications.get_candidate_context(store, job, token, [field])
        applications.get_candidate_context(store, job, token, [field])
        applications.record_application_progress(store, job, token, "questions")
        if number == 347:
            with store.tx() as db:
                db.execute("UPDATE questions SET created=? WHERE job_id=?", (now() - 31 * 86400, job))
    entry = report(store)["repeated_question_frequency"]
    assert (entry["value"], entry["numerator"], entry["denominator"]) == (0.5, 1, 2)


def test_receipt_retraction_and_link_correction_are_separate_from_accuracy(store):
    configured(store)
    job = queued(store, employer_domain="example.test")
    begin(store, job, 347)
    first = letter(1, received_at=now())
    second = letter(
        2, body="Thank you for applying. Requisition: 999", thread_id="unmatched", received_at=now()
    )
    with store.tx() as db:
        save_setting(db, "mailbox", ACCOUNT)
        assert inbox.ingest(db, first)
        assert inbox.ingest(db, second)
        assert jobs.application(db, job)["stage"] == "applied"
    assert report(store)["confirmed_applications_per_eligible_attempt"]["value"] == 1
    assert report(store)["completed_without_recorded_owner_action"]["value"] == 1
    outcomes.link_message(store, first["id"], None, "receipt")
    result = report(store)
    assert result["confirmed_applications_per_eligible_attempt"]["value"] == 0
    assert result["completed_applications"]["value"] == 0
    assert result["unconfirmed_submissions"]["value"] == 1
    assert result["automatic_email_link_correction_rate"]["numerator"] == 1
    assert result["automatic_email_link_correction_rate"]["denominator"] == 1
    assert result["email_matching_accuracy"]["value"] is None
    assert "example.test" not in json.dumps(result)


def test_networking_counts_distinct_contacts_and_acknowledged_sends(store):
    search = network.start_networking_search(store, target=5)
    result = query(
        store,
        search,
        [
            candidate(1),
            candidate(2),
            no_linkedin_profile(candidate(3, routes=[])),
            {"name": "Example Unidentified"},
        ],
    )
    query(store, result, [candidate(1)])
    first, second = outreach.get_outreach_review(store)
    with store.tx() as db:
        save_setting(db, "permissions", {"outreach": True, "channels": ["email"]})
        save_setting(db, "mailbox", ACCOUNT)

    def accepted(*args, **kwargs):
        return {"id": "example-send", "threadId": "example-thread"}

    def timed_out(*args, **kwargs):
        raise gmail.GmailError("Fixture timeout", status=504, delivery_uncertain=True)

    for draft, transport in ((first, accepted), (second, timed_out)):
        outreach.approve_outreach(store, draft["id"], draft["digest"], allow_delivery=True)
        client = gmail.GmailClient(transport, mailbox=ACCOUNT, scope=gmail.SEND_SCOPE)
        delivery.deliver_email(store, draft["id"], client=client)
    result = report(store)
    assert result["networking_candidates_discovered"]["value"] == 3
    assert result["networking_candidate_observations"]["value"] == 5
    assert result["networking_unresolved_candidate_observations"]["value"] == 1
    assert result["reachable_candidates"]["value"] == 2
    assert result["prepared_drafts"]["value"] == 2
    assert result["confirmed_outreach_sends"]["value"] == 1
    assert result["outreach_dispatches_with_unknown_delivery"]["value"] == 1


def test_batch_estimates_include_retry_cost_and_expose_unknown_charges(store):
    def usage(batch, attempt, cost, provider="openai", purpose="qualification"):
        with store.tx() as db:
            db.execute(
                """INSERT INTO model_attempts(batch_id,request_key,attempt,started,ended,provider,purpose,
                   model,outcome,reserved_microusd,estimated_microusd)
                   VALUES(?,?,?,?,?,?,?,'fixture','completed',100,?)""",
                (batch, batch, attempt, now(), now(), provider, purpose, cost),
            )

    usage("priced", 1, 10)
    usage("priced", 2, 20)
    usage("offline", 1, 0, provider="offline")
    usage("other-purpose", 1, 80, purpose="answer_draft")
    result = report(store)
    assert result["estimated_cost_per_qualification_model_batch"]["value"] == 30
    assert result["estimated_cost_per_qualification_model_batch"]["denominator"] == 1
    assert result["cost_per_evaluation"]["value"] is None
    assert result["cost_per_confirmed_application"]["value"] is None
    usage("unknown", 1, None)
    result = report(store)
    assert result["estimated_cost_per_qualification_model_batch"]["value"] is None
    assert result["estimated_cost_per_qualification_model_batch"]["denominator"] == 2
    assert result["qualification_model_batches_with_unknown_cost"]["value"] == 1
