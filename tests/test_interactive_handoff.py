import pytest
from factory import posting
from test_browser_flow import FORM, IDENTITY, ready

from jobbot import applications as apps
from jobbot import graph, jobs, worker
from jobbot.db import Problem, Store

pytestmark = pytest.mark.browser
CHALLENGE = '<label>SMS code <input autocomplete="one-time-code"></label>'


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
