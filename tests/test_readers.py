import json
import socket
from collections import Counter
from urllib.parse import parse_qs, urlsplit

import pytest

from jobbot import readers
from jobbot.readers import canonical_url, fetch_source, identities, import_posting, load_catalog

NUMBER = "ddb9f10d-3801-4d60-bc32-ae500b9ace22"
GH = "https://job-boards.greenhouse.io/example/jobs/123"
ASHBY = f"https://jobs.ashbyhq.com/example/{NUMBER}"
LEVER = f"https://jobs.lever.co/example/{NUMBER}"
LEVER_EU = f"https://jobs.eu.lever.co/example/{NUMBER}"


def config(kind, locator="example", **options):
    return {"kind": kind, "name": "Example Labs", "locator": locator, "enabled": True, **options}


def posting(url, **extra):
    return {
        "@type": "JobPosting",
        "title": "Platform Engineer",
        "url": url,
        "hiringOrganization": {"name": "Example Labs", "sameAs": "https://www.example.com/"},
        "description": "<p>Build APIs.</p>",
        "identifier": {"value": "R-9"},
        **extra,
    }


def page(value):
    return f'<script type="application/ld+json">{json.dumps(value)}</script>'


def test_catalog_preserves_registrations_and_disabled_sources_have_no_effect():
    sources = load_catalog()
    assert Counter(source["kind"] for source in sources) == {
        "ashby": 105,
        "greenhouse": 58,
        "careers": 1,
        "lever": 2,
        "remotive": 1,
    }
    assert all(
        set(source) == {"kind", "name", "locator", "enabled"} and type(source["enabled"]) is bool
        for source in sources
    )
    assert (
        fetch_source(
            config("ashby", enabled=False), reader=lambda _: pytest.fail("disabled source fetched")
        )
        == []
    )


def test_identities_preserve_job_keys_and_exclude_shared_or_unrelated_apply_forms():
    apply = "https://boards.greenhouse.io/embed/job_app?token=123&for=example"
    assert set(identities({"url": GH})).intersection(identities({"url": apply})) == {
        "greenhouse:example:123"
    }
    assert set(identities({"url": ASHBY})).intersection(
        identities({"url": ASHBY + "/application?utm_source=ref"})
    ) == {f"ashby:example:{NUMBER}"}
    assert set(identities({"url": LEVER})).isdisjoint(identities({"url": LEVER_EU}))
    assert identities({"url": "https://example.com/careers/apply"}) == []
    assert identities(
        {"url": "https://example.com/job/78", "apply_url": "https://example.com/application-form"}
    ) == ["url:https://example.com/job/78"]
    assert identities({"url": GH, "apply_url": LEVER}) == identities({"url": GH})
    left = identities(
        {"url": "https://examples.test/job/8", "company": " Example Labs ", "requisition": "R-22"}
    )
    right = identities(
        {"url": "https://examples.test/job/9", "company": "example labs", "requisition": "r-22"}
    )
    assert set(left).intersection(right) == {"req:example labs:r-22"}
    assert set(left).isdisjoint(
        identities(
            {"url": "https://examples.test/job/10", "company": "Different Labs", "requisition": "R-22"}
        )
    )


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://www.linkedin.com/comm/jobs/view/engineer-example-123/?trk=alert",
            "https://www.linkedin.com/jobs/view/123",
        ),
        (
            "https://uk.indeed.com/rc/clk?jk=AABB1122CCDD3344&source=email",
            "https://www.indeed.com/viewjob?jk=aabb1122ccdd3344",
        ),
        (
            "https://app.joinhandshake.com/jobs/718?utm_campaign=email",
            "https://app.joinhandshake.com/stu/jobs/718",
        ),
        (
            "https://CAREERS.example.com:443/jobs/analysis/?z=on&a=hello#intro",
            "https://careers.example.com/jobs/analysis?a=hello&z=on",
        ),
    ],
)
def test_canonical_links(url, expected):
    assert canonical_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://jobs.example.com",
        "https://127.0.0.1/a",
        "https://[::1]/a",
        "https://localhost/a",
        "https://not.local/a",
        "https://jobs.example.com:8080/a",
        "https://name:" + "placeholder@jobs.example.com/a",
        "https://jobs.example.com/a?access_token=value",
        "https://jobs.example.com\\@not.example/a",
        "https://jobs.example.com/a\n",
    ],
)
def test_unsafe_urls_fail_before_fetch(url):
    with pytest.raises(ValueError):
        fetch_source(config("rss", url), reader=lambda _: pytest.fail("unsafe URL fetched"))


