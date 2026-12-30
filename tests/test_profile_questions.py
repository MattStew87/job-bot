import pytest
from factory import configured, enable, queued

from jobbot import applications, config, dashboard, graph, knowledge
from jobbot.db import Problem, Store, one
from jobbot.knowledge import Field


def blocked(store, number, *fields):
    job = queued(store, number)
    lease = applications.claim_application(store, job, "test")
    result = applications.get_candidate_context(store, job, lease["token"], list(fields))
    assert all(x["needs_answer"] for x in result)
    applications.record_application_progress(store, job, lease["token"], "questions")
    return job


def save(store, **kwargs):
    config.save_profile(
        store, config.Profile(name="Test Candidate", skills=["Python"], years_professional=3, **kwargs)
    )


def test_entering_a_supported_contact_field_resumes_without_a_second_answer_or_permission(store):
    configured(store)
    email = Field(prompt="Email address", field="email")
    jobs = [blocked(store, i, email) for i in [347, 348]]
    [prompt] = knowledge.needs_answer(store)
    assert len(prompt["jobs"]) == 2
    save(store, email="new@example.test")
    store = Store(store.root)
    assert not knowledge.needs_answer(store)
    assert dashboard.get_daily_summary(store)["waiting"]["questions"] == 0
    assert not graph.get_work(store)
    assert not knowledge.saved_answers(store)
    assert all(applications.inspect_application(store, j)["stage"] == "ready" for j in jobs)
    with pytest.raises(Problem):
        knowledge.answer_question(store, prompt["id"], "stale@example.test")
    enable(store)
    claim = applications.claim_application(store, jobs[0], "test")
    [answer] = applications.get_candidate_context(store, jobs[0], claim["token"], [email])
    assert answer["answer"] == "new@example.test" and answer["evidence"].startswith("profile:")
    applications.record_application_progress(store, jobs[0], claim["token"], "release")
    save(store)
    assert {q["job_id"] for q in knowledge.needs_answer(store)[0]["jobs"]} == set(jobs)
    assert all(applications.inspect_application(store, j)["stage"] == "needs_answer" for j in jobs)
    assert not graph.get_work(store)
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM questions")[0] == 2


def test_profile_recheck_leaves_conditions_options_and_job_specific_consent_to_owner(store):
    configured(store)
    fields = [
        Field(prompt="Email"),
        Field(prompt="Email", description="Use only a work email"),
        Field(prompt="Phone", scope="job"),
        Field(prompt="Country", kind="select", options=["CA", "UK"]),
        Field(prompt="Do you require visa sponsorship?", kind="radio", options=["Yes", "No"]),
    ]
    job = blocked(store, 347, *fields)
    update = {
        "email": "contact@example.test",
        "phone": "555",
        "country": "US",
        "needs_sponsorship": False,
    }
    save(store, **update)
    assert len(knowledge.needs_answer(store)) == 4
    assert applications.inspect_application(store, job)["stage"] == "needs_answer"
    save(store, **update, reuse_work_status=True)
    assert {q["field"]["prompt"] for q in knowledge.needs_answer(store)} == {"Email", "Phone", "Country"}
    assert knowledge.saved_answers(store) == []
    save(store, **update)
    assert len(knowledge.needs_answer(store)) == 4


def test_exact_tool_years_resolve_a_profile_question_without_guessing_production_tenure(store):
    configured(store)
    total = Field(prompt="How many years of experience do you have with Python?")
    paid = Field(prompt="How many years of professional experience do you have with Python?")
    deployed = Field(prompt="How many years of production experience do you have with Python?")
    job = blocked(store, 347, total, paid, deployed)
    run = graph.workflow_status(store)[0]["id"]
    graph.control_run(store, run, "pause")
    save(store, tool_years={"Python": 4})
    assert {q["field"]["prompt"] for q in knowledge.needs_answer(store)} == {
        paid.prompt,
        deployed.prompt,
    }
    history = {"tool_years": {"Python": 4}, "professional_tool_years": {"Python": 2}}
    save(store, **history)
    [q] = knowledge.needs_answer(store)
    assert q["field"]["prompt"] == deployed.prompt
    assert applications.inspect_application(store, job)["stage"] == "needs_answer"
    save(store, **history, production_tool_years={"Python": 0.5})
    assert not knowledge.needs_answer(store)
    enable(store)
    assert not graph.get_work(store)
    graph.control_run(store, run, "resume")
    assert graph.get_work(store)[0]["subject"] == job
    token = applications.claim_application(store, job, "test")["token"]
    values = applications.get_candidate_context(store, job, token, [total, paid, deployed])
    assert [v["answer"] for v in values] == ["4", "2", "0.5"]
    applications.record_application_progress(store, job, token, "release")
    save(store, **history)
    assert knowledge.needs_answer(store)[0]["field"]["prompt"] == deployed.prompt


@pytest.mark.parametrize(
    "fields",
    [
        {"professional_tool_years": {"Python": 2}, "production_tool_years": {"Python": 3}},
        {"professional_tool_years": {"Python": 4}},
        {"production_tool_years": {"Python": 4}},
        {"tool_years": {"PostgreSQL": 2}, "professional_tool_years": {"Postgres": 3}},
        {"tool_years": {"PostgreSQL": 2}, "production_tool_years": {"Postgres": 3}},
        {"professional_tool_years": {"Postgres": 1, "PostgreSQL": 2}},
        {"missing_skills": ["Redis"], "production_tool_years": {"Redis": 1}},
    ],
)
def test_conflicting_tool_facts_cannot_replace_a_reviewed_profile(store, fields):
    configured(store)
    before = config.candidate_settings(store)
    with pytest.raises(Problem):
        save(store, **fields)
    assert config.candidate_settings(store) == before
    with store.tx(write=False) as db:
        assert config.authorized(db)


