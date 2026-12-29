import pytest

from jobbot import graph, network, outreach
from jobbot.commands import dispatch, schemas
from jobbot.db import Problem, Store, save_setting


def candidate(index, *, topic="Data reliability", routes=None, company="Example Works"):
    profile = f"https://example.com/people/{index}"
    address = f"contact{index}@example.com"
    return {
        "name": f"Example Contact {index}",
        "company": company,
        "profiles": [profile],
        "evidence": [
            {"kind": "professional", "topic": topic, "excerpt": f"Speaker on {topic}.", "url": profile}
        ],
        "routes": routes
        if routes is not None
        else [
            {
                "channel": "professional_email",
                "recipient": address,
                "evidence_url": profile,
                "observation": f"Listed as professional contact: {address}",
                "verified": True,
                "free": True,
            }
        ],
    }


def research_token(store, search):
    with store.tx(write=False) as db:
        token = db.execute("SELECT token FROM nodes WHERE id=?", (search["node_id"],)).fetchone()[0]
    return token or graph.claim_task(store, search["node_id"], "fixture")["token"]


def query(store, search, candidates):
    return network.save_contact_research(
        store, search["id"], search["next_queries"][0]["id"], candidates, research_token(store, search)
    )


def test_dot_can_correct_evidence_kind_before_spending_a_query(store):
    search = network.start_networking_search(store, target=1, search_limit=1)
    person = candidate(0)
    payload = {
        "search_id": search["id"],
        "query_id": search["next_queries"][0]["id"],
        "candidates": [person],
        "token": research_token(store, search),
    }
    person["evidence"][0]["kind"] = "technical_field"
    with pytest.raises(Problem, match="evidence.0.kind"):
        dispatch(store, "save_contact_research", payload)
    schema = schemas()["save_contact_research"]["$defs"]["ResearchEvidence"]
    assert set(schema["properties"]["kind"]["enum"]) == network.EVIDENCE_KINDS
    person["evidence"][0]["kind"] = "technical_fields"
    result = dispatch(store, "save_contact_research", payload)
    assert result["queries_completed"] == result["ready"] == 1


def test_diverse_search_keeps_replenishing_without_credits_and_reports_losses(store):
    with store.tx() as db:
        save_setting(
            db,
            "networking",
            {
                "schools": ["Example Institute"],
                "technical_fields": ["Data reliability"],
                "job_families": ["Data Engineer"],
                "professional_interests": ["Source stewardship"],
            },
        )
    search = network.start_networking_search(store, trigger="session-1", target=1, search_limit=4)
    assert search["criteria"]["cost_limit"] == 0
    assert search["criteria"]["hunter_job_specific_only"] is True
    assert network.start_networking_search(store, trigger="session-1")["id"] == search["id"]
    lanes = {item["lane"] for item in search["next_queries"]}
    assert len(lanes) == 3

    unsupported = [{"channel": "unknown", "verified": True, "free": True}]
    route_failures = [candidate(i, routes=unsupported) for i in range(20)]
    weak_fit = [candidate(i, topic="Different field") for i in range(20, 40)]
    absent_evidence = [{**candidate(i), "evidence": []} for i in range(40, 60)]
    result = query(store, search, [*route_failures, *weak_fit, *absent_evidence])
    assert result["found"] == 60
    assert all(
        result["losses"][stage] == 20
        for stage in ("unrecognized_route", "below_fit", "missing_evidence")
    )
    assert result["ready"] == 0
    assert result["shortfall"] == 1
    assert result["status"] == "searching"
    assert result["next_queries"]

    reopened = Store(store.root)
    assert network.get_networking_targets(reopened, search["id"]) == result
    recovered = query(reopened, result, [candidate(0)])
    assert recovered["status"] == "target_reached"
    assert recovered["ready"] == 1 and recovered["next_queries"] == []
    draft = outreach.prepare_outreach(reopened, recovered["candidates"][0]["id"])
    assert draft["recipient"] == "contact0@example.com"
    assert "Data reliability" in draft["body"]
    assert draft["state"] == "review"
    with pytest.raises(Problem, match="already completed"):
        network.save_contact_research(store, result["id"], result["next_queries"][0]["id"], [], "replay")


def test_budget_exhaustion_and_identical_replay(store, monkeypatch):
    search = network.start_networking_search(store, target=2, search_limit=1, candidate_limit=1)
    query_id = search["next_queries"][0]["id"]
    with pytest.raises(Problem, match="budget"):
        query(store, search, [candidate(1), candidate(2)])
    result = query(store, search, [])
    assert result["status"] == "exhausted"
    assert result["limit_reasons"] == ["search_limit"]
    assert result["shortfall"] == 2
    assert network.save_contact_research(store, search["id"], query_id, [], "replay") == result
    timed = network.start_networking_search(store, target=1, time_limit=30)
    monkeypatch.setattr(network, "now", lambda: timed["deadline"])
    result = network.get_networking_targets(store, timed["id"])
    assert result["status"] == "exhausted" and result["limit_reasons"] == ["time_limit"]
    with pytest.raises(Problem, match="no longer available"):
        query(store, timed, [candidate(1)])