def test_greenhouse_preserves_requisition_tracks_only_explicit_publish_dates_and_count():
    row = {
        "id": 123,
        "title": "Platform Engineer",
        "absolute_url": "https://jobs.example.com/positions/engineer?gh_jid=123",
        "content": "&lt;p&gt;Build APIs.&lt;/p&gt;",
        "location": {"name": "Boston"},
        "internal_job_id": 575,
        "updated_at": "2026-02-10T10:00:00Z",
        "requisition_id": "R-401",
    }

    def reader(url):
        assert urlsplit(url).path == "/v1/boards/example/jobs"
        assert parse_qs(urlsplit(url).query) == {"content": ["true"]}
        return json.dumps({"jobs": [row], "meta": {"total": 1}})

    (job,) = fetch_source(config("greenhouse"), reader=reader)
    assert job["requisition"] == "R-401"
    assert job["description"] == "Build APIs."
    assert "posted_at" not in job
    assert "greenhouse:example:123" in identities(job)
    with pytest.raises(ValueError):
        fetch_source(
            config("greenhouse"), reader=lambda _: json.dumps({"jobs": [row], "meta": {"total": 2}})
        )


def test_ashby_uses_explicit_workplace_and_skips_unlisted():
    records = [
        {
            "title": "Platform Engineer",
            "jobUrl": ASHBY,
            "applyUrl": ASHBY + "/application",
            "isRemote": True,
            "workplaceType": "Hybrid",
            "location": "Boston",
            "secondaryLocations": [{"location": "New York"}],
            "descriptionPlain": "Build APIs.",
            "publishedAt": "2026-01-10T09:00:00Z",
        },
        {"isListed": False},
    ]
    (job,) = fetch_source(config("ashby"), reader=lambda _: json.dumps({"jobs": records}))
    assert (job["arrangement"], job["location"], job["posted_at"]) == (
        "hybrid",
        "Boston · New York",
        "2026-01-10T09:00:00+00:00",
    )
    records[0]["applyUrl"] = ASHBY.replace("example", "unrelated") + "/application"
    with pytest.raises(ValueError):
        fetch_source(config("ashby"), reader=lambda _: json.dumps({"jobs": records}))


@pytest.mark.parametrize(("kind", "base"), [("lever", LEVER), ("lever_eu", LEVER_EU)])
def test_lever_regions_and_explicit_annual_usd(kind, base):
    row = {
        "id": NUMBER,
        "text": "Engineer",
        "hostedUrl": base,
        "applyUrl": base + "/apply",
        "workplaceType": "remote",
        "categories": {"location": "United States"},
        "lists": [{"text": "Responsibilities", "content": "<li>Build APIs.</li>"}],
        "createdAt": 1760000000000,
        "salaryRange": {"currency": "USD", "interval": "yearly", "min": 100000, "max": 120000},
    }

    def reader(url):
        actual = urlsplit(url).hostname
        assert actual == ("api.eu.lever.co" if kind == "lever_eu" else "api.lever.co")
        assert parse_qs(urlsplit(url).query)["skip"] == ["0"]
        return json.dumps([row])

    (job,) = fetch_source(config(kind), reader=reader)
    assert job["description"] == "Responsibilities\nBuild APIs."
    assert job["salary_min"] == 100000 and job["salary_max"] == 120000
    assert job["arrangement"] == "remote" and "posted_at" not in job
    row["salaryRange"]["currency"] = "EUR"
    (job,) = fetch_source(config(kind), reader=reader)
    assert job["salary_min"] is None and job["salary_max"] is None


