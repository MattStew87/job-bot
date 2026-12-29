import pytest
from factory import configured, posting, queued
from test_browser_flow import FORM, IDENTITY, ready

from jobbot import applications as apps
from jobbot import browser, forms, graph, jobs, knowledge, worker
from jobbot.config import Preferences
from jobbot.db import Problem, Store

pytestmark = pytest.mark.browser
CHALLENGE = '<label>SMS code <input autocomplete="one-time-code"></label>'
ATS_FORM = "https://job-boards.greenhouse.io/example/jobs/347"


@pytest.mark.parametrize(
    ("url", "approved", "prefer_dot", "expected"),
    [
        (ATS_FORM, True, False, "browser"),
        (
            "https://jobs.ashbyhq.com/example/12345678-1234-1234-1234-123456789012",
            True,
            False,
            "browser",
        ),
        (
            "https://jobs.lever.co/example/12345678-1234-1234-1234-123456789012/apply",
            True,
            False,
            "browser",
        ),
        (
            "https://jobs.eu.lever.co/example/12345678-1234-1234-1234-123456789012",
            True,
            False,
            "browser",
        ),
        (ATS_FORM, True, True, "dot"),
        (ATS_FORM, False, False, "dot"),
        ("https://job-boards.greenhouse.io.evil.example/example/jobs/347", True, False, "dot"),
        ("https://job-boards.greenhouse.io/example", True, False, "dot"),
        ("https://boards-api.greenhouse.io/v1/boards/example/jobs/347", True, False, "dot"),
    ],
)
def test_recognized_ats_postings_default_to_local_only_on_approved_hosts(
    url, approved, prefer_dot, expected
):
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname
    preferences = Preferences(
        approved_hosts=[host] if approved else [], dot_hosts=[host] if prefer_dot else []
    )
    assert jobs.strategy(posting(url=url), preferences.model_dump()) == expected


def test_idle_queued_ats_posting_adopts_local_route_without_reclaiming_dot_work(store, monkeypatch):
    configured(store, approved_hosts=["job-boards.greenhouse.io"])
    with monkeypatch.context() as previous_version:
        previous_version.setattr(jobs, "strategy", lambda job, preferences: "dot")
        idle = queued(store, url=ATS_FORM)
        active = queued(store, 348, url=ATS_FORM.replace("347", "348"))
        connected = apps.claim_application(store, active, "connected")

    assert worker.next_browser(store, "local")["subject"] == idle
    assert apps.inspect_application(store, active)["strategy"] == "dot"
    assert apps.get_candidate_context(
        store, active, connected["token"], [knowledge.Field(prompt="Full name", field="name")]
    )[0]["answer"]


def test_script_rendered_ats_handoff_uses_semantic_controls_with_one_dispatch(store, chromium):
    configured(store, approved_hosts=["job-boards.greenhouse.io"])
    job = queued(store, url=ATS_FORM)
    page_html = (
        IDENTITY
        + """
      <p data-job-description>Build tools for scientific simulations.</p>
      <div id=application></div>
      <script>
      document.querySelector('#application').innerHTML = `
        <form method=post enctype=multipart/form-data>
          <label>Full name <input name=full_name required></label>
          <label id=experience hidden>Years of professional experience
            <input name=years type=number required>
          </label>
          <label>Resume <input type=file name=resume required></label>
          <button type=submit>Submit application</button>
        </form>`;
      document.querySelector('[name=full_name]').addEventListener('input', () => {
        document.querySelector('#experience').hidden = false;
      });
      </script></main>
    """
    )
    requests = []

    def fixture(route, **options):
        assert route.request.url == ATS_FORM
        if route.request.method == "POST":
            assert apps.inspect_application(store, job)["attempt"] == "uncertain"
            requests.append(route.request.post_data_buffer)
            body = IDENTITY + "<p>Application submitted.</p></main>"
        else:
            assert route.request.method == "GET"
            body = page_html
        route.fulfill(status=200, content_type="text/html", body=body)
        return 200

    lease = worker.next_browser(store, "local")
    assert lease["subject"] == job
    handoff = browser.execute(store, lease, chromium, transport=fixture, wait_ms=100)
    assert handoff["work"] == "waiting_dot"
    assert "executable scripts" in handoff["blocker"]
    assert not chromium.contexts and not requests
    assert worker.next_browser(store, "local") is None

    connected = apps.claim_application(store, job, "connected")
    token = connected["token"]
    with chromium.new_context(service_workers="block", accept_downloads=False) as context:
        context.route("**/*", fixture)
        page = context.new_page()
        page.goto(connected["job"]["url"])
        assert page.get_by_role("heading", name="Systems Engineer").is_visible()
        assert page.get_by_text("Example Works").is_visible()
        before = forms.observe(page, connected["job"])
        assert before["verified"] and {q["prompt"] for q in before["questions"]} == {
            "Full name",
            "Resume",
        }
        [answer] = apps.get_candidate_context(
            store, job, token, [knowledge.Field(prompt="Full name", field="name")]
        )
        page.get_by_label("Full name").fill(answer["answer"])
        revealed = forms.observe(page, connected["job"])
        question = next(q for q in revealed["questions"] if q["name"] == "years")
        [years] = apps.get_candidate_context(
            store, job, token, [knowledge.Field(prompt=question["prompt"], field="experience")]
        )
        page.get_by_label(question["prompt"]).fill(years["answer"])
        resume = apps.stage_resume(store, job, token)
        page.get_by_label("Resume").set_input_files(resume["file"])
        assert forms.observe(page, connected["job"])["submit"]["ready"]
        attempt = apps.reserve_submission(store, job, token, page.url, ["name", "experience"], True)
        assert attempt["may_submit"] is False and not requests
        permit = apps.begin_dispatch(store, job, token, attempt["attempt_id"])
        assert permit["may_submit"] is True
        page.get_by_role("button", name="Submit application").click()
        assert page.get_by_text("Application submitted.").is_visible()
    apps.record_submission_evidence(store, attempt["attempt_id"], "receipt_seen")
    assert len(requests) == 1
    assert apps.inspect_application(store, job)["stage"] == "awaiting_confirmation"
    assert not worker.next_browser(store, "local")
    with pytest.raises(Problem):
        apps.claim_application(store, job, "connected")


