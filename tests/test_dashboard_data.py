import json

import pytest
from factory import configured, posting, queued
from test_applications import claim, reserve
from test_outreach import drafts

from jobbot import applications as apps
from jobbot import dashboard, graph, knowledge, outcomes
from jobbot.commands import dispatch
from jobbot.db import Problem, one


def test_counts_are_distinct_current_and_contain_no_candidate_context(store):
    configured(store)
    job_id = queued(store)
    token = claim(store, job_id)
    attempt = reserve(store, job_id, token)
    apps.begin_dispatch(store, job_id, token, attempt)
    summary = dispatch(store, "get_daily_summary", {})
    assert (
        summary["today"]["confirmed"],
        summary["today"]["attempted"],
        summary["waiting"]["uncertain"],
    ) == (0, 1, 1)
    assert "Test Candidate" not in json.dumps(summary)
    apps.resolve_submission(store, job_id, "confirmed", "Owner verified receipt AB123", True)
    outcomes.set_outcome(store, job_id, "interview")
    outcomes.set_interview(store, job_id, "scheduled", "2027-05-02T12:00:00-05:00")
    drafts(store)
    summary = dashboard.get_daily_summary(store)
    assert summary["today"]["confirmed"] == summary["today"]["interviews"] == 1
    assert summary["waiting"]["drafts"] == 2
    assert summary["waiting"]["uncertain"] == 0
    assert summary["today"]["evaluated"] == 1
    assert "example.com" not in json.dumps(summary)
    data = dispatch(store, "overview", {}, owner=True)
    assert len(data["week"]) == 7 and data["week"][-1] == summary["today"]
    assert data["setup"]["resume"] and data["setup"]["preferences"]
    assert data["activity"]


def test_application_detail_is_owner_only_includes_frozen_proof_and_no_lease(store):
    configured(store)
    job_id = queued(store)
    token = claim(store, job_id)
    attempt = reserve(store, job_id, token)
    apps.begin_dispatch(store, job_id, token, attempt)
    apps.resolve_submission(store, job_id, "confirmed", "Owner verified receipt AB123", True)
    with pytest.raises(Problem):
        dispatch(store, "application_detail", {"job_id": job_id})
    with store.tx() as db:
        db.execute("DELETE FROM responses WHERE job_id=?", (job_id,))
    detail = dashboard.application_detail(store, job_id)
    assert detail["documents"][0]["name"] == "Resume.pdf"
    assert detail["attempts"][0]["answers"][0]["answer"] == "Test Candidate"
    assert detail["posting"]["description"] == posting()["description"]
    assert detail["proofs"][0]["detail"]["evidence"] == "Owner verified receipt AB123"
    assert token not in json.dumps(detail)
    assert detail["workflow"][-1]["state"] == "done"


def test_history_filters_sort_and_source_search(store):
    configured(store)
    first = queued(store)
    second = queued(store, 348, company="My Synthetic Company", source="careers")
    apps.resolve_submission(store, second, "confirmed", "Provider reference 1239876", True)
    outcomes.set_outcome(store, second, "interview")
    assert dashboard.list_applications(store, view="interview")["items"][0]["job_id"] == second
    assert dashboard.list_applications(store, view="confirmed_today")["total"] == 1
    assert dashboard.list_applications(store, view="evaluated_today")["total"] == 2
    assert dashboard.list_applications(store, search="348")["total"] == 1
    assert (
        dashboard.list_applications(store, search="synthetic")["items"][0]["company"]
        == "My Synthetic Company"
    )
    assert dashboard.list_applications(store, search="%")["total"] == 0
    assert dashboard.list_applications(store, employer="example works")["total"] == 1
    assert (
        dashboard.list_applications(store, sort="company", limit=1, offset=1)["items"][0]["job_id"]
        == second
    )
    assert dashboard.list_applications(store, view="in_progress")["items"][0]["job_id"] == first
    for name in ["sort", "view"]:
        with pytest.raises(Problem):
            dispatch(store, "list_applications", {name: "invalid"}, owner=True)


def test_grouped_questions_and_stale_browser_are_actionable(store):
    configured(store)
    for number in [347, 348]:
        job_id = queued(store, number)
        token = claim(store, job_id)
        apps.get_candidate_context(
            store, job_id, token, [knowledge.Field(prompt="Name a tool for dependency review")]
        )
        apps.record_application_progress(store, job_id, token, "questions")
    assert dashboard.get_daily_summary(store)["waiting"]["questions"] == 1
    job_id = queued(store, 349, company="West Coast Lab")
    claim(store, job_id)
    with store.tx() as db:
        db.execute("UPDATE nodes SET expires=0 WHERE subject=?", (job_id,))
        graph.expire(db)
        assert one(db, "SELECT state FROM nodes WHERE subject=?", (job_id,))[0] == "blocked"
    assert dashboard.get_daily_summary(store)["waiting"]["recovery"] == 1
    assert dashboard.list_applications(store, view="recovery")["items"][0]["job_id"] == job_id


