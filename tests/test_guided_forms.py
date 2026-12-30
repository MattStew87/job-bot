import base64
import io

import pytest
from factory import configured, enable, posting
from pypdf import PdfWriter

from jobbot import applications as apps
from jobbot import browser, config, intelligence, jobs, knowledge, shortlist
from jobbot.db import Problem, one, save_setting, setting


def queued(store, number=347):
    """Simulate a job already in the queue at the time of the upgrade."""
    with store.tx() as db:
        save_setting(db, "guided", False)
        jid, _ = jobs.record_job(db, posting(number), trusted=True)
        jobs.queue_application(db, jid)
        save_setting(db, "guided", True)
        return jid


@pytest.fixture
def guided(store, monkeypatch):
    selected = configured(store)
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=100)
    stream = io.BytesIO()
    writer.write(stream)
    other = config.add_document(store, "Second resume.pdf", base64.b64encode(stream.getvalue()).decode())
    config.approve_document(store, other["id"], True)
    config.save_profile(
        store,
        config.Profile(
            name="Test Candidate",
            skills=["Python"],
            projects=[{"description": "Built a Python pipeline for simulations."}],
        ),
    )
    enable(store)
    with store.tx() as db:
        save_setting(db, "guided", True)

    monkeypatch.setattr(
        shortlist, "authorized", lambda db, job_id: job_id in setting(db, "test-selected", [])
    )
    calls = []

    def decide(store, run_id, prompt, schema):
        # We can acquire a write lock while deciding, and the provider has synthetic context.
        with store.tx():
            pass
        assert "Built a Python pipeline for simulations." in prompt
        assert "Test Candidate" not in prompt
        assert schema["additionalProperties"] is False
        calls.append(run_id)
        return {
            "status": "supported",
            "answer": "I built a Python pipeline.",
            "citations": ["projects:0"],
        }

    monkeypatch.setattr(intelligence, "decide", decide)

    def rank(job_id, *, allow=True):
        with store.tx() as db:
            row = one(db, "SELECT digest FROM documents WHERE id=?", (selected,))
            save_setting(
                db,
                "rank:" + job_id,
                {
                    "run_id": "run-" + job_id,
                    "stamp": intelligence.stamp(db, jobs.job_data(db, job_id), job_id),
                    "score": 85,
                    "essential_gap": False,
                    "gaps": [],
                    "policy": "compatible",
                    "reason": "Relevant systems experience.",
                    "referral": "",
                    "networking_score": 60,
                    "evidence": ["skills"],
                    "resume_name": "Resume.pdf",
                    "resume_id": selected,
                    "resume_digest": row[0],
                },
            )
            if allow:
                save_setting(db, "test-selected", setting(db, "test-selected", []) + [job_id])
        return selected

    return rank, calls, intelligence, other["id"]


def test_guided_requires_current_shortlist_and_pins_per_job_resume(store, guided):
    rank, _, _, other = guided
    job = queued(store)
    selected = rank(job, allow=False)
    with pytest.raises(Problem, match="shortlist"):
        apps.claim_application(store, job, "worker")
    rank(job)
    lease = apps.claim_application(store, job, "worker")
    assert lease["resume"]["id"] == selected != other
    token = lease["token"]
    with store.tx(write=False) as db:
        content = apps.resume_content(db, job, token)
        assert content == one(db, "SELECT content FROM documents WHERE id=?", (selected,))[0]
    [answer] = apps.get_candidate_context(
        store, job, token, [knowledge.Field(prompt="Full name", field="name")]
    )
    assert answer["answer"] == "Test Candidate"

    with store.tx() as db:
        save_setting(db, "test-selected", [])
    with pytest.raises(Problem):
        apps.reserve_submission(store, job, token, lease["job"]["url"], ["name"], True)
    rank(job)
    attempt = apps.reserve_submission(store, job, token, lease["job"]["url"], ["name"], True)
    with store.tx() as db:
        save_setting(db, "test-selected", [])
    with pytest.raises(Problem):
        apps.begin_dispatch(store, job, token, attempt["attempt_id"])
    rank(job)
    with store.tx() as db:
        current = setting(db, "rank:" + job)
        save_setting(db, "rank:" + job, {**current, "resume_digest": "changed"})
    with pytest.raises(Problem, match="contents changed"):
        apps.begin_dispatch(store, job, token, attempt["attempt_id"])
    with store.tx(write=False) as db:
        assert jobs.outstanding(db, job)["state"] == "reserved"


def test_generated_response_is_job_scoped_and_reused_on_resume(store, guided):
    rank, calls, _, _ = guided
    job = queued(store)
    rank(job)
    token = apps.claim_application(store, job, "worker")["token"]
    essay = knowledge.Field(prompt="Describe your project experience", kind="textarea", field="essay")
    commitment = knowledge.Field(prompt="When are you available to start?", field="start")
    answers = apps.get_candidate_context(store, job, token, [essay, commitment])
    assert answers[0]["answer"] == "I built a Python pipeline."
    assert answers[1]["needs_answer"]
    assert len(calls) == 1
    assert knowledge.saved_answers(store) == []
    apps.record_application_progress(store, job, token, "questions")
    [question] = knowledge.needs_answer(store)
    knowledge.answer_question(store, question["id"], "Two weeks")
    resumed = apps.claim_application(store, job, "worker")
    answers2 = apps.get_candidate_context(store, job, resumed["token"], [essay, commitment])
    assert answers2[0] == answers[0]
    assert answers2[1]["answer"] == "Two weeks"
    assert len(calls) == 1

    different = queued(store, 348)
    rank(different)
    token2 = apps.claim_application(store, different, "worker")["token"]
    [other_answer] = apps.get_candidate_context(store, different, token2, [essay])
    assert len(calls) == 2
    assert answers[0]["evidence"] != other_answer["evidence"]
    with store.tx(write=False) as db:
        assert not knowledge.evidence_current(
            db, different, answers[0]["evidence"], answers[0]["answer"]
        )


