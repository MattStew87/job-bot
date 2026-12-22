import base64
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from factory import configured, pdf, queued
from playwright.sync_api import sync_playwright

from jobbot import applications, browser, graph, knowledge
from jobbot.db import Problem, Store, now


def test_native_post_delivers_exact_file_to_loopback_once_without_following_redirect(chromium):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(FORM.encode())

        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(307)
            self.send_header("Location", "/redirect")
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/jobs/347"
            endpoint = browser.Endpoint(url, browser.direct_request)
            data = base64.b64decode(pdf())
            with chromium.new_context(java_script_enabled=False, service_workers="block") as context:
                context.route("**/*", endpoint.handle)
                page = context.new_page()
                page.goto(url)
                page.locator("#name").fill("Candidate")
                page.locator("select").select_option("two")
                page.locator("[value=y]").check()
                page.locator("[type=file]").set_input_files(
                    {"name": "resume.pdf", "mimeType": "application/pdf", "buffer": data}
                )
                button = page.locator("[type=submit]")
                endpoint.upload = browser.multipart(button, data)
                endpoint.deadline = now() + 15
                button.click()
                assert endpoint.status == 307
        finally:
            server.shutdown()
            thread.join(timeout=3)
    assert len(received) == 1 and data in received[0]


pytestmark = pytest.mark.browser
FORM = (
    (Path(__file__).with_name("fixtures") / "application.html")
    .read_text(encoding="utf-8")
    .replace(
        "<form data-application-form>",
        '<form data-application-form method="post" enctype="multipart/form-data">',
    )
)
IDENTITY = "<main data-posting-id=347><h1>Systems Engineer</h1><p>Example Works</p>"


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(**({"channel": "chrome"} if sys.platform == "win32" else {}))
        yield instance
        instance.close()


def ready(store, chromium):
    configured(store, route="browser")
    job = queued(store)
    posted = []

    def visit(page_html=FORM, response="<p>Application submitted.</p>", status=200):
        def fixture(route, **request):
            method = route.request.method
            assert route.request.url == "https://boards.example/jobs/347"
            if method == "POST":
                with store.tx(write=False) as db:
                    assert db.execute("SELECT state FROM attempts").fetchone()[0] == "uncertain"
                posted.append(request.get("post_data", route.request.post_data_buffer))
                route.fulfill(
                    status=status, content_type="text/html", body=IDENTITY + response + "</main>"
                )
                return status
            assert method == "GET"
            route.fulfill(status=200, content_type="text/html", body=page_html)
            return 200

        with store.tx() as db:
            lease = applications.take(db, job, "browser", "local")
        return browser.execute(store, lease, chromium, transport=fixture, wait_ms=100)

    assert visit()["stage"] == "needs_answer"
    groups = knowledge.needs_answer(store)
    assert {q["field"]["prompt"] for q in groups} == {"Start window", "Availability attestation"}
    assert posted == []
    for q in groups:
        knowledge.answer_question(
            store, q["id"], "Yes" if "attestation" in q["field"]["prompt"] else "Two weeks"
        )
    return job, posted, visit


def test_single_submit_requires_representation_and_matching_receipt(store, chromium):
    job, posted, visit = ready(store, chromium)
    assert visit()["stage"] == "applied"
    assert len(posted) == 1
    for value in (b"Test Candidate", b"two", b"%PDF-", b"resume.pdf"):
        assert value in posted[0]
    with pytest.raises(Problem):
        visit()
    assert len(posted) == 1
    assert applications.inspect_application(Store(store.root), job)["proofs"][0]["kind"] == "browser"


@pytest.mark.parametrize(
    "response,status",
    [
        ("<p>Application submitted.</p>", 503),
        ("<p>Application submitted.</p><label>SMS code <input autocomplete=one-time-code></label>", 200),
        ("<p>Thank you for applying to a different organization.</p>", 200),
    ],
)
def test_stale_error_and_post_click_verification_remain_uncertain(store, chromium, response, status):
    job, posted, visit = ready(store, chromium)
    assert visit(response=response, status=status)["stage"] == "awaiting_confirmation"
    assert not applications.inspect_application(store, job)["proofs"]
    assert len(posted) == 1
    with pytest.raises(Problem):
        visit()


@pytest.mark.parametrize(
    "change",
    [
        ('method="post"', 'method="post" action="https://unrelated.example/jobs/347"'),
        ("Hidden question", '<input type=hidden name="salary" value="secret">'),
        ("Build tools for scientific simulations.", "Must already hold an active clearance."),
        ("Example Works", "Other Works"),
        ('method="post"', 'method="get"'),
    ],
)
def test_unfamiliar_or_changed_posting_hands_off_before_click(store, chromium, change):
    job, posted, visit = ready(store, chromium)
    assert visit(FORM.replace(*change))["stage"] == "recovery"
    assert not posted
    assert graph.get_work(store)[0]["subject"] == job
