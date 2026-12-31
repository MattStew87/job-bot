import json
from email.utils import formatdate

import pytest
from factory import configured

from jobbot import discovery, readers, sources
from jobbot.db import now, one, save_setting

BOARD = "https://example.com/careers"


def careers(pages, **options):
    return readers.fetch_source(
        dict(name="Example", kind="careers", locator=BOARD, trusted=False, **options),
        reader=pages.__getitem__,
    )


def test_greenhouse_legacy_link_must_identify_the_same_posting():
    row = {"title": "Engineer", "id": 123, "absolute_url": "http://example.com/jobs?gh_jid=123"}

    def reader(_):
        return json.dumps({"jobs": [row], **row})

    source = dict(kind="greenhouse", name="Example", locator="example")
    (job,) = readers.fetch_source(source, reader=reader)
    assert job["url"] == "https://example.com/jobs?gh_jid=123"
    imported = readers.import_posting("https://job-boards.greenhouse.io/example/jobs/123", reader=reader)
    assert imported["url"] == job["url"]
    for url in [
        "http://example.com/jobs?gh_jid=124",
        "http://example.com/jobs/123",
        "http://example.com:80/jobs?gh_jid=123",
        "http://example.com/jobs?gh_jid=123&gh_jid=124",
        "http://example.com/jobs?gh_jid=123&access_token=test",
    ]:
        row["absolute_url"] = url
        with pytest.raises(ValueError):
            readers.fetch_source(source, reader=reader)


def test_job_xml_merges_country_variants_but_rejects_a_partial_job():
    def row(country, title="Developer"):
        return f"""<job><title>{title}</title><url>{BOARD}/123</url>
        <company>Example</company><country>{country}</country><remotetype>Fully remote</remotetype>
        <description><![CDATA[<p>Create APIs.</p>]]></description></job>"""

    def read(xml):
        return readers.fetch_source(
            dict(kind="rss", name="Example", locator=BOARD), reader=lambda _: f"<source>{xml}</source>"
        )

    (job,) = read(row("CA") + row("US"))
    assert job["description"] == "Create APIs."
    assert job["location"] == "CA · US" and job["arrangement"] == "remote"
    for invalid in ["", row("CA") + "<job/>", row("CA") + row("US", "Writer")]:
        with pytest.raises(ValueError):
            read(invalid)


def test_absence_of_postings_requires_explicit_empty_state():
    assert careers({BOARD: "<h2>Open roles</h2><p>No open roles right now.</p>"}) == []
    for html in [
        "<p>Company overview</p>",
        "<script>No open roles right now.</script>",
        "<p>No results found</p>",
        "<p>Skip to jobs search results</p><div>No results found</div><p>Footer</p>",
    ]:
        with pytest.raises(readers.ReadError, match="readable"):
            careers({BOARD: html})


def test_tabbed_careers_validate_each_role_and_never_return_a_partial_page():
    links = '<a data-careers-tab="dev" href="/careers/dev">Developer</a>'
    article = """<article data-careers-role id="dev" data-title="Developer">
        <h2>Developer</h2><p>Build APIs.</p></article>"""
    selector = "a[data-careers-tab]"
    (job,) = careers({BOARD: links + article}, link_selector=selector)
    assert job["title"] == "Developer" and job["url"] == BOARD + "/dev"
    assert "Build APIs." in job["description"]
    more = '<a data-careers-tab="pm" href="/careers/pm">PM</a>'
    with pytest.raises(readers.ReadError):
        careers({BOARD: links + more + article}, link_selector=selector)


def test_unstructured_posting_requires_single_title_duties_and_application_instructions():
    detail = BOARD + "/dev"
    body = """<h1>Developer</h1><p>Location: Anywhere</p>
        <h2>Required Qualifications:</h2><p>Build and test APIs using Python and SQL.</p>
        <p>To apply, email the hiring team with your resume and a code sample.</p>"""
    pages = {BOARD: '<a href="/careers/dev">Developer</a>', detail: body}
    (job,) = careers(pages)
    assert job["title"] == "Developer" and job["location"] == "Anywhere"
    assert job["url"] == detail and "Python" in job["description"]
    with pytest.raises(ValueError):
        readers.import_posting(detail, reader=pages.__getitem__)
    for invalid in [body + "<h1>Another</h1>", "<h1>Developer</h1>", body.split("To apply")[0]]:
        with pytest.raises(readers.ReadError):
            careers({**pages, detail: invalid})


