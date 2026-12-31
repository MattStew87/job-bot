import pytest
from factory import configured, enable, posting
from test_discovery import drain
from test_hybrid_search import configure, decisions

from jobbot import activation, applications, browser, discovery, graph, intelligence, jobs, shortlist
from jobbot.commands import dispatch, schemas
from jobbot.db import Problem, dump, one, save_setting, setting
from jobbot.worker import Worker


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
                "policy": "compatible",
                "evidence": ["skills"],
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


def automatic(store):
    job, run = ranked(store, active=True)
    activation.authorize(store, "automatic", confirm=lambda phrase: phrase)
    return job, run


def test_waiting_daily_results_are_visible_but_cannot_queue_during_retry(store):
    job, run = automatic(store)
    with store.tx() as db:
        db.execute("UPDATE runs SET result=? WHERE id=?", (dump({"status": "waiting"}), run))
        assert not shortlist.authorized(db, job)
        shortlist.queue_automatic(db)
        assert jobs.application(db, job)["stage"] == "review"
    [item] = shortlist.get_shortlist(store, run)["jobs"]
    assert item["queue_issue"] and not item["automatic"]
    with store.tx() as db:
        db.execute("UPDATE runs SET result=? WHERE id=?", (dump({"status": "complete"}), run))
        assert shortlist.authorized(db, job)


def test_waiting_daily_results_cannot_be_continued(store):
    from test_fit_review import payload, warning

    job, run = warning(store)
    with store.tx() as db:
        db.execute("UPDATE runs SET result=? WHERE id=?", (dump({"status": "waiting"}), run))
    with pytest.raises(Problem, match="fit review"):
        shortlist.continue_with_warning(store, **payload(store, job))


def test_automatic_search_reaches_local_browser_within_target(store, monkeypatch):
    configure(store, daily_target=1, browser_hosts=["boards.example"])
    decisions(monkeypatch)
    for permission in ("applications", "automatic"):
        activation.authorize(store, permission, confirm=lambda phrase: phrase)
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting(i, arrangement="remote") for i in (10, 11)])
    [item] = shortlist.get_shortlist(store, run)["jobs"]
    launched = []
    monkeypatch.setattr(browser, "launch", lambda store, lease: launched.append(lease["subject"]))
    worker = Worker(store)
    try:
        worker.tick()
    finally:
        worker.pool.shutdown(wait=True)
    assert launched == [item["job_id"]]
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM nodes WHERE step='apply'")[0] == 1
        assert not one(db, "SELECT 1 FROM attempts")


def test_worker_queues_after_reassessment_once_and_rechecks_revocation(store):
    job, _ = automatic(store)
    worker = Worker(store)
    with store.tx() as db:
        rank = setting(db, "rank:" + job)
        save_setting(db, "rank:" + job, {**rank, "essential_gap": True})
        jobs.refresh_grade(db, job)
    worker.tick()
    with store.tx() as db:
        assert jobs.application(db, job)["stage"] == "review"
        save_setting(db, "rank:" + job, rank)
        jobs.refresh_grade(db, job)
    worker.tick()
    with store.tx(write=False) as db:
        assert jobs.application(db, job)["stage"] == "review"
    worker.next_housekeeping = 0
    worker.tick()
    Worker(store).tick()
    with store.tx(write=False) as db:
        assert jobs.application(db, job)["stage"] == "ready"
        assert one(db, "SELECT count(*) FROM nodes WHERE step='apply'")[0] == 1
        assert not one(db, "SELECT 1 FROM attempts")
        assert setting(db, "shortlist_approval:" + job) is None
    shortlist.revoke_shortlist(store, [job])
    with pytest.raises(Problem, match="shortlist"):
        applications.claim_application(store, job, "test")


def test_automatic_queue_preserves_referral_hold(store):
    job, _ = automatic(store)
    with store.tx() as db:
        rank = setting(db, "rank:" + job)
        save_setting(db, "rank:" + job, {**rank, "referral": "Ask a colleague"})
    Worker(store).tick()
    with store.tx(write=False) as db:
        app = jobs.application(db, job)
        assert app["stage"] == "held" and app["hold"] == "Ask a colleague"
        assert not one(db, "SELECT 1 FROM outreach_drafts")