def test_cancel_preserves_history_without_reporting_an_active_application(store):
    configured(store)
    job_id = queued(store)
    with store.tx(write=False) as db:
        run = one(db, "SELECT run_id FROM nodes WHERE subject=?", (job_id,))[0]
    graph.control_run(store, run, "cancel")
    assert dashboard.list_applications(store, view="in_progress")["total"] == 0
    assert dashboard.list_applications(store, view="all")["total"] == 1
    assert dashboard.list_applications(store, view="closed")["total"] == 1
    assert not graph.get_work(store)


def test_network_review_pages_bind_exact_items_and_today_count(store):
    from jobbot import outreach

    first, second = drafts(store)
    outreach.decline_outreach(store, first["id"], first["digest"])
    assert dashboard.outreach_page(store)["items"][0]["digest"] == second["digest"]
    assert dashboard.outreach_page(store, view="declined", search=first["name"])["total"] == 1
    assert (
        dashboard.outreach_page(store, view="today")["total"]
        == dashboard.get_daily_summary(store)["today"]["drafts"]
        == 2
    )
    with pytest.raises(Problem):
        dispatch(store, "outreach_page", {})


def test_network_review_selection_spans_pages_and_excludes_closed_or_changed_drafts(store):
    from jobbot import outreach

    first, *others = drafts(store, count=21)
    page = dashboard.outreach_page(store, limit=15, include_selection=True)
    assert len(page["items"]) == 15
    assert len(page["selection"]) == 21
    assert {d["digest"] for d in page["selection"]} == {d["digest"] for d in [first, *others]}
    outreach.decline_outreach(store, first["id"], first["digest"])
    edited = outreach.edit_outreach(
        store, others[0]["id"], others[0]["digest"], "Could we have a quick call?"
    )
    result = dashboard.outreach_page(store, view="today", offset=15, limit=15, include_selection=True)
    assert len(result["selection"]) == 20
    assert edited["digest"] in {d["digest"] for d in result["selection"]}
    assert first["id"] not in {d["id"] for d in result["selection"]}
    matching = dashboard.outreach_page(store, search=edited["recipient"], include_selection=True)
    assert [d["digest"] for d in matching["selection"]] == [edited["digest"]]


def test_daily_brief_uses_current_outcomes_and_omits_research_contacts_and_queries(store):
    from test_network import candidate, no_linkedin_profile, query

    from jobbot import network, scheduler

    configured(store)
    assert dashboard.get_daily_summary(store)["networking"] is None
    job_id = queued(store)
    apps.resolve_submission(store, job_id, "confirmed", "Owner verified receipt ABCD9876", True)
    outcomes.set_outcome(store, job_id, "offer")
    scheduler.save_schedules(store, scheduler.Schedules(networking=True))
    network.save_networking(
        store,
        network.Networking(
            target=4,
            search_limit=1,
            schools=["Example Institute"],
            technical_fields=["Data reliability"],
        ),
    )
    daily = network.start_daily_networking(store)
    details = network.get_networking_targets(store, daily["id"])
    query(store, details, [candidate(1), no_linkedin_profile(candidate(2, routes=[]))])
    recap = dispatch(store, "get_daily_summary", {})
    progress = recap["networking"]
    assert progress["status"] == "exhausted"
    assert (progress["found"], progress["ready"], progress["shortfall"]) == (2, 1, 3)
    assert progress["limit_reasons"] == ["search_limit"]
    assert recap["outcomes"] == {"offers": 1, "rejections": 0, "assessments": 0}
    assert recap["enabled"] == {"daily": False, "networking": True, "saic": False, "inbox": False}
    assert not any(
        part in json.dumps(recap)
        for part in (
            "Example Institute",
            "criteria",
            "next_queries",
            "example.com",
            "ABCD9876",
            "Test Candidate",
        )
    )
    with store.tx() as db:
        db.execute("UPDATE outcome_events SET active=0 WHERE job_id=? AND kind='offer'", (job_id,))
    assert dashboard.get_daily_summary(store)["outcomes"]["offers"] == 0


def test_activity_keeps_distinct_application_events_above_polling_noise(store):
    from jobbot.db import event

    configured(store)
    first = queued(store)
    with store.tx() as db:
        event(db, "receipt_confirmed", first)
        event(db, "mail_interview", first)
        event(db, "mail_interview", first)
        for _ in range(15):
            event(db, "mail_checked", "sync", received=0)
    recent = dispatch(store, "overview", {}, owner=True)["activity"]
    assert [(e["kind"], e["job_id"]) for e in recent[:2]] == [
        ("mail_interview", first),
        ("receipt_confirmed", first),
    ]
    assert all(e["kind"] != "mail_checked" for e in recent)