def test_careers_accept_www_alias_only_for_same_structured_posting():
    detail = BOARD + "/dev"
    data = {"@type": "JobPosting", "title": "Developer", "url": "https://www.example.com/careers/dev"}

    def read():
        return careers(
            {
                BOARD: '<a href="/careers/dev">Developer</a>',
                detail: f'<script type="application/ld+json">{json.dumps(data)}</script>',
            }
        )

    assert read()[0]["url"] == detail
    data["url"] += "ops"
    with pytest.raises(readers.ReadError):
        read()


@pytest.mark.parametrize(
    ("header", "delay"), [("120", 120), ("bad", 60), (None, 60), ("date", 90), ("86400", None)]
)
def test_rate_limit_waits_without_holding_worker_or_exposing_text(store, monkeypatch, header, delay):
    started = now()
    if header == "date":
        header = formatdate(started + delay, usegmt=True)

    class Response:
        status = 429
        headers = {"Retry-After": header}

        def close(self):
            pass

    monkeypatch.setattr(readers, "_resolve", lambda _: ["93.184.216.34"])
    monkeypatch.setattr(readers.urllib3.HTTPSConnectionPool, "urlopen", lambda *_a, **_kw: Response())
    configured(store, active=False)
    with store.tx() as db:
        save_setting(db, "catalog_loaded", True)
    sources.save_source(
        store, sources.Source(kind="careers", name="Example", locator=BOARD, enabled=True)
    )
    discovery.start_daily_search(store)
    lease = discovery.claim_search(store, "test")
    discovery.process(store, lease)
    with store.tx() as db:
        node = one(db, "SELECT * FROM nodes WHERE id=?", (lease["id"],))
        if delay is None:
            assert node["state"] == "failed" and "429" in node["reason"]
            return
        assert node["state"] == "retry" and started + delay <= node["due"] <= now() + delay
        assert "429" in node["reason"] == one(db, "SELECT failure FROM sources")[0]
        db.execute("UPDATE nodes SET due=0 WHERE id=?", (lease["id"],))
        monkeypatch.setattr(sources, "now", lambda: node["due"] + 1)

    def fail(_):
        raise readers.ReadError("private input " + BOARD)

    discovery.process(store, discovery.claim_search(store, "test"), fetch=fail)
    with store.tx(write=False) as db:
        node = one(db, "SELECT * FROM nodes WHERE id=?", (lease["id"],))
        assert (
            node["state"] == "failed" and "private" not in node["reason"] and BOARD not in node["reason"]
        )
        assert not one(db, "SELECT 1 FROM search_batches")


def test_explicit_hiring_round_closed_does_not_publish_stale_jobs():
    page = """<h2>Open roles</h2><p>Our November hiring round is closed.
        Leave your email and we'll tell you first when the next round opens.</p>
        <a href="/careers/dev">Developer</a>"""
    body = "<h1>Developer</h1><p>Our November hiring round is closed.</p>"
    assert careers({BOARD: page, BOARD + "/dev": body}) == []


def test_markup_without_structure_cannot_enter_a_trusted_batch():
    pages = {
        BOARD: '<a href="/careers/dev">Developer</a>',
        BOARD + "/dev": """
        <h1>Developer</h1><h2>Responsibilities</h2><p>Build our Python API.</p>
        <h3>Requirements</h3><p>Five years of experience.</p><h2>Apply for This Role</h2>""",
    }
    with pytest.raises(readers.ReadError):
        readers.fetch_source(
            dict(name="Example", kind="careers", locator=BOARD, trusted=True),
            reader=pages.__getitem__,
        )
    assert len(careers(pages)) == 1


def test_explicit_role_sections_without_block_level_headings():
    detail = BOARD + "/dev"
    body = """<h1>Developer</h1><p>Build and test APIs using Python and SQL.</p>
        <div><strong>What we need</strong>Experience with REST APIs and testing.</div>
        <p>To apply, email the hiring team with your resume and a code sample.</p>"""
    (job,) = careers({BOARD: '<a href="/careers/dev">Developer</a>', detail: body})
    assert job["title"] == "Developer"