def test_automatic_scan_passes_blocked_rows_and_wraps_to_revisit_them(store):
    first, _ = automatic(store)
    with store.tx() as db:
        rank = setting(db, "rank:" + first)
        for number in range(20):
            last, _ = jobs.record_job(db, posting(number + 100, company=f"Lab {number}"), trusted=True)
            stamp = intelligence.stamp(db, jobs.job_data(db, last))
            save_setting(db, "rank:" + last, {**rank, "stamp": stamp})
        db.execute("UPDATE runs SET control='complete'")
        db.execute("UPDATE documents SET approved=0")
        cursor = shortlist.queue_automatic(db)
        assert cursor and not one(db, "SELECT 1 FROM nodes WHERE step='apply'")
        db.execute("UPDATE documents SET approved=1")
        assert shortlist.queue_automatic(db, cursor) == 0
        assert jobs.application(db, last)["stage"] == "ready"
        assert jobs.application(db, first)["stage"] == "review"
        shortlist.queue_automatic(db)
        assert jobs.application(db, first)["stage"] == "ready"


def test_outside_target_exception_requires_current_individual_approval(store):
    job, run = automatic(store)
    [item] = shortlist.get_shortlist(store)["jobs"]
    with store.tx() as db:
        db.execute(
            "INSERT INTO search_hits VALUES(?,?,'outside_target',91,'eligible','{}','test',1)",
            (run, job),
        )
        save_setting(db, "shortlist_approval:" + job, "obsolete")
        assert not shortlist.authorized(db, job)
        assert not shortlist.snapshot(db)["jobs"]
        shortlist.queue_automatic(db)
        assert jobs.application(db, job)["stage"] == "review"
        save_setting(db, "shortlist_approval:" + job, item["revision"])
        assert shortlist.snapshot(db)["jobs"][0]["approved"]
        shortlist.queue_automatic(db)
        assert jobs.application(db, job)["stage"] == "ready"


@pytest.mark.parametrize(
    "block",
    [
        "automatic_off",
        "missing_policy",
        "missing_evidence",
        "guided_off",
        "permission_off",
        "revoked",
        "paused",
        "restored",
        "run_paused",
        "usage_pause",
        "review_required",
        "stopped",
        "attempt",
        "untrusted",
        "source_disabled",
        "host",
        "resume",
        "employer_limit",
        "stale",
    ],
)
def test_automatic_queue_leaves_blocked_openings_alone(store, block):
    job, run = automatic(store)
    with store.tx() as db:
        if block == "automatic_off":
            save_setting(db, "automatic_applications", False)
        elif block in {"missing_policy", "missing_evidence"}:
            rank = setting(db, "rank:" + job)
            rank.pop(block.removeprefix("missing_"))
            save_setting(db, "rank:" + job, rank)
        elif block == "guided_off":
            save_setting(db, "guided", False)
        elif block == "permission_off":
            save_setting(db, "permissions", {})
        elif block == "revoked":
            save_setting(db, "shortlist_approval:" + job, False)
        elif block in {"paused", "restored"}:
            save_setting(db, block, True)
        elif block == "run_paused":
            db.execute("UPDATE runs SET control='paused' WHERE id=?", (run,))
        elif block == "usage_pause":
            save_setting(db, "usage_pause:" + run, {"run_id": run})
        elif block in {"review_required", "stopped"}:
            db.execute(f"UPDATE applications SET {block}=1 WHERE job_id=?", (job,))
        elif block == "attempt":
            db.execute(
                "INSERT INTO attempts(id,job_id,state,stamp,created) VALUES('a',?,'uncertain','s',1)",
                (job,),
            )
        elif block == "resume":
            db.execute("UPDATE documents SET content=x'00'")
        elif block == "employer_limit":
            for number in (11, 12):
                other, _ = jobs.record_job(db, posting(number), trusted=True)
                db.execute("UPDATE applications SET applied_at=unixepoch() WHERE job_id=?", (other,))
        else:
            data = jobs.job_data(db, job)
            data.update(
                {
                    "untrusted": {"trusted_source": False},
                    "source_disabled": {"registration": "missing"},
                    "host": {"apply_url": "https://other.example/jobs/347"},
                    "stale": {"description": "Updated role."},
                }[block]
            )
            db.execute("UPDATE jobs SET data=? WHERE id=?", (dump(data), job))
            if block == "host":
                rank = setting(db, "rank:" + job)
                save_setting(db, "rank:" + job, {**rank, "stamp": intelligence.stamp(db, data)})
    Worker(store).tick()
    with store.tx(write=False) as db:
        assert jobs.application(db, job)["stage"] == "review"
        assert not one(db, "SELECT 1 FROM nodes WHERE step='apply'")