def test_remotive_and_atom_normalize_public_records():
    row = {
        "title": "Engineer",
        "company_name": "Example Labs",
        "url": "https://jobs.example.com/job/engineer",
        "description": "<p>Build APIs.</p>",
        "candidate_required_location": "United States",
    }
    (job,) = fetch_source(
        config("remotive", "software-dev"), reader=lambda _: json.dumps({"job-count": 1, "jobs": [row]})
    )
    assert job["arrangement"] == "remote" and job["company"] == "Example Labs"
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Engineer</title>
    <link rel="self" href="https://example.com/feed"/><link href="/jobs/platform"/><company>North Labs</company>
    <summary>&lt;p&gt;Build APIs.&lt;/p&gt;</summary><published>2026-06-04T00:00:00Z</published></entry></feed>"""
    (job,) = fetch_source(config("rss", "https://example.com/feed"), reader=lambda _: atom)
    assert job["company"] == "North Labs" and job["url"] == "https://example.com/jobs/platform"
    assert job["description"] == "Build APIs." and job["posted_at"] == "2026-06-04T00:00:00+00:00"
    with pytest.raises(ValueError):
        fetch_source(
            config("rss", "https://example.com/feed"),
            reader=lambda _: '<!DOCTYPE root [<!ENTITY e SYSTEM "https://example.com/x">]><rss/>',
        )


def test_career_links_are_scoped_and_structured_selection_excludes_recommendations():
    board, detail = "https://example.com/careers", "https://example.com/open/engineer"
    dataset = {
        board: '<a class="role" data-job="yes" href="/open/engineer">Engineer</a>'
        '<a href="/job/footer">Footer</a><a class="role" data-job="yes" href="https://stranger.example/jobs/data">Noise</a>',
        detail: page(
            {
                "@graph": [
                    posting(detail, validThrough="2000-02-03", jobLocationType="TELECOMMUTE"),
                    posting("https://example.com/jobs/recommended", title="Recommended"),
                ]
            }
        ),
    }
    (job,) = fetch_source(
        config("careers", board, link_selector="a.role[data-job=yes]"), reader=dataset.__getitem__
    )
    assert job["title"] == "Platform Engineer" and job["closed"]
    assert job["arrangement"] == "remote" and "req:example.com:r-9" in identities(job)
    with pytest.raises(ValueError):
        import_posting(detail, reader=lambda _: page(posting("https://example.com/jobs/recommended")))


def test_career_listing_never_returns_earlier_results_after_later_failure():
    board = "https://example.com/careers"
    replies = {
        board: '<a href="/job/one">One</a><a href="/job/two">Two</a>',
        "https://example.com/job/one": page(posting("https://example.com/job/one")),
        "https://example.com/job/two": "<h1>Temporary failure</h1>",
    }
    with pytest.raises(ValueError):
        fetch_source(config("careers", board), reader=replies.__getitem__)
    with pytest.raises(ValueError):
        fetch_source(
            config("careers", board, max_postings=1),
            reader=lambda url: replies[url] if url == board else pytest.fail("posting budget exceeded"),
        )


def test_career_pagination_follows_only_explicit_same_host_next_pages():
    board, second = "https://example.com/careers/", "https://example.com/careers/?page=2"
    first_job, second_job = f"{board}platform/", f"{board}backend/"
    replies = {
        board: page(posting(first_job)) + '<link rel="next" href="?page=2">',
        second: page(
            posting(second_job, title="Backend Engineer", applicationUrl="backend/apply?jobId=218")
        ),
    }
    jobs = fetch_source(config("careers", board), reader=replies.__getitem__)
    assert [(job["url"], job["title"]) for job in jobs] == [
        (first_job.rstrip("/"), "Platform Engineer"),
        (second_job.rstrip("/"), "Backend Engineer"),
    ]
    assert jobs[1]["apply_url"] == f"{board}backend/apply?jobId=218"
    replies[second] += '<a href="https://outside.example/careers/?page=3" rel="next">Next</a>'
    with pytest.raises(ValueError):
        fetch_source(config("careers", board), reader=replies.__getitem__)


def test_direct_import_resolves_relative_links_against_the_actual_document_url():
    url = "https://example.com/careers/engineer-123/"

    def reader(requested):
        assert requested == url
        return page(posting(url, applicationUrl="apply"))

    job = import_posting(url, reader=reader)
    assert job["url"] == url.rstrip("/") and job["apply_url"] == url + "apply"


def test_hiring_thread_fetches_only_direct_verified_ats_links():
    def reader(url):
        path = urlsplit(url).path
        if path == "/api/v1/items/871":
            return json.dumps(
                {
                    "id": 871,
                    "author": "whoishiring",
                    "title": "Ask HN: Who is hiring? (June)",
                    "children": [
                        {
                            "text": f'<p>Example Labs | Engineer</p><a href="{GH}">Open job</a><a href="https://example.com/jobs/affiliate">Other</a>',
                            "children": [{"text": f'<a href="{LEVER}">Reply</a>'}],
                        },
                        {"text": f'<p>No longer hiring</p><a href="{ASHBY}">Expired</a>'},
                        {"text": f'<p>Former opening</p><a href="{LEVER}">Old job</a>'},
                        {"text": f'<p>New link</p><a href="{GH}4">Removed</a>'},
                    ],
                }
            )
        if path == "/v0/postings/example":
            return "[]"
        if path == "/v1/boards/example/jobs/1234":
            raise readers.ReadError("Unavailable", status=404)
        if path == "/v1/boards/example/jobs/123":
            return json.dumps(
                {
                    "id": 123,
                    "title": "Engineer",
                    "company_name": "Example Labs",
                    "absolute_url": GH,
                    "content": "Build APIs.",
                }
            )
        pytest.fail(f"Unexpected network target {url}")

    (job,) = fetch_source(config("hn", "871"), reader=reader)
    assert job["source"] == "hn:871" and job["company"] == "Example Labs"


def test_reader_rejects_truncated_or_redirected_api_responses(monkeypatch):
    with pytest.raises(ValueError):
        fetch_source(
            config("greenhouse"), reader=lambda _: ("https://not-the-api.example/other", '{"jobs":[]}')
        )
    monkeypatch.setattr(readers, "MAX_BYTES", 15)
    with pytest.raises(ValueError):
        import_posting("https://example.com/jobs/engineer", reader=lambda _: "x" * 16)


def test_default_transport_pins_dns_and_rejects_a_nonpublic_redirect_before_connection(monkeypatch):
    connections = []

    def resolve(host, *args, **kwargs):
        addresses = ["93.184.216.34"] if host == "jobs.example.com" else ["93.184.216.34", "127.0.0.1"]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in addresses]

    class Response:
        status = 302

        def get_redirect_location(self):
            return "https://internal.example.com/jobs/engineer"

        def close(self):
            pass

    class Pool:
        def __init__(self, address, *, server_hostname, assert_hostname, **_):
            connections.append((address, server_hostname, assert_hostname))

        def urlopen(self, method, path, *, headers, **_):
            assert method == "GET" and headers["Host"] == "jobs.example.com"
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(readers.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(readers.urllib3, "HTTPSConnectionPool", Pool)
    with pytest.raises(ValueError, match="non-public DNS"):
        import_posting("https://jobs.example.com/jobs/engineer")
    assert connections == [("93.184.216.34", "jobs.example.com", "jobs.example.com")]
