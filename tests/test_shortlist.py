import pytest
from factory import configured, enable, posting

from jobbot import activation, graph, intelligence, jobs, shortlist
from jobbot.commands import dispatch, schemas
from jobbot.db import Problem, dump, one, save_setting, setting


def ranked(store, *, active=False, **extra):
    resume_id = configured(store, active=active)
    with store.tx() as db:
        save_setting(db, "guided", True)
        run_id, _ = graph.start(db, "daily", "synthetic", {})
        job_id, _ = jobs.record_job(db, posting(**extra), trusted=True)
        save_setting(
            db,
            "rank:" + job_id,
            {
                "run_id": run_id,
                "score": 91,
                "essential_gap": False,
                "stamp": intelligence.stamp(db, jobs.job_data(db, job_id)),
                "reason": "Relevant systems work",
                "gaps": ["Rust"],
                "resume_id": resume_id,
                "resume_digest": one(db, "SELECT digest FROM documents WHERE id=?", (resume_id,))[0],
                "resume_name": "Resume.pdf",
                "networking_score": 10,
                "referral": "",
            },
        )
    return job_id, run_id


def test_owner_approval_with_permissions_off_can_be_queued_later(store):
    job, run = ranked(store)
    assert "approve_shortlist" not in schemas()
    (item,) = shortlist.get_shortlist(store, run)["jobs"]
    assert item["job_id"] == job and item["score"] == 91 and item["gaps"] == ["Rust"]
    with pytest.raises(Problem, match="restricted"):
        dispatch(store, "approve_shortlist", {"selections": {job: item["revision"]}})
    with store.tx(write=False) as db:
        assert not shortlist.authorized(db, job)
    result = shortlist.approve_shortlist(store, {job: item["revision"]})
    assert result["approved"] == [job] and result["queued"] == {}
    with store.tx(write=False) as db:
        assert shortlist.authorized(db, job) and jobs.application(db, job)["stage"] == "review"
    assert shortlist.queue_approved_jobs(store)["queued"] == {}
    enable(store)
    assert shortlist.queue_approved_jobs(store)["queued"] == {job: "ready"}


def test_exact_approval_rejects_changes_and_revocation(store):
    job, _ = ranked(store, active=True)
    (item,) = shortlist.get_shortlist(store)["jobs"]
    with store.tx() as db:
        data = jobs.job_data(db, job)
        data["description"] += " Updated duties."
        db.execute("UPDATE jobs SET data=? WHERE id=?", (dump(data), job))
    with pytest.raises(Problem, match="changed"):
        shortlist.approve_shortlist(store, {job: item["revision"]})
    assert not shortlist.get_shortlist(store)["jobs"]
    with store.tx() as db:
        rank = setting(db, "rank:" + job)
        rank["stamp"] = intelligence.stamp(db, data)
        save_setting(db, "rank:" + job, rank)
    (item,) = shortlist.get_shortlist(store)["jobs"]
    shortlist.approve_shortlist(store, {job: item["revision"]})
    with store.tx(write=False) as db:
        assert shortlist.authorized(db, job)
    assert shortlist.revoke_shortlist(store, [job])["revoked"] == [job]
    with store.tx(write=False) as db:
        assert not shortlist.authorized(db, job)
    assert not shortlist.queue_approved_jobs(store)["queued"]


def test_excludes_archived_manual_repost_and_unranked_jobs(store):
    job, _ = ranked(store)
    jobs.skip_job(store, job)
    with store.tx() as db:
        manual, _ = jobs.record_job(db, posting(12, manual=True), trusted=True)
        duplicate, _ = jobs.record_job(db, posting(13, possible_repost=True), trusted=True)
        jobs.record_job(db, posting(14), trusted=True)
        rank = setting(db, "rank:" + job)
        for excluded in (manual, duplicate):
            save_setting(db, "rank:" + excluded, rank)
    assert shortlist.get_shortlist(store)["jobs"] == []


def test_automatic_application_opt_in_and_pause_override_are_scoped(store):
    job, run = ranked(store, active=True)
    with store.tx() as db:
        save_setting(
            db,
            "usage_pause:" + run,
            {"run_id": run, "reason": "20% left", "overridable": True, "resets_at": None},
        )
        assert not shortlist.authorized(db, job)
    activation.authorize(store, "automatic", confirm=lambda phrase: phrase)
    with store.tx() as db:
        assert shortlist.authorized(db, job)
    shortlist.revoke_shortlist(store, [job])
    with store.tx(write=False) as db:
        assert not shortlist.authorized(db, job)
    assert "override_usage_pause" not in schemas()
    with pytest.raises(Problem):
        shortlist.override_usage_pause(store, "other")
    shortlist.override_usage_pause(store, run)
    with store.tx() as db:
        assert setting(db, "usage_override:" + run) is True
        db.execute("UPDATE runs SET control='complete' WHERE id=?", (run,))
    with pytest.raises(Problem):
        shortlist.override_usage_pause(store, run)