def test_job_specific_prioritizes_exact_manager_and_ignores_generic_contacts(store):
    job = {
        "company": "Example Works",
        "title": "Data Engineer",
        "requisition": "EX-10",
        "url": "https://example.com/jobs/10",
    }
    with store.tx() as db:
        search = network.begin_search(
            db, job_id="example-job", trigger="hold:example-job", job=job, target=5
        )
    assert [item["lane"] for item in search["next_queries"]] == ["hiring_manager"]
    assert "EX-10" in search["next_queries"][0]["terms"]
    contacts = [
        {
            **candidate(1),
            "relationship": "hiring_manager",
            "evidence": [
                {
                    "kind": "opening",
                    "topic": "Example Works opening",
                    "scope": "EX-10",
                    "excerpt": "I am the hiring manager for opening EX-10 at Example Works.",
                    "url": "https://example.com/jobs/10",
                }
            ],
        },
        {
            **candidate(2),
            "relationship": "hiring_manager",
            "evidence": [
                {
                    "kind": "opening",
                    "topic": "Different Example Works role",
                    "scope": "EX-12",
                    "excerpt": "I am the hiring manager for EX-12 at Example Works.",
                    "url": "https://example.com/jobs/12",
                }
            ],
        },
        {
            **candidate(3),
            "relationship": "team_member",
            "evidence": [
                {
                    "kind": "company",
                    "topic": "Data reliability",
                    "excerpt": "Data Engineering team at Example Works.",
                    "url": "https://example.com/teams/data",
                }
            ],
        },
        {
            **candidate(4),
            "relationship": "hiring_manager",
            "evidence": [
                {
                    "kind": "opening",
                    "topic": "Example Works",
                    "scope": "example-job",
                    "excerpt": "Works on reporting at Example Works.",
                    "url": "https://example.com/people/4",
                }
            ],
        },
    ]
    result = query(store, search, contacts)
    assert result["ready"] == 2
    assert result["losses"]["below_fit"] == 2
    assert [item["name"] for item in result["candidates"][:2]] == [
        contacts[0]["name"],
        contacts[2]["name"],
    ]
    assert result["next_queries"][0]["lane"] == "team"
    assert job["title"] in outreach.prepare_outreach(store, result["candidates"][0]["id"])["subject"]


def test_free_routes_menu_options_and_exact_duplicate_identities(store):
    profile = "https://example.com/people/first"
    linked_in = "https://www.linkedin.com/in/example-contact"
    search = network.start_networking_search(store, target=8)
    first = candidate(1)
    first["profiles"] = [profile, f"{linked_in}/?trk=sample"]
    first["routes"] += [
        {
            "channel": "Connect",
            "recipient": linked_in,
            "evidence_url": linked_in,
            "observation": "Connect from More menu",
            "verified": True,
            "free": True,
        },
        {
            "channel": "LinkedIn direct message",
            "recipient": linked_in,
            "evidence_url": linked_in,
            "observation": "Message from profile menu",
            "verified": True,
            "free": True,
        },
    ]
    paid = candidate(2)
    paid["routes"][0]["free"] = False
    duplicate_profile = {**candidate(3), "profiles": ["https://linkedin.com/in/EXAMPLE-CONTACT"]}
    duplicate_email = candidate(4)
    duplicate_email["routes"][0]["recipient"] = "CONTACT1@EXAMPLE.COM"
    duplicate_email["routes"][0]["observation"] = "Verified address contact1@example.com"
    same_name = {**candidate(5), "name": first["name"]}
    via_menu = candidate(
        6,
        routes=[
            {
                "channel": "linkedin_direct_message",
                "recipient": "https://www.linkedin.com/in/example-menu",
                "evidence_url": "https://www.linkedin.com/in/example-menu",
                "observation": "Message in More menu",
                "verified": True,
                "free": True,
            }
        ],
    )
    result = query(store, search, [first, paid, duplicate_profile, duplicate_email, same_name, via_menu])
    assert result["ready"] == 3
    assert result["losses"]["duplicate"] == 2 and result["losses"]["paid_route"] == 1
    assert [route["channel"] for route in result["candidates"][0]["routes"]] == [
        "email",
        "linkedin_message",
        "linkedin_connection",
    ]
    assert any(
        item["routes"] and item["routes"][0]["channel"] == "linkedin_message"
        for item in result["candidates"]
    )


def test_dot_contract_uses_typed_research_and_excludes_owner_tools(store):
    search = dispatch(store, "start_networking_search", {"target": 1})
    payload = {
        "token": research_token(store, search),
        "search_id": search["id"],
        "query_id": search["next_queries"][0]["id"],
        "candidates": [candidate(1)],
    }
    assert dispatch(store, "save_contact_research", payload)["ready"] == 1
    for private in (
        "approve_outreach",
        "edit_outreach",
        "get_outreach_review",
        "reserve_outreach_dispatch",
    ):
        assert private not in schemas()
        with pytest.raises(Problem, match="restricted"):
            dispatch(store, private, {})
