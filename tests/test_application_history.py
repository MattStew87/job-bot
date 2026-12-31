import pytest
from factory import configured, posting

from jobbot import dashboard, history, inbox, jobs
from jobbot.db import Problem, dump, one


def paths(store):
    configured(store)
    with store.tx() as db:
        source, other, interview = [
            jobs.record_job(db, posting(i, title=title), trusted=False)[0]
            for i, title in enumerate(("Engineer", "Junior Engineer", "Platform Engineer"), 100)
        ]
        db.execute("UPDATE applications SET stage='applied',stopped=1,applied_at=10,attempted_at=10")
        db.execute(
            """UPDATE applications SET stage='interview',applied_at=NULL,attempted_at=NULL,
               interview_stage='scheduled' WHERE job_id=?""",
            (interview,),
        )
        for i, job in enumerate((source, interview, other)):
            db.execute("INSERT INTO mail_threads VALUES(?,12,12)", (f"t{i}",))
            db.execute(
                """INSERT INTO mail_messages(id,thread_id,sender,verified,received_at,subject,
                   body,links,category,job_id,review) VALUES(?,?,'',0,12,'','','[]',?,?,0)""",
                (f"m{i}", f"t{i}", "interview" if i == 1 else "receipt", job),
            )
        for stamp, stage in [
            (12, None),
            (12, None),
            (14, "needs_scheduling"),
            (15, "scheduled"),
            (16, "scheduled"),
            (17, "awaiting_outcome"),
            (18, "scheduled"),
        ]:
            db.execute(
                "INSERT INTO outcome_events(job_id,kind,interview_stage,at) VALUES(?,'interview',?,?)",
                (interview, stage, stamp),
            )
    return source, other, interview


def test_changed_role_shows_one_continuous_history(store):
    source, other, interview = paths(store)
    history.connect_interview(store, source, interview)
    history.connect_interview(store, source, interview)
    assert dashboard.list_applications(store, view="pipeline")["total"] == 2
    assert dashboard.list_applications(store, view="applied")["items"][0]["job_id"] == other
    (row,) = dashboard.list_applications(store, view="interview")["items"]
    assert row["display_applied_at"] == 10
    for job in (source, interview):
        d = dashboard.application_detail(store, job)
        assert d["application"]["job_id"] == interview
        assert not d["application"]["applied_at"]
        assert d["origin"] == {"job_id": source, "title": "Engineer", "applied_at": 10}
        assert d["message_count"] == 2
        assert {m["id"] for m in inbox.list_mail(store, job_id=job)} == {"m0", "m1"}
        assert [e["label"] for e in d["timeline"]] == [
            "Applied",
            "Interview invitation",
            "Interview scheduled",
        ]
        assert d["timeline"][0]["detail"] == "Engineer"
        assert d["timeline"][-1]["at"] == 18
    assert len(inbox.list_mail(store)) == 3
    with store.tx(write=False) as db:
        assert jobs.application(db, source)["applied_at"] == 10
        assert not one(db, "SELECT 1 FROM proofs")
    with pytest.raises(Problem):
        history.connect_interview(store, other, interview)


def test_interview_cannot_be_attached_to_another_employer_or_unsent_job(store):
    source, _, interview = paths(store)
    with store.tx() as db:
        new = jobs.record_job(db, posting(333, company="Other Ltd"), trusted=False)[0]
        db.execute(
            "UPDATE applications SET applied_at=11,stage='applied',stopped=1 WHERE job_id=?", (new,)
        )
        db.execute("UPDATE applications SET applied_at=NULL WHERE job_id=?", (source,))
    for origin in (new, source, interview):
        with pytest.raises(Problem):
            history.connect_interview(store, origin, interview)
    assert not dashboard.application_detail(store, interview)["origin"]


