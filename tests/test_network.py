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
        "message": {
            "body": f"Your {topic} talk caught my eye. Could we discuss your approach?",
            "subject": f"Question about {topic}"
            if routes is None
            or any(route.get("channel") in {"email", "professional_email"} for route in routes)
            else "",
        },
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


def no_linkedin_profile(person):
    return {
        **person,
        "linkedin_check": {
            "status": "profile_not_found",
            "reason": "Name and employer search returned no matching profile.",
            "source_url": "https://www.linkedin.com/search/results/people/",
        },
    }


def research_token(store, search):
    with store.tx(write=False) as db:
        token = db.execute("SELECT token FROM nodes WHERE id=?", (search["node_id"],)).fetchone()[0]
    return token or graph.claim_task(store, search["node_id"], "fixture")["token"]


def query(store, search, candidates):
    return network.save_contact_research(
        store, search["id"], search["next_queries"][0]["id"], candidates, research_token(store, search)
    )


def test_dot_supplies_exact_initial_copy_and_missing_message_rolls_back_query(store):
    search = network.start_networking_search(store, target=2, search_limit=1)
    first, second = candidate(1), candidate(2)
    message = {
        "subject": "Reliable pipelines",
        "body": "Your data reliability talk caught my eye. Could we discuss incident reviews?",
    }
    first["message"] = message
    del second["message"]
    with pytest.raises(Problem, match="Dot-written message"):
        query(store, search, [first, second])
    saved = network.get_networking_targets(store, search["id"])
    assert saved["found"] == saved["queries_completed"] == 0
    assert outreach.get_outreach_review(store) == []

    second["message"] = {"subject": "", "body": "Hi there."}
    with pytest.raises(Problem, match="subject"):
        query(store, search, [first, second])
    assert network.get_networking_targets(store, search["id"])["found"] == 0

    second["message"] = message
    result = query(store, search, [first, second])
    assert result["ready"] == 2
    draft = outreach.prepare_outreach(store, result["candidates"][0]["id"])
    assert (draft["subject"], draft["body"], draft["state"]) == (
        message["subject"],
        message["body"],
        "review",
    )


def test_connection_message_must_fit_the_verified_route(store):
    from test_contact_options import PROFILE

    search = network.start_networking_search(store, target=1, search_limit=1)
    route = {
        "channel": "linkedin_connection",
        "recipient": PROFILE,
        "evidence_url": PROFILE,
        "observation": "Connect from More menu",
        "verified": True,
        "free": True,
    }
    person = candidate(1, routes=[route])
    person["message"] = {"body": "a" * 191}
    with pytest.raises(Problem, match="190 characters"):
        query(store, search, [person])
    person["message"]["body"] = "I'd enjoy discussing your data reliability work."
    result = query(store, search, [person])
    draft = outreach.prepare_outreach(store, result["candidates"][0]["id"])
    assert draft["channel"] == "linkedin_connection" and draft["subject"] == ""
    assert draft["body"] == person["message"]["body"]


def test_eligible_prospect_without_route_requires_linkedin_fallback(store):
    search = network.start_networking_search(store, target=2, search_limit=1)
    person = candidate(2, routes=[])
    with pytest.raises(Problem, match="LinkedIn check"):
        query(store, search, [candidate(1), person])
    saved = network.get_networking_targets(store, search["id"])
    assert saved["found"] == saved["queries_completed"] == 0
    assert outreach.get_outreach_review(store) == []


