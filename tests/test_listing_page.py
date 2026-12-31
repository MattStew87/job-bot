import json

import pytest

from jobbot import readers, saic

BUILTIN = "https://builtin.com/jobs/washington-dc"
VENTURE = "https://venturefizz.com/jobs/"
LEIDOS = "https://careers.leidos.com/en/search-jobs"
ROLE = "https://venturefizz.com/job/example-engineer/"
DETAIL = "https://careers.leidos.com/en/job/city/engineer/123/456"


def source(locator):
    return {"kind": "listing_page", "name": "Search", "locator": locator, "trusted": False}


def html(body):
    return f"<html><body>{body}</body></html>"


def structured(data):
    return html(f'<script type="application/ld+json">{json.dumps(data)}</script>')


JOB = structured(
    {
        "@type": "JobPosting",
        "title": "Engineer",
        "hiringOrganization": {"name": "Example"},
        "description": "Build APIs.",
    }
)
INDEX = html(f"""
    Showing 1 – 1 of 120 results
    <a href="/jobs/page/2/" rel="next">Next</a>
    <a href="/jobs/engineering/" rel="bookmark">Filter</a>
    <a href="/job/menu/">Menu</a>
    <a href="https://other.example/job/other/" rel="bookmark">Other</a>
    <a href="{ROLE}" rel="bookmark">Engineer</a>
    <a href="{ROLE}" class="btn">Apply</a>
""")


def test_only_first_page_job_cards_are_read_once():
    calls = []

    def read(url):
        calls.append(url)
        return {VENTURE: INDEX, ROLE: JOB}[url]

    (job,) = readers.fetch_source(source(VENTURE), reader=read)
    assert calls == [VENTURE, ROLE]
    assert job["company"] == "Example"
    assert job["source"] == f"listing_page:{VENTURE}"


def test_builtin_only_reads_declared_postings():
    url = "https://builtin.com/job/engineer/123"
    body = structured(
        {
            "@graph": [
                {"@type": "ItemList", "numberOfItems": 1, "itemListElement": [{"url": url}]},
            ]
        }
    )
    pages = {BUILTIN: body, url: JOB}
    jobs = readers.fetch_source(source(BUILTIN), reader=pages.__getitem__)
    assert [j["url"] for j in jobs] == [url]


LEIDOS_INDEX = html(f"""
    <section id="search-results" data-total-job-results="30" data-current-page="1"
      data-records-per-page="1">
    <a href="{DETAIL}" data-job-id="456">Engineer</a>
    <a href="/en/job/city/other/123/789">Recommended</a>
    </section>
""")
LEIDOS_JOB = html("""
    <h1>Careers</h1><h1>Search</h1>
    <h2 class="job-description__heading">Engineer</h2>
    <div class="job-description__location">Remote, US</div>
    <a class="job-apply top" data-job-id="456">Apply</a>
    <dl><div>Job ID: R-000123</div><div>Location: Remote, US</div><div>Clearance: None</div></dl>
    <div class="ats-description"><p>Build APIs.</p></div>
    <div class="job-description__buttons bottom"></div>
    <div>Other roles</div>
""")


def test_leidos_scopes_the_description_and_checks_the_posting_id():
    pages = {LEIDOS: LEIDOS_INDEX, DETAIL: LEIDOS_JOB}
    (job,) = readers.fetch_source(source(LEIDOS), reader=pages.__getitem__)
    assert (job["company"], job["title"], job["requisition"]) == ("Leidos", "Engineer", "R-000123")
    assert job["location"] == "Remote, US"
    assert "Build APIs." in job["description"] and "Clearance" in job["description"]
    assert "Other roles" not in job["description"]
    pages[DETAIL] = LEIDOS_JOB.replace("456", "789")
    with pytest.raises(readers.ReadError, match="unambiguous"):
        readers.fetch_source(source(LEIDOS), reader=pages.__getitem__)


@pytest.mark.parametrize(
    "config",
    [
        source(saic.BOARD),
        source("https://jobs.saic.com/search/jobs"),
        source(VENTURE + "?page=2"),
        source(VENTURE + "?from=50"),
        {**source(VENTURE), "trusted": True},
        {**source(VENTURE), "trusted": None},
    ],
)
def test_listing_page_rejects_unsupported_sources_before_reading(config):
    with pytest.raises(ValueError):
        readers.fetch_source(config, reader=lambda _: pytest.fail("unsupported read"))


def test_malformed_index_returns_a_reader_error():
    broken = html('<script type="application/ld+json">{"@graph": </script>')
    with pytest.raises(readers.ReadError, match="invalid posting data"):
        readers.fetch_source(source(BUILTIN), reader=lambda _: broken)


@pytest.mark.parametrize(
    ("index", "detail", "issue"),
    [
        (html("Verify you are human"), JOB, readers.Issue.EMPTY),
        (INDEX.split("</body>")[0], JOB, readers.Issue.PARTIAL),
        (INDEX.replace("1 of", "2 of"), JOB, readers.Issue.COUNT),
        (INDEX, html("verify"), readers.Issue.DETAILS),
        (INDEX, JOB.replace("Build APIs.", ""), readers.Issue.DETAILS),
        (INDEX, JOB.replace("Example", ""), readers.Issue.DETAILS),
        (INDEX, ("https://other.example/job/engineer", JOB), readers.Issue.REDIRECT),
    ],
)
def test_listing_page_never_returns_an_incomplete_result(index, detail, issue):
    with pytest.raises(readers.ReadError) as err:
        readers.fetch_source(source(VENTURE), reader={VENTURE: index, ROLE: detail}.__getitem__)
    assert err.value.reason == issue.value