def test_historical_status_does_not_promote_an_uncertain_attempt(store):
    configured(store)
    with store.tx() as db:
        job = jobs.record_job(db, posting(), trusted=False)[0]
        db.execute("UPDATE applications SET stopped=1,stage='awaiting_confirmation',attempted_at=50")
        db.execute(
            "INSERT INTO attempts VALUES('a',?,NULL,'uncertain','career_desk',50,50,NULL)", (job,)
        )
        db.execute("INSERT INTO legacy_imports VALUES('old','digest',1,'','{}')")
        db.execute(
            "INSERT INTO legacy_records VALUES('applications','a','digest','old',?,'history',?)",
            (job, dump(dict(status="applied", submission_state="manual", applied_at=50))),
        )
    d = dashboard.application_detail(store, job)
    assert d["application"]["display_applied_at"] == 50 and not d["application"]["applied_at"]
    assert d["timeline"] == [dict(at=50, label="Applied", detail="")]
    assert d["attempts"][0]["state"] == "uncertain" and not d["proofs"]


def test_repeated_and_retracted_decisions(store):
    source, _, _ = paths(store)
    with store.tx() as db:
        db.execute("INSERT INTO outcome_events(job_id,kind,at,active) VALUES(?,'offer',12,0)", (source,))
        for at in (50, 51):
            db.execute(
                "INSERT INTO outcome_events(job_id,kind,at) VALUES(?,'rejection',?)", (source, at)
            )
        db.execute("UPDATE applications SET stage='rejected' WHERE job_id=?", (source,))
    d = dashboard.application_detail(store, source)
    assert [e["label"] for e in d["timeline"]] == ["Applied", "Rejected"]


def test_interview_followup_attaches_to_current_role_without_proving_another_submission(
    store, monkeypatch
):
    from test_inbox import letter

    monkeypatch.setattr("jobbot.mail_rules._ATS_DOMAINS", ("board.example.test",))
    source, _, interview = paths(store)
    history.connect_interview(store, source, interview)
    with store.tx() as db:
        assert inbox.ingest(
            db,
            letter(
                11,
                "Interview invitation",
                "Example Works would like to schedule an interview. Requisition: 102",
                sender="jobs@board.example.test",
                thread_id="new",
            ),
        )
        assert inbox.ingest(
            db,
            letter(
                12,
                body="Thank you for applying to Example Works. Requisition: 102",
                sender="jobs@board.example.test",
                thread_id="new",
            ),
        )
    by_id = {m["id"]: m for m in inbox.list_mail(store)}
    assert by_id["m11"]["job_id"] == interview and not by_id["m11"]["review"]
    assert by_id["m12"]["review"] and by_id["m12"]["receipt_job_id"] is None
    detail = dashboard.application_detail(store, interview)
    assert not detail["proofs"] and not detail["application"]["applied_at"]
    assert any(
        e["kind"] == "interview" and e["at"] == by_id["m11"]["received_at"] for e in detail["outcomes"]
    )


def test_stale_dismissal_cannot_relink_or_clear_a_matching_message(store):
    from test_inbox import letter

    from jobbot import outcomes
    from jobbot.commands import dispatch

    source, _, _ = paths(store)
    with store.tx() as db:
        assert inbox.ingest(
            db,
            letter(
                20,
                "Application update",
                "We decided not to proceed with your application.",
                thread_id="none",
            ),
        )
    msg = next(m for m in inbox.list_mail(store) if m["id"] == "m20")
    assert msg["review"] and msg["job_id"] is None
    decision = {"message_id": "m20", "job_id": None, "category": msg["category"]}
    with pytest.raises(Problem):
        dispatch(store, "finish_mail_review", decision)
    with pytest.raises(Problem):
        dispatch(store, "finish_mail_review", decision | {"job_id": source}, owner=True)
    outcomes.link_message(store, "m20", source, "followup")
    with pytest.raises(Problem):
        dispatch(store, "finish_mail_review", decision, owner=True)
    assert inbox.list_mail(store, job_id=source)[0]["job_id"] == source


