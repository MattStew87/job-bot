import pytest
from factory import posting
from test_discovery import drain, source_setup

from jobbot import discovery, jobs
from jobbot.db import Problem, one, save_setting, setting


def setup(store):
    source_setup(
        store,
        "Test",
        arrangements=["remote"],
        locations=["Sample City, ZZ"],
        apply_with_missing_terms=True,
    )
    with store.tx() as db:
        save_setting(db, "guided", True)
        save_setting(db, "local_exceptions", ["Sample City, ZZ"])
        save_setting(
            db, "resume_tracks", {"general": setting(db, "resume"), "ai": setting(db, "resume")}
        )


def response(*args, **kwargs):
    return {
        "jobs": [
            {
                "index": 0,
                "score": 84,
                "reason": "Relevant simulation work.",
                "resume": "general",
                "gaps": [],
                "interest": 42,
                "experience": 28,
                "company": 12,
                "essential_gap": False,
                "evidence": ["skills"],
            }
        ]
    }


def test_guided_discovery_returns_ranked_recommendations_only(store, monkeypatch):
    setup(store)
    from jobbot import intelligence

    calls = []

    def run(*args):
        calls.append(args)
        return response()

    monkeypatch.setattr(intelligence, "decide", run)
    run_id = discovery.start_daily_search(store)["id"]
    drain(
        store,
        lambda _: [
            posting(location="Sample City, ZZ", arrangement="hybrid"),
            posting(42, arrangement="onsite", location="Different City, ZZ"),
        ],
    )
    result = discovery.get_search_results(store, run_id)
    assert len(calls) == 1
    assert result["qualified"] == 1
    hit = result["jobs"][0]
    assert hit["route"] == "review" and hit["score"] == 84
    with store.tx() as db:
        jid = hit["job_id"]
        rank = setting(db, "rank:" + jid)
        assert rank["networking_score"] == 82
        assert jobs.refresh_grade(db, jid)["score"] == 84
        assert not one(db, "SELECT 1 FROM nodes WHERE step='apply'")
        assert jobs.application(db, jid)["stage"] == "review"
        with pytest.raises(Problem):
            jobs.queue_application(db, jid)


@pytest.mark.parametrize(
    "score,connection,held", [(79, True, False), (80, True, True), (95, False, False)]
)
def test_guided_referral_requires_both(score, connection, held):
    result = {"guided": True, "score": score, "referral": "Existing contact" if connection else ""}
    prefs = {"priority_companies": ["Example Works"], "referral_companies": [], "hold_score": 90}
    assert bool(jobs.hold_reason(posting(), result, prefs)) == held
