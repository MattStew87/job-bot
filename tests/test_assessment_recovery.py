import json
from types import SimpleNamespace

import pytest
from factory import posting
from jsonschema import Draft202012Validator
from test_discovery import drain
from test_guided_ranking import response, setup

from jobbot import discovery, intelligence, shortlist, signed_codex
from jobbot.db import Problem, Store, one, setting


def answer(index=0, **changes):
    return dict(response()["jobs"][0], index=index, **changes)


def completed(rows):
    return SimpleNamespace(
        status=SimpleNamespace(value="completed"),
        items=[],
        final_response=json.dumps({"jobs": rows}),
    )


def test_assessment_schema_requires_exact_count_and_opening_specific_evidence(store, monkeypatch):
    batch = [("a", {"opening_evidence": {"opening-a": {}}}), ("b", {})]
    valid = {"jobs": [answer(1), answer(0, evidence=["opening-a"])]}

    def decide(_store, _run, _prompt, schema):
        validator = Draft202012Validator(schema)
        validator.validate(valid)
        assert not validator.is_valid({"jobs": [answer()]})
        for row in [
            answer(1, evidence=["opening-a"]),
            answer(1, evidence=["invented"]),
            answer(1, gaps=[""]),
            answer(2),
        ]:
            assert not validator.is_valid({"jobs": [answer(), row]})
        return valid

    monkeypatch.setattr(intelligence, "decide", decide)
    results = intelligence.request(store, "run", batch, {"skills": ["Python"]}, {})
    assert results["a"].evidence == ["opening-a"]


@pytest.mark.parametrize("fault", ["missing", "duplicate", "evidence", "field"])
def test_retry_asks_only_for_unverified_rows_and_reindexes(store, monkeypatch, fault):
    setup(store)
    batches = []

    def ask(prompt, schema, override):
        assert not override
        batch = json.loads(prompt.removeprefix(intelligence.INSTRUCTIONS))["jobs"]
        batches.append([item["company"] for item in batch])
        if len(batches) == 1:
            rows = {
                "missing": [answer(2), answer(0)],
                "duplicate": [answer(1), answer(1), answer(0)],
                "evidence": [answer(2), answer(1, evidence=["invented"]), answer()],
                "field": [answer(2), answer(1, score=101), answer()],
            }[fault]
        else:
            rows = [answer(item["index"]) for item in batch]
        return signed_codex._decision(completed(rows), schema)

    monkeypatch.setattr(signed_codex, "ask", ask)
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting(i, company=f"Lab {i}") for i in range(3)])
    assert batches[1:] == [batches[0][1:] if fault == "duplicate" else batches[0][1:2]]
    result = discovery.get_search_results(store, run)
    assert result["status"] == "complete" and result["assessed"] == 3


@pytest.mark.parametrize("fault", ["unverified", "quota", "service", "tool"])
def test_partial_rank_survives_pause_and_reuses_only_verified_work(store, monkeypatch, fault):
    setup(store)
    batches = []

    def ask(prompt, schema, override):
        assert not override
        batch = json.loads(prompt.removeprefix(intelligence.INSTRUCTIONS))["jobs"]
        batches.append([item["company"] for item in batch])
        if len(batches) == 1:
            return {"jobs": [answer(i) for i in range(4)]}
        if len(batches) == 2:
            return {"jobs": [answer(0), answer(1, evidence=["invented"])]}
        if fault == "quota":
            raise signed_codex.UsagePause("Limit reached", 2000000000)
        if fault == "service":
            raise Problem("private synthetic details")
        if fault == "tool":
            result = completed([answer()])
            result.items.append(SimpleNamespace(root=SimpleNamespace(type="commandExecution")))
            return signed_codex._decision(result, schema)
        return {"jobs": [answer(evidence=["invented"])]}

    monkeypatch.setattr(signed_codex, "ask", ask)
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting(i, company=f"Lab {i}") for i in range(6)])
    assert list(map(len, batches)) == [4, 2, 1]
    result = discovery.get_search_results(store, run)
    assert result["status"] == "waiting" and result["assessed"] == 5 and result["deferred"] == 1
    assert batches[-1][0] not in {job["company"] for job in result["jobs"]}
    with store.tx(write=False) as db:
        assert one(db, "SELECT count(*) FROM settings WHERE name LIKE 'assessment:%'")[0] == 5
        assert not setting(db, "usage_override:" + run)
        assert not one(db, "SELECT 1 FROM nodes WHERE step='apply'")
    pause = shortlist.get_shortlist(store, run)["usage_pause"]
    assert not pause["overridable"]
    if fault == "quota":
        assert pause["resets_at"] == 2000000000 and not pause["retryable"]
        return
    assert pause["retryable"] and "private" not in pause["reason"]
    if fault == "unverified":
        assert "evidence" in pause["reason"]
    if fault == "tool":
        assert "non-text" in pause["reason"]
    shortlist.retry_assessment(store, run)

    def resume(prompt, schema, override):
        assert not override
        batch = json.loads(prompt.removeprefix(intelligence.INSTRUCTIONS))["jobs"]
        assert [job["company"] for job in batch] == batches[-1]
        return response()

    monkeypatch.setattr(signed_codex, "ask", resume)
    drain(Store(store.root), lambda _: pytest.fail("Repeated successful read"))
    assert discovery.get_search_results(store, run)["assessed"] == 6


def test_non_text_turn_never_gets_an_automatic_retry(store, monkeypatch):
    setup(store)
    calls = []

    def tool(*args, **kwargs):
        calls.append(True)
        result = completed([answer()])
        result.items.append(SimpleNamespace(root=SimpleNamespace(type="commandExecution")))
        return signed_codex._decision(result, args[1])

    monkeypatch.setattr(signed_codex, "ask", tool)
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting()])
    assert calls == [True]
    assert "non-text" in shortlist.get_shortlist(store, run)["usage_pause"]["reason"]


def test_lost_lease_prevents_cache_and_retry(store, monkeypatch):
    setup(store)
    calls = []

    def expire(*args, **kwargs):
        calls.append(True)
        with store.tx() as db:
            db.execute("UPDATE nodes SET expires=0 WHERE step='rank_search'")
        return {"jobs": [answer()]}

    monkeypatch.setattr(signed_codex, "ask", expire)
    discovery.start_daily_search(store)
    fetch = discovery.claim_search(store, "test")
    discovery.process(store, fetch, fetch=lambda _: [posting(1), posting(2)])
    lease = discovery.claim_search(store, "test")
    discovery.process(store, lease)
    assert calls == [True]
    with store.tx(write=False) as db:
        assert not one(db, "SELECT 1 FROM settings WHERE name LIKE 'assessment:%'")
        assert not one(db, "SELECT 1 FROM search_hits")


@pytest.mark.parametrize("bad", ['{"jobs":[],"jobs":[]}', '{"jobs":', '{"jobs":[],"extra":1}'])
def test_malformed_envelope_gets_only_one_retry_without_publishing(store, monkeypatch, bad):
    setup(store)
    calls = []

    def malformed(prompt, schema, override):
        calls.append(override)
        result = completed([])
        result.final_response = bad
        return signed_codex._decision(result, schema)

    monkeypatch.setattr(signed_codex, "ask", malformed)
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting()])
    assert calls == [False, False]
    assert not discovery.get_search_results(store, run)["jobs"]
    assert "format" in shortlist.get_shortlist(store, run)["usage_pause"]["reason"]