def test_unverified_past_attempt_is_kept_without_a_live_review_task(store):
    configured(store)
    with store.tx() as db:
        job = jobs.record_job(db, posting(), trusted=False)[0]
        db.execute("UPDATE applications SET stopped=1,stage='awaiting_confirmation'")
        db.execute(
            "INSERT INTO attempts VALUES('a',?,NULL,'uncertain','career_desk',50,50,NULL)", (job,)
        )
    assert dashboard.list_applications(store, view="attention")["total"] == 0
    assert dashboard.list_applications(store, view="archive")["total"] == 1
    assert dashboard.application_detail(store, job)["attempts"][0]["state"] == "uncertain"
    assert dashboard.get_daily_summary(store)["waiting"]["uncertain"] == 0


def test_original_milestones_survive_a_role_change_and_keep_their_own_decision(store):
    source, _, interview = paths(store)
    history.connect_interview(store, source, interview)
    with store.tx() as db:
        db.execute("INSERT INTO outcome_events(job_id,kind,at) VALUES(?,'assessment',11)", (source,))
        db.execute(
            "UPDATE mail_messages SET linked_by='career_desk',category='assessment',received_at=11 WHERE job_id=?",
            (source,),
        )
        db.execute("INSERT INTO outcome_events(job_id,kind,at) VALUES(?,'rejection',23)", (source,))
        db.execute("UPDATE applications SET stage='rejected',updated=23 WHERE job_id=?", (source,))
    for job in (source, interview):
        detail = dashboard.application_detail(store, job)
        assert detail["application"]["stage"] == "interview"
        assert [(e["label"], e["at"], e["detail"]) for e in detail["timeline"]] == [
            ("Applied", 10, "Engineer"),
            ("Assessment", 11, "Engineer"),
            ("Interview invitation", 12, ""),
            ("Interview scheduled", 18, ""),
            ("Rejected", 23, "Engineer"),
        ]
    assert dashboard.list_applications(store, view="rejected")["total"] == 0
    with store.tx() as db:
        db.execute("INSERT INTO outcome_events(job_id,kind,at) VALUES(?,'rejection',23)", (interview,))
        db.execute("UPDATE applications SET stage='rejected',updated=23 WHERE job_id=?", (interview,))
    (row,) = dashboard.list_applications(store, view="rejected")["items"]
    assert row["job_id"] == interview
    timeline = dashboard.application_detail(store, source)["timeline"]
    assert {e["detail"] for e in timeline if e["label"] == "Rejected"} == {"", "Engineer"}


def test_pending_interview_protects_a_role_until_it_is_safely_closed(store, monkeypatch):
    from test_fit_review import payload, warning
    from test_inbox import letter

    from jobbot import outcomes, shortlist

    monkeypatch.setattr("jobbot.mail_rules._ATS_DOMAINS", ("board.example.test",))
    job, _ = warning(store)
    with store.tx() as db:
        assert inbox.ingest(
            db,
            letter(
                51,
                "Interview invitation",
                "Example Works would like to schedule an interview. Requisition: 347",
                sender="jobs@board.example.test",
            ),
        )
    (mail,) = inbox.list_mail(store, review=True)
    assert mail["job_id"] == job and mail["category"] == "interview"
    with pytest.raises(Problem):
        outcomes.finish_mail_review(store, mail["id"], job, "interview")
    with pytest.raises(Problem):
        shortlist.continue_with_warning(store, **payload(store, job))
    assert dashboard.application_detail(store, job)["mail_pending"]
    assert not mail["can_acknowledge"]
    jobs.skip_job(store, job)
    (mail,) = inbox.list_mail(store, review=True)
    assert mail["can_acknowledge"]
    outcomes.finish_mail_review(store, mail["id"], job, "interview")
    assert inbox.list_mail(store, review=True) == []
    assert inbox.list_mail(store, job_id=job)[0]["category"] == "interview"
    saved = dashboard.application_detail(store, job)
    assert (
        saved["application"]["stage"] == "skipped" and not saved["proofs"] and not saved["mail_pending"]
    )
