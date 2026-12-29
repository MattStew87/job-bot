from datetime import UTC, datetime

import pytest
from factory import configured, queued
from test_network import candidate, no_linkedin_profile

from jobbot import graph, jobs, network, outreach, scheduler, system
from jobbot.commands import dispatch
from jobbot.db import Problem, Store, one


def test_daily_networking_uses_one_shared_trigger_and_owner_settings(store):
    day = datetime(2026, 7, 3, 13, 0, tzinfo=UTC)
    assert not scheduler.due(store, at=day)
    params = {"networking": {"technical_fields": ["Data reliability"], "target": 4}}
    with pytest.raises(Problem, match="restricted"):
        dispatch(store, "save_networking", params)
    dispatch(store, "save_networking", params, owner=True)
    with pytest.raises(Problem, match="Invalid"):
        dispatch(store, "save_networking", {"networking": {"time_limit": 0}}, owner=True)
    scheduler.save_schedules(store, scheduler.Schedules(networking=True, timezone="UTC"))
    assert not scheduler.due(store, at=day.replace(hour=9))
    launched = scheduler.due(store, at=day)
    assert len(launched) == 1
    assert not scheduler.due(store, at=day)
    assert network.get_networking_targets(store)[0]["target"] == 4
    with store.tx() as db:
        assert not network.daily(db, "2026-07-03")["created"]
    assert len(graph.get_work(store)) == 1


def test_search_claim_is_exclusive_and_decline_replenishes_until_exhausted(store):
    search = network.start_networking_search(store, target=1, search_limit=2)
    (task,) = graph.get_work(store)
    assert task["step"] == "research" and task["subject"] == search["id"]
    lease = graph.claim_task(store, task["id"], "dot")
    token = lease["token"]
    with pytest.raises(Problem):
        graph.report_task(store, task["id"], token, "complete", "Only checked a menu")

    def save(token):
        return network.save_contact_research(
            store, search["id"], search["next_queries"][0]["id"], [candidate(4)], token
        )

    with pytest.raises(Problem):
        save("wrong")
    system.set_pause(store, True)
    with pytest.raises(Problem):
        save(token)
    system.set_pause(store, False)
    assert save(token)["status"] == "target_reached"
    assert not graph.get_work(store)
    (draft,) = outreach.get_outreach_review(store)
    outreach.decline_outreach(store, draft["id"], draft["digest"])
    store = Store(store.root)
    (again,) = graph.get_work(store)
    assert again["subject"] == search["id"]
    result = network.get_networking_targets(store, search["id"])
    token = graph.claim_task(store, again["id"], "dot")["token"]
    assert (
        network.save_contact_research(store, search["id"], result["next_queries"][0]["id"], [], token)[
            "status"
        ]
        == "exhausted"
    )
    assert not graph.get_work(store)


def test_job_hold_and_research_end_independently(store):
    configured(store, referral_companies=["Example Works"])
    job_id = queued(store)
    (task,) = graph.get_work(store)
    assert task["step"] == "research"
    lease = graph.claim_task(store, task["id"], "dot")
    result = network.get_networking_targets(store, task["subject"])
    assert result["job_id"] == job_id
    assert result["criteria"]["job"]["requisition"] == "347"
    assert result["next_queries"][0]["lane"] == "hiring_manager"
    with store.tx() as db:
        db.execute("UPDATE networking_searches SET deadline=created WHERE id=?", (result["id"],))
        network.retire_searches(db)
        assert jobs.application(db, job_id)["hold"]
        assert one(db, "SELECT control FROM runs WHERE id=?", (lease["run_id"],))[0] == "complete"
    assert not graph.get_work(store)
    jobs.release_hold(store, job_id)
    assert graph.get_work(store)[0]["step"] == "apply"


def test_owner_can_hold_one_queued_job_and_release_it(store):
    configured(store)
    job_id = queued(store)
    search = jobs.hold_application(store, job_id, "A teammate offered to introduce me.")
    assert search["job_id"] == job_id
    assert [task["step"] for task in graph.get_work(store)] == ["research"]
    jobs.release_hold(store, job_id)
    assert {"apply", "research"} == {task["step"] for task in graph.get_work(store)}
    running = next(task for task in graph.get_work(store) if task["step"] == "apply")
    with store.tx() as db:
        assert graph.claim(db, "worker", route="dot", node_id=running["id"])
    with pytest.raises(Problem):
        jobs.hold_application(store, job_id, "Another option")


def test_invented_topic_and_partial_address_do_not_become_drafts(store):
    search = network.start_networking_search(store)
    person = candidate(160)
    person["evidence"][0]["topic"] = "Published breakthrough"
    other = candidate(161)
    other["routes"][0]["observation"] = "Listed as contact Xcontact161@example.com"
    other = no_linkedin_profile(other)
    token = graph.claim_task(store, search["node_id"], "fixture")["token"]
    result = network.save_contact_research(
        store, search["id"], search["next_queries"][0]["id"], [person, other], token
    )
    assert result["ready"] == 0
    assert result["losses"]["missing_evidence"] == 1
    assert result["losses"]["unverified_route"] == 1


def test_an_opening_link_is_not_evidence_that_someone_manages_the_position(store):
    configured(store)
    job_id = queued(store)
    search = network.start_networking_search(store, job_id)
    url = search["criteria"]["job"]["url"]

    def manager(index, excerpt):
        return {
            **candidate(index),
            "relationship": "hiring_manager",
            "evidence": [
                {
                    "kind": "opening",
                    "scope": job_id,
                    "topic": "Systems Engineer",
                    "excerpt": excerpt,
                    "url": url,
                }
            ],
        }

    people = [
        manager(1, "See this job our company posted."),
        manager(2, "I'm not the hiring manager for this role."),
        manager(3, "I'm hiring a Systems Engineer for my team at Example Works."),
    ]
    token = graph.claim_task(store, search["node_id"], "fixture")["token"]
    result = network.save_contact_research(
        store, search["id"], search["next_queries"][0]["id"], people, token
    )
    assert result["ready"] == 1
    assert result["candidates"][0]["name"] == people[-1]["name"]


def test_unpaid_only_rule_survives_manual_route_labels(store):
    search = network.start_networking_search(store)
    route = {
        "channel": "linkedin_message",
        "recipient": "https://www.linkedin.com/in/example-menu",
        "evidence_url": "https://www.linkedin.com/in/example-menu",
        "verified": True,
        "free": True,
        "observation": "Message with Premium InMail",
    }
    token = graph.claim_task(store, search["node_id"], "fixture")["token"]
    person = candidate(9, routes=[route])
    person["linkedin_check"] = {
        "status": "inspected",
        "source_url": route["evidence_url"],
        "observed_name": person["name"],
        "more_menu": "absent",
        "observations": [{"role": "button", "label": "Send InMail", "enabled": True}],
    }
    result = network.save_contact_research(
        store, search["id"], search["next_queries"][0]["id"], [person], token
    )
    assert result["losses"]["paid_route"] == 1