def test_script_pages_are_not_submitted_even_with_visible_native_controls(store, chromium):
    _, posted, visit = ready(store, chromium)
    result = visit(FORM + "<script>void 0;</script>")
    assert result["work"] == "waiting_dot"
    assert "executable scripts" in result["blocker"]
    assert not posted


def test_script_page_closure_placeholder_requires_connected_inspection(store, chromium):
    _, posted, visit = ready(store, chromium)
    result = visit(IDENTITY + "<p>This job is closed.</p><script>void 0;</script></main>")
    assert result["work"] == "waiting_dot"
    assert not posted


@pytest.mark.parametrize(
    "anchor,notice",
    [
        ("<fieldset", "<p>By submitting this form you agree to work every Sunday.</p>"),
        ("</form>", "Sunday shifts are mandatory."),
        ("<fieldset", "<div>Clicking <b>Submit</b> authorizes a background check.</div>"),
        ("</form>", "<footer>Submission implies agreement to a night schedule.</footer>"),
        ("</form>", "<div style='display:contents'>Applicants agree to work Sundays.</div>"),
        ("<form", "<aside>By applying you accept Sunday shifts.</aside>"),
        ("<form", "<small>By applying, I consent to relocation.</small>"),
        ("<form", "<p>I will work every Sunday.</p>"),
        ("</main>", "<p>Submission constitutes acceptance of our terms.</p>"),
    ],
)
def test_saturday_approval_never_covers_separate_submission_terms(store, chromium, anchor, notice):
    _, posted, visit = ready(store, chromium)
    result = visit(FORM.replace(anchor, notice + anchor))
    assert not posted
    assert result["attempt"] is None
    assert result["work"] == "waiting_dot"
    assert "terms" in result["blocker"]


def test_optional_field_cannot_swallow_an_unapproved_condition(store, chromium):
    _, posted, visit = ready(store, chromium)
    page = FORM.replace(
        "<label>Optional question",
        "<div data-question><p>By submitting you accept Sunday shifts.</p><label>Optional question",
    ).replace("</textarea></label>", "</textarea></label></div>")
    assert visit(page)["work"] == "waiting_dot"
    assert not posted


def test_ordinary_instructions_and_hidden_notice_still_allow_native_form(store, chromium):
    _, posted, visit = ready(store, chromium)
    page = FORM.replace(
        "<fieldset",
        "<p>Fields marked with * are required.</p>"
        "<div hidden>By applying you consent to relocation.</div><fieldset",
    )
    assert visit(page)["stage"] == "applied"
    assert len(posted) == 1


def test_terms_revealed_by_filling_an_answer_prevent_reservation(store, chromium):
    _, posted, visit = ready(store, chromium)
    page = FORM.replace(
        "<fieldset",
        "<style>form:has(#name:invalid) .terms {display:none}</style>"
        "<p class=terms>Applying signifies acceptance of Sunday shifts.</p><fieldset",
    )
    result = visit(page)
    assert not posted
    assert result["attempt"] is None
    assert result["work"] == "waiting_dot"


def test_local_verification_releases_browser_and_routes_to_connected_session(store, chromium):
    job, posted, visit = ready(store, chromium)
    result = visit(IDENTITY + CHALLENGE + "</main>")
    assert not posted and not chromium.contexts
    assert result["attempt"] is None
    assert result["work"] == "waiting_dot"
    assert result["strategy"] == "dot"
    assert "verification" in result["blocker"] and "browser" in result["blocker"]
    store = Store(store.root)
    with store.tx() as db:
        jobs.record_job(db, posting(), trusted=True)
    assert worker.next_browser(store, "tester") is None
    assert graph.get_work(store)[0]["reason"] == result["blocker"]
    lease = apps.claim_application(store, job, "connected")
    assert lease["job"]["url"] == posting()["url"]
    wait = apps.record_application_progress(store, job, lease["token"], "verification")
    assert wait["stage"] == "verification"
    assert not graph.get_work(store)
    apps.retry_application(store, job, True)
    assert worker.next_browser(store, "tester") is None
    assert graph.get_work(store)[0]["subject"] == job


def test_post_dispatch_challenge_points_to_receipt_and_never_requeues(store, chromium):
    job, posted, visit = ready(store, chromium)
    result = visit(response=CHALLENGE)
    assert len(posted) == 1 and not chromium.contexts
    assert result["stage"] == "awaiting_confirmation"
    assert result["attempt"] == "uncertain"
    assert "portal" in result["blocker"] and "Never resubmit" in result["blocker"]
    store = Store(store.root)
    assert worker.next_browser(store, "tester") is None
    assert not graph.get_work(store)
    with pytest.raises(Problem):
        apps.retry_application(store, job, True)
    with pytest.raises(Problem):
        apps.claim_application(store, job, "connected")
