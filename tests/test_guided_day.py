"""Connected rehearsal. No external requests, employer accounts or live deliveries."""

import base64
import io

import pytest
from factory import enable, posting
from pypdf import PdfWriter
from test_browser_flow import FORM, IDENTITY
from test_discovery import drain, source_setup
from test_guided_ranking import response
from test_inbox import Mailbox, letter
from test_network import candidate, query

from jobbot import (
    applications,
    browser,
    config,
    dashboard,
    discovery,
    graph,
    guided,
    inbox,
    jobs,
    network,
    outreach,
    shortlist,
    signed_codex,
)
from jobbot.db import Problem, Store, now, one, setting


def setup(store):
    source_setup(store, "Research", route="browser", apply_with_missing_terms=True)
    with store.tx(write=False) as db:
        general = setting(db, "resume")
    pdf = PdfWriter()
    pdf.add_blank_page(width=210, height=115)
    stream = io.BytesIO()
    pdf.write(stream)
    ai = config.add_document(store, "Implementation.pdf", base64.b64encode(stream.getvalue()).decode())[
        "id"
    ]
    config.approve_document(store, ai, True)
    guided.configure_guided(store, ai, general, ["Test College"], ["Example Works"], [], [])
    return {"ai": ai, "general": general}


def test_import_and_usage_recovery(store, monkeypatch):
    setup(store)
    calls = []

    def stub(prompt, schema, override):
        calls.append(override)
        if not override:
            raise signed_codex.UsagePause("Buffer reached", now() + 3600, overridable=True)
        return response()

    monkeypatch.setattr(signed_codex, "ask", stub)
    job = jobs.import_job(store, posting())["job_id"]
    jobs.import_job(store, posting())
    drain(store, None)
    pause = shortlist.get_shortlist(store)["usage_pause"]
    assert pause and pause["overridable"] and calls == [False]
    shortlist.override_usage_pause(store, pause["run_id"])
    drain(Store(store.root), None)
    [item] = shortlist.get_shortlist(store)["jobs"]
    assert item["job_id"] == job and calls == [False, True]
    assert item["queue_issue"] and not item["approved"]

    def hard(prompt, schema, override):
        assert not override
        raise signed_codex.UsagePause("No usage", now() + 3600)

    monkeypatch.setattr(signed_codex, "ask", hard)
    jobs.import_job(store, posting(478))
    drain(store, None)
    pause = shortlist.get_shortlist(store)["usage_pause"]
    assert not pause["overridable"]
    with pytest.raises(Problem):
        shortlist.override_usage_pause(store, pause["run_id"])