def test_explicit_count_and_incomplete_job_links_fail_closed():
    detail = BOARD + "/dev"
    posting = '<script type="application/ld+json">{"@type":"JobPosting","title":"Developer"}</script>'
    pages = {BOARD: '<a href="/careers/dev">Developer</a>', detail: posting}
    with pytest.raises(readers.ReadError, match="count"):
        careers({**pages, BOARD: "<h2>Open roles (2)</h2>" + pages[BOARD]})
    with pytest.raises(readers.ReadError, match="posting"):
        careers({**pages, BOARD: pages[BOARD] + posting})


def test_failed_validation_saved_as_specific_reason_without_a_batch(store):
    configured(store, active=False)
    with store.tx() as db:
        save_setting(db, "catalog_loaded", True)
    sources.save_source(
        store, sources.Source(kind="careers", name="Example", locator=BOARD, enabled=True)
    )
    discovery.start_daily_search(store)
    lease = discovery.claim_search(store, "test")
    discovery.process(
        store, lease, fetch=lambda _: careers({BOARD: "<h1>Private maintenance message</h1>"})
    )
    with store.tx(write=False) as db:
        failure = one(db, "SELECT failure FROM sources")[0]
        assert (
            failure
            == readers.Issue.EMPTY
            == one(db, "SELECT reason FROM nodes WHERE id=?", (lease["id"],))[0]
        )
        assert not one(db, "SELECT 1 FROM search_batches")


def test_rate_limit_persists_across_days_and_rechecks(store, monkeypatch):
    configured(store, active=False)
    with store.tx() as db:
        save_setting(db, "catalog_loaded", True)
        original = sources.Source(name="Example", kind="careers", locator=BOARD, enabled=True)
        source_id = sources.register(db, original, "private")

    def limited(_):
        raise readers.ReadError("rate limited", status=429, retry_after=86400)

    discovery.start_daily_search(store)
    discovery.process(store, discovery.claim_search(store, "one"), fetch=limited)
    discovery.process(store, discovery.claim_search(store, "one"))

    def should_not_fetch(_):
        pytest.fail("Public source was fetched before its cooldown")

    store = type(store)(store.root)
    with store.tx() as db:
        discovery.start_search(db, "daily", "2030-12-31")
    assignment = discovery.claim_search(store, "two")
    discovery.process(store, assignment, fetch=should_not_fetch)
    with store.tx(write=False) as db:
        assert "429" in one(db, "SELECT reason FROM nodes WHERE id=?", (assignment["id"],))[0]
    monkeypatch.setattr(readers, "fetch_source", should_not_fetch)
    with pytest.raises(ValueError, match="429"):
        sources.recheck_failed(store, source_id, original, "Retry")


def test_saic_retry_queues_instead_of_bypassing_short_cooldown(store):
    configured(store, active=False)

    def limited(_):
        raise readers.ReadError("slow down", status=429, retry_after=90)

    check = discovery.check_saic_now(store)
    lease = discovery.claim_search(store, "one")
    discovery.process(store, lease, fetch=limited)
    with store.tx(write=False) as db:
        cached = one(db, "SELECT state,due FROM nodes WHERE id=?", (lease["id"],))
        assert cached["state"] == "retry" and cached["due"] > now() + 75
    attempt = discovery.get_saic_review(store)["attempt"]
    assert attempt["status"] == "queued" and attempt["retry_at"] == cached["due"]
    assert discovery.check_saic_now(store)["id"] == check["id"]
    assert discovery.claim_search(store, "another") is None


def test_unfiltered_job_search_requires_empty_results_and_all_zero_filters():
    page = """<a href="#jobs_search_results_123">Skip to jobs search results</a>
        <label>-Departments-</label><select name="department_uids[]">
        <option>-Departments-</option><option>Research (0)</option><option>Support (0)</option></select>
        <label>-Countries-</label><select name="country_codes[]">
        <option>-Countries-</option><option>United States (0)</option></select>
        <div role="alert"><p>No results found</p></div>"""
    assert careers({BOARD: page}) == []
    for invalid in [
        page.replace("Support (0)", "Support (3)"),
        page.replace("United States (0)", "United States (11)"),
        page.replace("Research (0)", "Research"),
        page.replace("No results found", "Loading"),
        page.replace("-Countries-", "Countries"),
        page.replace("Skip to jobs search results", "Skip to content"),
    ]:
        with pytest.raises(readers.ReadError, match="readable"):
            careers({BOARD: invalid})
    filtered = BOARD + "?q=test"
    with pytest.raises(readers.ReadError, match="readable"):
        readers.fetch_source(
            dict(name="Example", kind="careers", locator=filtered, trusted=False), reader=lambda _: page
        )