def test_job_scoped_human_answers_survive_profile_changes(store):
    configured(store)
    email = Field(prompt="Email")
    job = blocked(store, 347, email)
    [q] = knowledge.needs_answer(store)
    knowledge.answer_question(store, q["id"], "specific@example.test")
    save(store, email="general@example.test")
    enable(store)
    lease = applications.claim_application(store, job, "test")
    [answer] = applications.get_candidate_context(store, job, lease["token"], [email])
    assert answer["answer"] == "specific@example.test" and answer["evidence"].startswith("answer:")


def test_changed_posting_retires_suggestions_without_removing_unanswered_fields(store):
    from factory import posting

    from jobbot import jobs

    configured(store)
    job = blocked(store, 347, Field(prompt="Describe a project in Python."))
    with store.tx() as db:
        db.execute("UPDATE questions SET suggestion='Obsolete draft' WHERE job_id=?", (job,))
        jobs.record_job(
            db, posting(description="Build tools for medical simulations with Python."), trusted=True
        )
    [q] = knowledge.needs_answer(store)
    assert not q["jobs"][0]["suggestion"] and not q["suggestion"]


def test_upgrade_from_v10_preserves_an_open_question_and_paused_run(tmp_path, monkeypatch):
    from shutil import copyfile

    from factory import posting

    from jobbot import db as database
    from jobbot import system
    from jobbot.db import dump

    earlier = tmp_path / "old"
    earlier.mkdir()
    for script in sorted(database.MIGRATIONS.glob("*.sql"))[:10]:
        copyfile(script, earlier / script.name)
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", earlier)
        old = Store(tmp_path / "install")
        with old.tx() as db:
            db.execute("INSERT INTO companies VALUES('fixture','Example Works')")
            db.execute(
                "INSERT INTO jobs VALUES('job','fixture','Systems Engineer',?,0,'eligible',85,?,1,1)",
                (
                    dump(posting()),
                    dump({"decision": "eligible", "score": 85, "questions": [], "reasons": []}),
                ),
            )
            run, _ = graph.start(db, "application", "job", {})
            node = graph.add(
                db, run, "apply", "job", route="dot", resource="browser:job", wait="waiting_person"
            )
            db.execute(
                "INSERT INTO applications(job_id,node_id,stage,strategy,created,updated) VALUES('job',?,'needs_answer','dot',1,1)",
                (node,),
            )
            field = Field(prompt="Email")
            topic, scope = knowledge.identity(field, "job", "fixture")
            db.execute(
                "INSERT INTO questions(id,job_id,topic,scope,prompt,details,created) VALUES('request','job',?,?,'Email',?,1)",
                (topic, scope, dump(field.model_dump())),
            )
            db.execute("UPDATE runs SET control='paused' WHERE id=?", (run,))
        assert system.system_status(old)["schema"] == 10
        snapshot = old.backup()
    for upgraded in (Store(old.root), Store.restore(snapshot, tmp_path / "recovered")):
        assert system.check_database(upgraded)["integrity"] == "ok"
        assert system.system_status(upgraded)["schema"] >= 12
        assert knowledge.needs_answer(upgraded)[0]["id"] == "request"
        assert graph.workflow_status(upgraded)[0]["control"] == "paused"
        save(upgraded, email="test@example.test")
        assert not knowledge.needs_answer(upgraded)
        assert not graph.get_work(upgraded)
        assert graph.workflow_status(upgraded)[0]["control"] == "paused"


def test_upgrade_reopens_an_unsupported_production_answer_without_losing_paid_years(
    tmp_path, monkeypatch
):
    from shutil import copyfile

    from jobbot import db as database
    from jobbot import jobs

    def evidence_v12(db, job_id, scope, *, clarification=False):
        if clarification:
            return {}
        return dict(
            db.execute(
                "SELECT question,note FROM requirement_evidence WHERE job_id=? AND scope=? AND retired IS NULL",
                (job_id, scope),
            )
        )

    earlier = tmp_path / "old"
    earlier.mkdir()
    for script in sorted(database.MIGRATIONS.glob("*.sql"))[:12]:
        copyfile(script, earlier / script.name)
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", earlier)
        patch.setattr(jobs, "evidence", evidence_v12)
        old = Store(tmp_path / "install")
        configured(old)
        production = Field(prompt="Years of production experience with Python")
        paid = Field(prompt="Years of professional experience with Python")
        job = blocked(old, 348, production, paid)
        patch.setattr(knowledge, "profile_answer", lambda *_: "2")
        with old.tx() as db:
            profile = database.setting(db, "profile")
            profile.pop("production_tool_years", None)
            profile["professional_tool_years"] = {"Python": 2}
            database.save_setting(db, "profile", profile)
            knowledge.recheck_profile(db)
        enable(old)
        assert not knowledge.needs_answer(old)
        assert graph.get_work(old)[0]["subject"] == job
        snapshot = old.backup()
    for upgraded in (Store(old.root), Store.restore(snapshot, tmp_path / "restored")):
        [q] = knowledge.needs_answer(upgraded)
        assert q["field"]["prompt"] == production.prompt
        assert applications.inspect_application(upgraded, job)["stage"] == "needs_answer"
        with upgraded.tx(write=False) as db:
            assert not config.authorized(db)
            assert database.setting(db, "profile")["professional_tool_years"] == {"Python": 2}
        assert not graph.get_work(upgraded)