@pytest.mark.browser
def test_rehearse_guided_day(store, chromium, monkeypatch):
    tracks = setup(store)
    companies = ["Example Works", "AI Labs", "Sample Tools"]
    calls = []

    def decide(prompt, schema, override):
        assert not override
        calls.append(prompt)
        return {
            "jobs": [
                {
                    **response()["jobs"][0],
                    "index": i,
                    "score": 90 - i,
                    "resume": "ai" if i == 0 else "general",
                }
                for i in range(3)
            ]
        }

    monkeypatch.setattr(signed_codex, "ask", decide)
    with store.tx() as db:
        run = discovery.start_search(db, "daily", dashboard.period(db)["date"])["id"]
    assert discovery.start_daily_search(store)["id"] == run
    drain(
        store,
        lambda _: [
            posting(347 + i, company=c, employer_domain="example.test") for i, c in enumerate(companies)
        ],
    )
    items = shortlist.get_shortlist(store, run)["jobs"]
    assert len(items) == 3 and len(calls) == 1
    assert [x["resume_id"] for x in items] == [tracks["ai"], tracks["general"], tracks["general"]]
    tasks = guided.research_shortlist(store, run)["tasks"]
    assert len(tasks) == 3
    guided.research_shortlist(store, run)
    with store.tx(write=False) as db:
        assert one(db, "select count(*) from networking_searches")[0] == 3
    leases = [graph.claim_task(store, t["node_id"], "agent") for t in tasks]
    assert len({x["token"] for x in leases}) == 3
    for i in (0, 2):
        search = network.get_networking_targets(store, tasks[i]["search_id"])
        person = candidate(i, company=companies[i])
        person["relationship"] = "referral"
        person["evidence"][0].update(
            kind="company", excerpt=f"Data reliability at {companies[i]}. Referral program."
        )
        if i == 2:
            person["evidence"][0]["excerpt"] += " Happy to refer for this role."
        saved = query(store, search, [person])
        cid = saved["candidates"][0]["id"]
        if i == 0:
            with pytest.raises(Problem):
                guided.suggest_referral(store, items[i]["job_id"], cid)
        else:
            guided.suggest_referral(store, items[i]["job_id"], cid)
    assert len(outreach.get_outreach_review(store)) == 2
    items = shortlist.get_shortlist(store, run)["jobs"]
    assert items[0]["contacts"][0]["state"] == "review"
    assert items[2]["next_step"] == "review_referral"
    first, second, third = [x["job_id"] for x in items]
    approvals = {x["job_id"]: x["revision"] for x in items}
    assert not shortlist.approve_shortlist(store, approvals)["queued"]
    enable(store)
    assert shortlist.queue_approved_jobs(store)["queued"] == {
        first: "ready",
        second: "ready",
        third: "held",
    }
    with store.tx() as db:
        left, right = [applications.take(db, j, "browser", "local") for j in (first, second)]
        files = {
            key: one(db, "select content from documents where id=?", (v,))[0]
            for key, v in tracks.items()
        }
    applications.record_application_progress(store, first, left["token"], "release")
    store = Store(store.root)
    sent = []
    for i, lease in [(1, right), (0, None)]:
        if not lease:
            with store.tx() as db:
                lease = applications.take(db, first, "browser", "local")

        def fixture(route, i=i, **request):
            assert route.request.url == posting(347 + i)["url"]
            if route.request.method == "POST":
                sent.append(request["post_data"])
                route.fulfill(
                    status=200,
                    content_type="text/html",
                    body=IDENTITY.replace("347", str(347 + i)).replace("Example Works", companies[i])
                    + ("<p>Application submitted.</p>" if i else "<p>Checking</p>")
                    + "</main>",
                )
            else:
                page = FORM[: FORM.index("<label>Start window")] + FORM[FORM.index("<label>Résumé") :]
                route.fulfill(
                    status=200,
                    content_type="text/html",
                    body=page.replace("347", str(347 + i)).replace("Example Works", companies[i]),
                )
            return 200

        result = browser.execute(store, lease, chromium, transport=fixture, wait_ms=150)
        assert result["stage"] == ("applied" if i else "awaiting_confirmation")
        assert files["general" if i else "ai"] in sent[-1]
    with store.tx() as db, pytest.raises(Problem):
        applications.take(db, first, "retry", "local")
    inbox.sync_once(store, client=Mailbox([([letter(3), letter(3)], "21")]))
    assert len(sent) == 2 and len(calls) == 1
    assert applications.inspect_application(store, first)["stage"] == "applied"
    assert dashboard.get_daily_summary(store)["today"] == dashboard.overview(store)["today"]
    assert dashboard.list_applications(store, view="pipeline")["total"] == 2
    with store.tx(write=False) as db:
        assert not setting(db, "permissions").get("outreach")
        assert one(db, "SELECT count(*) FROM proofs")[0] == 2


def test_only_claimed_mail_exceptions_use_a_model_and_never_supply_proof(store, monkeypatch):
    setup(store)
    prompts = []

    def answer(prompt, schema, override):
        prompts.append(prompt)
        return {"category": "receipt"}

    monkeypatch.setattr(signed_codex, "ask", answer)
    with store.tx() as db:
        inbox.ingest(
            db,
            letter(
                1, "Recruiter", "Contact recruiting@example.test regarding https://example.test/jobs/1"
            ),
        )
    assert not prompts
    task = graph.claim_task(store, graph.get_work(store)[0]["id"], "investigator")
    for _ in range(2):
        result = guided.review_ambiguous_mail(store, task["id"], task["token"])
        assert result == {"suggestion": "receipt", "requires_review": True}
    assert len(prompts) == 1 and "@" not in prompts[0] and "https:" not in prompts[0]
    assert inbox.list_mail(store, review=True)[0]["job_id"] is None
    with store.tx(write=False) as db:
        assert not one(db, "SELECT 1 FROM proofs")


def test_real_rehearsal_contract_with_stubbed_provider(store, monkeypatch):
    from tools.guided_check import check

    def answer(prompt, schema, override):
        if "citations" in schema["properties"]:
            return {
                "answer": "I built a Python retrieval service.",
                "status": "supported",
                "citations": ["projects:0"],
            }
        return {
            "jobs": [
                {
                    **response()["jobs"][0],
                    "index": i,
                    "resume": "ai" if i == 0 else "general",
                    "policy": "excluded" if i == 2 else "compatible",
                    "essential_gap": i == 3,
                }
                for i in range(4)
            ]
        }

    monkeypatch.setattr(signed_codex, "ask", answer)
    check(store)