def test_linkedin_fallback_uses_free_message_before_connect_and_records_blocked_access(store):
    search = network.start_networking_search(store, target=2, search_limit=1)
    person = candidate(1, routes=[])
    profile = "https://www.linkedin.com/in/example-contact-1"
    person["linkedin_check"] = {
        "status": "inspected",
        "source_url": profile,
        "observed_name": person["name"],
        "more_menu": "opened",
        "observations": [
            {"role": "button", "label": "More", "enabled": True},
            {"role": "menuitem", "label": "Message for free", "enabled": True},
            {"role": "menuitem", "label": "Connect", "enabled": True},
        ],
    }
    blocked = candidate(2, routes=[])
    blocked["linkedin_check"] = {
        "status": "unable_to_check",
        "reason": "The profile requires sign-in.",
        "source_url": "https://www.linkedin.com/in/example-contact-2",
    }
    result = dispatch(
        store,
        "save_contact_research",
        {
            "search_id": search["id"],
            "query_id": search["next_queries"][0]["id"],
            "candidates": [person, blocked],
            "token": research_token(store, search),
        },
    )
    assert result["ready"] == 1
    assert result["losses"]["linkedin_unable_to_check"] == 1
    first, second = result["candidates"]
    assert first["routes"][0]["channel"] == "linkedin_message"
    assert first["routes"][1]["channel"] == "linkedin_connection"
    assert first["linkedin_check"] == person["linkedin_check"]
    assert second["linkedin_check"] == blocked["linkedin_check"]
    assert outreach.get_outreach_review(store)[0]["state"] == "review"
    assert (
        network.save_contact_research(
            store, search["id"], search["next_queries"][0]["id"], [person, blocked], "replay"
        )
        == result
    )


def test_linkedin_fallback_requires_more_menu_and_prefers_connect_over_paid_messages(store):
    search = network.start_networking_search(store, target=2, search_limit=1)
    person = candidate(1, routes=[])
    person["linkedin_check"] = {
        "status": "inspected",
        "source_url": "https://www.linkedin.com/in/example-contact",
        "observed_name": person["name"],
        "more_menu": "absent",
        "observations": [
            {"role": "button", "label": "More", "enabled": True},
            {"role": "button", "label": "Send InMail", "enabled": True},
        ],
    }
    with pytest.raises(Problem, match="More menu"):
        query(store, search, [person])
    person["linkedin_check"]["more_menu"] = "opened"
    person["linkedin_check"]["observations"].append(
        {"role": "menuitem", "label": "Connect", "enabled": True}
    )
    unavailable = no_linkedin_profile(candidate(2, routes=[]))
    result = query(store, search, [person, unavailable])
    assert result["ready"] == 1 and result["losses"]["no_route"] == 1
    assert [route["channel"] for route in result["candidates"][0]["routes"]] == ["linkedin_connection"]
    assert result["candidates"][1]["linkedin_check"] == unavailable["linkedin_check"]
    assert outreach.get_outreach_review(store)[0]["channel"] == "linkedin_connection"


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
    route_failures = [no_linkedin_profile(candidate(i, routes=unsupported)) for i in range(20)]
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


def test_migration_preserves_previous_networking_query_replay_and_draft(store):
    search = network.start_networking_search(store, target=1, search_limit=1)
    person = candidate(1)
    before = query(store, search, [person])
    with store.tx() as db:
        db.execute("ALTER TABLE networking_candidates DROP COLUMN linkedin_check")
        db.execute("ALTER TABLE requirement_evidence DROP COLUMN clarification")
        db.execute("DROP INDEX interview_origin")
        db.execute("ALTER TABLE applications DROP COLUMN origin_job_id")
        db.execute("PRAGMA user_version=14")
    store = Store(store.root)
    after = network.save_contact_research(
        store, search["id"], search["next_queries"][0]["id"], [person], "replay"
    )
    assert after == before
    assert outreach.get_outreach_review(store)[0]["state"] == "review"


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
            "message": {
                "subject": f"Question about the {job['title']} opening",
                "body": "I saw your note about hiring for EX-10. What will your team focus on next?",
            },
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
            "observation": "Message for free from profile menu",
            "verified": True,
            "free": True,
        },
    ]
    paid = candidate(2)
    paid["routes"][0]["free"] = False
    paid = no_linkedin_profile(paid)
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
                "observation": "Message for free in More menu",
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
