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