def test_generated_response_invalidated_by_candidate_evidence_edit(store, guided):
    rank, _, _, _ = guided
    job = queued(store)
    rank(job)
    lease = apps.claim_application(store, job, "worker")
    essay = knowledge.Field(prompt="Describe your project experience", field="essay")
    [result] = apps.get_candidate_context(store, job, lease["token"], [essay])
    assert result["answer"]
    attempt = apps.reserve_submission(store, job, lease["token"], lease["job"]["url"], ["essay"], True)
    config.save_profile(store, config.Profile(name="Test Candidate", skills=["Python"]))
    enable(store)
    with pytest.raises(Problem, match="eligibility"):
        apps.begin_dispatch(store, job, lease["token"], attempt["attempt_id"])
    rank(job)
    with pytest.raises(Problem, match="Answers changed"):
        apps.begin_dispatch(store, job, lease["token"], attempt["attempt_id"])


@pytest.mark.parametrize(
    "reply",
    [
        {"status": "supported", "answer": "I built 40 systems.", "citations": ["projects:0"]},
        {"status": "supported", "answer": "I built a system.", "citations": ["unavailable"]},
        {"status": "supported", "answer": "I will relocate.", "citations": ["projects:0"]},
        {"status": "unknown", "answer": "", "citations": []},
    ],
)
def test_unsupported_model_replies_require_owner_answer(store, guided, reply):
    rank, _, intelligence, _ = guided
    intelligence.decide = lambda *args: reply
    job = queued(store)
    rank(job)
    lease = apps.claim_application(store, job, "worker")
    [result] = apps.get_candidate_context(
        store, job, lease["token"], [knowledge.Field(prompt="Describe your projects.")]
    )
    assert result["needs_answer"]
    assert "answer" not in result


def test_model_failure_and_sensitive_fields_require_owner_answer(store, guided):
    rank, _, intelligence, _ = guided
    job = queued(store)
    rank(job)
    lease = apps.claim_application(store, job, "worker")
    calls = []

    def failure(*args):
        calls.append(True)
        raise Problem("No model available.")

    intelligence.decide = failure
    answers = apps.get_candidate_context(
        store,
        job,
        lease["token"],
        [
            knowledge.Field(prompt="Describe your experience with Python"),
            knowledge.Field(prompt="Desired compensation"),
            knowledge.Field(prompt="Years of Python experience"),
            knowledge.Field(prompt="Are you willing to work Saturdays?"),
            knowledge.Field(prompt="Additional code", input_type="number"),
        ],
    )
    assert len(calls) == 1
    assert all(answer["needs_answer"] for answer in answers)


IDENTITY = """<main data-posting-id="347"><h1>Systems Engineer</h1><p>Example Works</p>"""
FORM = (
    """<!doctype html>
<style>
  .conditional { display: none; }
  form:has(input[value=yes]:checked) .conditional { display: block; }
</style>
"""
    + IDENTITY
    + """
<p data-job-description>Build tools for scientific simulations.</p>
<form data-application-form method=post>
  <fieldset>
    <legend>Do you have project experience?</legend>
    <label><input type=radio name=project value=yes required>Yes</label>
    <label><input type=radio name=project value=no>No</label>
  </fieldset>
  <label class=conditional>Describe your project experience
     <textarea name=details required></textarea>
  </label>
  <button type=submit>Submit application</button>
</form></main>"""
)


def browser_visit(store, guided, chromium, html):
    with store.tx() as db:
        prefs = setting(db, "preferences")
        save_setting(db, "preferences", {**prefs, "browser_hosts": ["boards.example"]})
    enable(store)
    job = queued(store)
    rank, _, _, _ = guided
    rank(job)
    posted = []

    def fixture(route, **request):
        if route.request.method == "POST":
            posted.append(route.request.post_data)
            route.fulfill(
                status=200,
                content_type="text/html",
                body=IDENTITY + "<p>Application submitted.</p></main>",
            )
        else:
            route.fulfill(status=200, content_type="text/html", body=html)
        return 200

    def visit():
        with store.tx() as db:
            lease = apps.take(db, job, "worker", "local")
        return browser.execute(store, lease, chromium, transport=fixture, wait_ms=100)

    return job, posted, visit


@pytest.mark.browser
def test_native_conditional_field_revealed_after_owner_answer(store, guided, chromium):
    job, posted, visit = browser_visit(store, guided, chromium, FORM)
    assert visit()["stage"] == "needs_answer"
    [question] = knowledge.needs_answer(store)
    assert question["field"]["prompt"] == "Do you have project experience?"
    knowledge.answer_question(store, question["id"], "Yes")
    assert visit()["stage"] == "applied"
    assert posted == ["project=yes&details=I+built+a+Python+pipeline."]
    assert apps.inspect_application(store, job)["proofs"]


@pytest.mark.browser
def test_script_driven_form_hands_off_before_submit(store, guided, chromium):
    job, posted, visit = browser_visit(store, guided, chromium, FORM + "<script>void 0;</script>")
    result = visit()
    assert result["stage"] == "recovery"
    assert "executable scripts" in result["blocker"]
    assert not posted
    assert apps.inspect_application(store, job)["strategy"] == "dot"
