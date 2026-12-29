import json

import pytest
from factory import posting
from test_discovery import drain
from test_guided_ranking import response, setup

from jobbot import discovery, intelligence, jobs, shortlist, sources
from jobbot.db import save_setting, setting


def decisions(monkeypatch, *, accept=True):
    batches = []

    def decide(store, run, prompt, schema):
        jobs = json.loads(prompt.removeprefix(intelligence.INSTRUCTIONS))["jobs"]
        batches.append(jobs)
        return {
            "jobs": [
                dict(response()["jobs"][0], index=j["index"], score=84 if accept else 30) for j in jobs
            ]
        }

    monkeypatch.setattr(intelligence, "decide", decide)
    return batches


def configure(store, **updates):
    setup(store)
    with store.tx() as db:
        save_setting(db, "preferences", {**setting(db, "preferences"), **updates})


def test_full_pool_before_grading_and_no_spend_on_irrelevant_jobs(store, monkeypatch):
    configure(store, excluded_title_terms=["Senior"])
    for index in range(14):
        sources.save_source(
            store,
            sources.Source(
                name=f"Board{index}",
                locator=f"board{index}",
                kind="greenhouse",
                enabled=index < 13,
                trusted=True,
            ),
        )
    calls = decisions(monkeypatch)
    seen = []

    def fetch(board):
        seen.append(board["name"])
        if board["name"] == "Test":
            return [
                posting(i, title="Senior Systems Engineer", arrangement="remote") for i in range(1, 602)
            ]
        if board["name"] == "Board12":
            return [posting(602, company="Small Lab", arrangement="remote")]
        return [posting(700 + int(board["name"][5:]), title="Office Receptionist")]

    run = discovery.start_daily_search(store)["id"]
    drain(store, fetch)
    result = discovery.get_search_results(store, run)
    assert len(seen) == 14 and "Board13" not in seen
    assert result["received"] == result["screened"] == 614
    assert result["qualified"] == result["assessed"] == 1
    assert result["truncated"] == 0
    assert [[j["company"] for j in batch] for batch in calls] == [["Small Lab"]]
    assert shortlist.get_shortlist(store)["jobs"][0]["company"] == "Small Lab"


def test_interleave_employers_and_stop_at_target_after_a_batch(store, monkeypatch):
    configure(store, daily_target=2)
    calls = decisions(monkeypatch)
    run = discovery.start_daily_search(store)["id"]
    drain(
        store,
        lambda _: [
            posting(i, company="Large Lab" if i < 25 else "Small Lab", arrangement="remote")
            for i in range(1, 26)
        ],
    )
    result = discovery.get_search_results(store, run)
    assert len(calls) == 1
    assert len({j["company"] for j in calls[0][:2]}) == 2
    assert result["qualified"] == 2
    assert result["screened"] == 25 and result["assessed"] == 4
    assert len(shortlist.get_shortlist(store)["jobs"]) == 2


def test_keep_looking_when_first_batch_fails_and_sample_related_titles(store, monkeypatch):
    configure(store, daily_target=1, roles=["Data Engineer"])
    calls = decisions(monkeypatch, accept=False)
    run = discovery.start_daily_search(store)["id"]
    drain(
        store,
        lambda _: [
            *[posting(i, title="Data Engineer", arrangement="remote") for i in range(1, 9)],
            *[
                posting(
                    i,
                    title="Software Developer",
                    arrangement="remote",
                    description="Build data pipelines and ETL services.",
                )
                for i in range(9, 49)
            ],
        ],
    )
    result = discovery.get_search_results(store, run)
    titles = [j["title"] for batch in calls for j in batch]
    assert titles.count("Data Engineer") == 8
    assert 0 < titles.count("Software Developer") < 40
    assert result["qualified"] == 0
    assert result["assessed"] == len(titles)
    assert not shortlist.get_shortlist(store)["jobs"]


