import json

import pytest
from factory import configured, queued

from jobbot import advice, applications, config, knowledge, models
from jobbot.commands import dispatch
from jobbot.db import Problem, one
from jobbot.knowledge import Field
from jobbot.provider import ProviderReply


def questions(store):
    configured(store)
    job = queued(store)
    token = applications.claim_application(store, job, "test")["token"]
    applications.get_candidate_context(
        store,
        job,
        token,
        [
            Field(prompt="Explain your experience with Python systems."),
            Field(prompt="Are you willing to work nights?", options=["Yes", "No"], kind="radio"),
        ],
    )
    applications.record_application_progress(store, job, token, "questions")
    return knowledge.needs_answer(store)


def test_only_selected_evidence_sent_and_cited_answer_remains_unapproved(store):
    open_question, choice = questions(store)
    preview = advice.question_evidence(store, open_question["id"])
    item = next(i for i in preview["items"] if i["id"] == "skills")

    class Provider:
        def complete(self, request):
            request = json.loads(request["input"])
            assert request["items"][0]["evidence"] == [item]
            assert "Test Candidate" not in str(request)
            return ProviderReply(
                "completed",
                {
                    "decisions": [
                        {"item": 0, "text": "My skills include Python.", "citations": ["skills"]}
                    ]
                },
                25,
                10,
            )

    response = advice.draft(
        store, open_question["id"], preview["version"], ["skills"], provider=Provider()
    )
    assert response["suggestion"] and response["evidence"] == [item]
    assert knowledge.saved_answers(store) == []
    assert len(knowledge.needs_answer(store)) == 2
    assert models.model_usage(store)["summary"][0]["attempts"] == 1
    assert not advice.question_evidence(store, choice["id"])["draftable"]
    with pytest.raises(Problem):
        dispatch(store, "suggest_answer", {})
    config.save_profile(store, config.Profile(skills=["SQL"]))
    with pytest.raises(Problem):
        advice.draft(store, open_question["id"], preview["version"], ["skills"], provider=Provider())
    assert not knowledge.needs_answer(store)[0]["suggestion"]
    with store.tx(write=False) as db:
        assert not one(db, "SELECT 1 FROM responses")


def test_no_live_configuration_and_no_evidence_abstain(store):
    question, _ = questions(store)
    preview = advice.question_evidence(store, question["id"])
    with pytest.raises(Problem):
        advice.suggest_answer(store, question["id"], preview["version"], [])
    with pytest.raises(Problem):
        advice.suggest_answer(store, question["id"], preview["version"], ["unrelated"])
    response = advice.suggest_answer(store, question["id"], preview["version"], ["skills"])
    assert not response["suggestion"]
    assert not models.model_usage(store)["attempts"]


@pytest.fixture(params=["qualification", "inbox"])
def unresolved(store, request):
    from factory import posting
    from test_inbox import letter

    from jobbot import inbox, jobs

    configured(store, active=False)
    if request.param == "qualification":
        job = posting(description="Build systems with Python. German fluency is mandatory.")
        subject = jobs.import_job(store, job)["job_id"]
    else:
        msg = letter(
            1,
            "Interview invitation",
            "Please choose a time for an interview about Python. "
            "Write to hr@example.test or see https://jobs.example/path. Call " + "0" * 12,
        )
        with store.tx() as db:
            assert inbox.ingest(db, msg)
        subject = msg["id"]
    return {"purpose": request.param, "subject_id": subject}


def review_args(store, target):
    preview = dispatch(store, "review_evidence", target, owner=True)
    key = "gap:1" if target["purpose"] == "qualification" else "message"
    return {**target, "version": preview["version"], "evidence_ids": [key]}, next(
        i for i in preview["items"] if i["id"] == key
    )


def test_local_review_handoff_never_shares_unselected_evidence_and_is_owner_only(store, unresolved):
    from jobbot.commands import schemas

    args, item = review_args(store, unresolved)
    for name in ["review_evidence", "review_handoff", "suggest_review"]:
        assert name not in schemas()
        with pytest.raises(Problem, match="restricted"):
            dispatch(store, name, args)
    for route in ["dot", "codex"]:
        result = dispatch(store, "review_handoff", {**args, "route": route}, owner=True)
        assert result["purpose"] == args["purpose"] and result["route"] == route
        assert result["advisory_only"] and result["item"]["evidence"] == [item]
        assert "@" not in str(result) and "https://" not in str(result)
        if args["purpose"] == "inbox":
            assert result["item"]["evidence"][0]["text"].count("[omitted]") == 3
        assert "Test Candidate" not in str(result)
        assert unresolved["subject_id"] not in str(result)
    for invalid in [[], ["other"], [item["id"], item["id"]]]:
        with pytest.raises(Problem):
            dispatch(store, "suggest_review", {**args, "evidence_ids": invalid}, owner=True)
    assert not dispatch(store, "suggest_review", args, owner=True)["suggestion"]
    assert not models.model_usage(store)["attempts"]


def test_cited_review_never_confirms_a_requirement_marks_mail_or_releases_a_job(store, unresolved):
    from jobbot import dashboard, inbox

    args, item = review_args(store, unresolved)

    class Provider:
        def complete(self, request):
            payload = json.loads(request["input"])
            assert payload["purpose"] == unresolved["purpose"]
            assert payload["items"][0]["evidence"] == [item]
            return ProviderReply(
                "completed",
                {
                    "decisions": [
                        {
                            "item": 0,
                            "text": "Review this item with the original.",
                            "citations": [item["id"]],
                        }
                    ]
                },
                28,
                15,
            )

    result = advice.review_suggestion(store, **args, provider=Provider())
    assert result == {"suggestion": "Review this item with the original.", "evidence": [item]}
    assert models.model_usage(store)["summary"][0]["attempts"] == 1
    if args["purpose"] == "qualification":
        detail = dashboard.application_detail(store, args["subject_id"])
        assert detail["application"]["stage"] == "review"
        assert detail["grade"]["decision"] == "clarify" and not detail["review"]["evidence"]
    else:
        [mail] = inbox.list_mail(store, review=True)
        assert not mail["job_id"] and not mail["review_note"]


def test_advisory_stops_on_changed_evidence_before_or_during_request(store, unresolved):
    from jobbot import outcomes

    args, item = review_args(store, unresolved)

    class Provider:
        def complete(self, request):
            if args["purpose"] == "qualification":
                config.save_profile(store, config.Profile(skills=["Rust"]))
            else:
                outcomes.link_message(store, args["subject_id"], None, "interview")
            return ProviderReply(
                "completed",
                {"decisions": [{"item": 0, "text": "Superseded.", "citations": [item["id"]]}]},
                30,
                12,
            )

    with pytest.raises(Problem):
        advice.review_suggestion(store, **args, provider=Provider())
    with pytest.raises(Problem):
        dispatch(store, "review_handoff", {**args, "route": "dot"}, owner=True)


def test_sensitive_messages_cannot_be_selected_for_external_review(store):
    from test_inbox import letter

    from jobbot import inbox

    configured(store, active=False)
    msg = letter(1, "Interview invitation", "Please schedule an interview. Never share your password.")
    with store.tx() as db:
        assert inbox.ingest(db, msg)
    data = advice.review_evidence(store, "inbox", msg["id"])
    assert not data["draftable"] and not data["items"]
    with pytest.raises(Problem):
        advice.review_handoff(store, "inbox", msg["id"], data["version"], ["message"], "dot")
