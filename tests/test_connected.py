import json
import subprocess
import sys

import pytest
from test_inbox import letter

from jobbot import graph, inbox
from jobbot.commands import schemas
from jobbot.db import Problem


def local(*args, payload=None, ok=True):
    result = subprocess.run(
        [sys.executable, "-m", "jobbot", *args],
        input=None if payload is None else json.dumps(payload).encode(),
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == (0 if ok else 1), result.stderr
    return json.loads(result.stdout if ok else result.stderr)


def test_task_can_fetch_only_needed_schemas_without_disclosing_owner_tools():
    selected = local("tools", "get_work", "claim_task")
    full = schemas()
    assert list(selected) == ["claim_task", "get_work"]
    assert selected == {key: full[key] for key in selected}
    assert local("tools", "get_work", "save_profile", ok=False) == local(
        "tools", "missing_tool", ok=False
    )


def test_abbreviated_mail_review_keeps_owner_evidence_separate(store):
    body = "Ask about " + "a " * 225 + "reviewer@example.test " + "later " * 160
    with store.tx() as db:
        assert inbox.ingest(db, letter(1, "Interview request", body))
    (item,) = graph.get_work(store)
    claim = graph.claim_task(store, item["id"], "reviewer")
    view = inbox.review_mail_context(store, item["id"], claim["token"])
    assert view["truncated"] and len(view["excerpt"]) <= 600
    assert "reviewer" not in view["excerpt"] and "@" not in view["excerpt"]
    assert "body" not in view
    graph.report_task(store, item["id"], claim["token"], "complete", "Role missing from excerpt.")
    with pytest.raises(Problem):
        inbox.review_mail_context(store, item["id"], claim["token"])
    (owner,) = inbox.list_mail(store, review=True)
    assert owner["review_note"] == "Role missing from excerpt."
    assert owner["body"] == body
    assert owner["job_id"] is None


def test_daily_coordination_survives_fresh_connected_processes(store):
    from factory import configured, posting
    from test_network import candidate

    from jobbot import discovery, network, scheduler
    from jobbot.db import save_setting

    def call(tool, **kwargs):
        return local("tool", tool, "--stdin", payload=kwargs)

    def lease(item):
        claim = call("claim_task", node_id=item["id"], owner="researcher")
        return {"node_id": item["id"], "token": claim["token"]}

    configured(store, active=False)
    with store.tx() as db:
        save_setting(db, "catalog_loaded", True)
    scheduler.save_schedules(store, scheduler.Schedules(platforms=["linkedin"]))
    network.save_networking(
        store, network.Networking(technical_fields=["Data reliability"], target=1, search_limit=1)
    )

    daily = call("start_daily_search")
    assert daily["created"] and call("start_daily_search")["id"] == daily["id"]
    local_step = discovery.claim_search(store, "local")
    assert local_step["step"] == "rank_search"
    discovery.process(store, local_step, fetch=lambda _: pytest.fail("Unexpected network"))
    people = call("start_daily_networking")
    batch = {item["step"]: item for item in call("get_work")}
    task = lease(batch["supplement"])
    result = call("add_supplement", **task, postings=[posting()])
    assert result["added"] == 1
    call("report_task", **task, outcome="complete", note="Reviewed one synthetic opening.")
    plan = call("get_networking_targets", search_id=people["id"])
    research = lease(batch["research"])
    query = dict(
        search_id=people["id"],
        query_id=plan["next_queries"][0]["id"],
        token=research["token"],
        candidates=[candidate(1)],
    )
    recorded = call("save_contact_research", **query)
    assert recorded["ready"] == 1
    assert call("save_contact_research", **query)["ready"] == 1
    recap = call("get_daily_summary")
    assert recap["search"]["id"] == daily["id"]
    assert recap["networking"]["status"] == "target_reached"
    assert recap["today"]["drafts"] == recap["waiting"]["drafts"] == 1
    assert recap["today"]["sent"] == recap["today"]["attempted"] == 0
    assert not any(recap["enabled"].values())
    for value in ["example.com", "Example Contact", "Test Candidate", research["token"]]:
        assert value not in json.dumps(recap)