def test_explicit_office_choice_reaches_codex_without_allowing_other_offices(store, monkeypatch):
    configure(store)
    calls = decisions(monkeypatch)
    run = discovery.start_daily_search(store)["id"]
    drain(
        store,
        lambda _: [
            posting(81, arrangement="hybrid", location="Sample City, ZZ or Elsewhere, ZZ"),
            posting(82, arrangement="hybrid", location="New Sample City, ZZ"),
            posting(83, arrangement="hybrid", location="Sample City, XY"),
        ],
    )
    assert [[j["location"] for j in batch] for batch in calls] == [["Sample City, ZZ or Elsewhere, ZZ"]]
    assert discovery.get_search_results(store, run)["qualified"] == 1


def test_quota_resume_keeps_prior_batch_and_does_not_refetch(store, monkeypatch):
    from jobbot import signed_codex

    configure(store)
    seen = []

    def decide(prompt, schema, override):
        batch = json.loads(prompt.removeprefix(intelligence.INSTRUCTIONS))["jobs"]
        seen.append([j["company"] for j in batch])
        if len(seen) == 2:
            raise signed_codex.UsagePause("Buffer reached", overridable=True)
        return {"jobs": [dict(response()["jobs"][0], index=j["index"]) for j in batch]}

    monkeypatch.setattr(signed_codex, "ask", decide)
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting(i, company=f"Lab {i}", arrangement="remote") for i in range(1, 7)])
    assert shortlist.get_shortlist(store)["usage_pause"]["overridable"]
    assert len(shortlist.get_shortlist(store)["jobs"]) == 4
    shortlist.override_usage_pause(store, run)
    drain(store, lambda _: (_ for _ in ()).throw(AssertionError("Repeated a source read")))
    assert [len(batch) for batch in seen] == [4, 2, 2]
    assert len(shortlist.get_shortlist(store)["jobs"]) == 6
    assert discovery.get_search_results(store, run)["qualified"] == 6
    assert discovery.get_search_results(store, run)["duplicates"] == 0


@pytest.mark.parametrize(
    "changed", [{"closed": True}, {"arrangement": "onsite", "location": "Elsewhere, ZZ"}]
)
def test_board_updates_invalidate_prior_shortlist_even_when_screened_out(store, monkeypatch, changed):
    configure(store)
    calls = decisions(monkeypatch)
    opening = posting(91, arrangement="remote")
    discovery.start_daily_search(store)
    drain(store, lambda _: [opening])
    [first] = shortlist.get_shortlist(store)["jobs"]
    with store.tx() as db:
        discovery.start_search(db, "daily", "2099-01-01")
    drain(store, lambda _: [{**opening, **changed}])
    assert not shortlist.get_shortlist(store)["jobs"]
    assert len(calls) == 1
    with store.tx(write=False) as db:
        assert jobs.job_data(db, first["job_id"]).get("arrangement") == changed.get(
            "arrangement", "remote"
        )


def test_aliases_and_backend_duties_survive_screening(store, monkeypatch):
    configure(store, roles=["Software Engineer", "Backend Engineer"])
    calls = decisions(monkeypatch)
    discovery.start_daily_search(store)
    drain(
        store,
        lambda _: [
            posting(i, title=title, arrangement="remote", description="Build REST APIs.")
            for i, title in enumerate(
                ["SWE", "Software Developer", "API Engineer", "Back-end Engineer"], 1
            )
        ],
    )
    assert sum(map(len, calls)) == 4


def test_multiple_links_to_the_same_job_do_not_fill_the_shortlist(store, monkeypatch):
    configure(store, daily_target=2)
    calls = decisions(monkeypatch)
    run = discovery.start_daily_search(store)["id"]
    drain(
        store,
        lambda _: [
            *[
                posting(
                    i,
                    requisition="",
                    arrangement="remote",
                    description="Build and maintain the observability platform that powers our distributed compute services.",
                )
                for i in range(1, 5)
            ],
            posting(5, arrangement="remote", description="Build tools for simulation."),
        ],
    )
    result = discovery.get_search_results(store, run)
    assert result["qualified"] == 2
    assert sum(map(len, calls)) == 2
    assert result["duplicates"] == 3