def test_parallel_usage_pauses_are_independent(store, monkeypatch):
    from jobbot import intelligence

    setup(store)
    with store.tx() as db:
        runs = [graph.start(db, "assessment", str(i), {})[0] for i in range(2)]

    def pause(prompt, schema, override):
        if not override:
            raise signed_codex.UsagePause("Buffer", now() + 600, overridable=True)
        return {"ok": True}

    monkeypatch.setattr(signed_codex, "ask", pause)
    for run in runs:
        with pytest.raises(intelligence.Deferred):
            intelligence.decide(store, run, "fixture", {})
    for run in runs:
        assert shortlist.get_shortlist(store, run)["usage_pause"]["run_id"] == run
        shortlist.override_usage_pause(store, run)
        assert intelligence.decide(store, run, "fixture", {})["ok"]
    assert not shortlist.get_shortlist(store)["usage_pause"]


def test_resume_preferences_remain_independent_of_global_selection(store, monkeypatch):
    from jobbot import intelligence
    from jobbot.commands import schemas

    tracks = setup(store)
    assert config.candidate_settings(store)["resume_tracks"] == tracks
    assert "set_resume_tracks" not in schemas()
    monkeypatch.setattr(intelligence, "decide", response)
    discovery.start_daily_search(store)
    drain(store, lambda _: [posting()])
    [item] = shortlist.get_shortlist(store)["jobs"]
    enable(store)
    config.approve_document(store, tracks["ai"], True)
    assert shortlist.get_shortlist(store)["jobs"][0]["revision"] == item["revision"]
    with store.tx(write=False) as db:
        assert config.authorized(db)
    guided.set_resume_tracks(store, tracks["general"], tracks["ai"])
    with store.tx(write=False) as db:
        assert not config.authorized(db)
    assert not shortlist.get_shortlist(store)["jobs"]
    drain(store, None)
    [new] = shortlist.get_shortlist(store)["jobs"]
    assert new["resume_id"] == tracks["ai"] and not new["approved"]
    config.approve_document(store, tracks["ai"], False)
    with pytest.raises(Problem):
        guided.set_resume_tracks(store, tracks["ai"], tracks["general"])


def test_one_review_can_trust_only_named_openings_without_granting_permission(store, monkeypatch):
    from jobbot import intelligence

    setup(store)
    monkeypatch.setattr(intelligence, "decide", response)
    first, second = [jobs.import_job(store, posting(i))["job_id"] for i in (777, 778)]
    drain(store, None)
    listed = {x["job_id"]: x for x in shortlist.get_shortlist(store)["jobs"]}
    assert listed[first]["requires_trust"] and listed[first]["destination"] == "boards.example"
    selection = {first: listed[first]["revision"]}
    with pytest.raises(Problem):
        shortlist.approve_shortlist(store, selection)
    assert not shortlist.approve_shortlist(store, selection, trust_selected=True)["queued"]
    with store.tx(write=False) as db:
        assert jobs.job_data(db, first)["owner_reviewed"]
        assert not jobs.job_data(db, second)["trusted_source"]
        assert not config.authorized(db)
    enable(store)
    assert shortlist.queue_approved_jobs(store)["queued"] == {first: "ready"}


@pytest.mark.parametrize("mode", ["tool", "unavailable", "invalid"])
def test_failed_batch_waits_for_explicit_retry_without_refetch(store, monkeypatch, mode):
    setup(store)

    def fail(*args, **kwargs):
        if mode == "invalid":
            return {"jobs": []}
        raise Problem(
            "Codex returned a non-text-only decision." if mode == "tool" else "Model unavailable."
        )

    monkeypatch.setattr(signed_codex, "ask", fail)
    run = discovery.start_daily_search(store)["id"]
    drain(store, lambda _: [posting()])
    pause = shortlist.get_shortlist(store, run)["usage_pause"]
    assert pause["retryable"] and not pause["overridable"]
    with pytest.raises(Problem):
        shortlist.override_usage_pause(store, run)
    monkeypatch.setattr(signed_codex, "ask", response)
    shortlist.retry_assessment(store, run)
    drain(Store(store.root), lambda _: pytest.fail("Repeated successful read"))
    assert len(shortlist.get_shortlist(store, run)["jobs"]) == 1
    assert not shortlist.get_shortlist(store, run)["usage_pause"]
