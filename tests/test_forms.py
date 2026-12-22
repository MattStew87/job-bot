import sys
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from jobbot.forms import fill, fresh_receipt, observe, wait_for_verification

pytestmark = pytest.mark.browser

FIXTURES = Path(__file__).with_name("fixtures")
JOB = {"company": "Example Works", "title": "Systems Engineer", "url": "https://boards.example/jobs/347"}
IDENTITY = "<h1>Systems Engineer</h1><p>Example Works</p>"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        options = {"channel": "chrome"} if sys.platform == "win32" else {}
        instance = playwright.chromium.launch(
            **options,
            args=["--disable-background-networking", "--disable-component-update", "--no-first-run"],
        )
        yield instance
        instance.close()


@pytest.fixture
def page(browser):
    with browser.new_context(service_workers="block") as context:
        context.route("**/*", lambda route: route.abort())
        yield context.new_page()


def question(state: dict, name: str) -> dict:
    return next(item for item in state["questions"] if item["name"] == name)


def test_selected_external_apply_ignores_recommendations(page):
    page.set_content((FIXTURES / "posting.html").read_text(encoding="utf-8"))
    posting = {**JOB, "url": "https://www.linkedin.com/jobs/view/347"}
    state = observe(page, posting)
    assert state["verified"]
    assert state["status"] == "posting"
    assert state["description"] == "Build tools for scientific simulations."
    assert state["route"] == "external"
    assert state["apply_url"] == "https://boards.example/jobs/347/apply"
    page.locator("article[data-selected-posting] h2").evaluate("(el) => el.textContent = 'Other Role'")
    assert not observe(page, posting)["verified"]
    page.locator("article[data-selected-posting] h2").evaluate(
        "(el) => el.textContent = 'Systems Engineer'"
    )
    page.locator("article[data-selected-posting]").evaluate("(el) => el.dataset.postingId = '360'")
    assert observe(page, posting)["status"] == "different_posting"


@pytest.mark.parametrize(
    ("site", "control"),
    [
        ("www.linkedin.com/jobs/view/347", "<button>Easy Apply</button>"),
        ("www.indeed.com/viewjob?jk=347", "<button id=indeedApplyButton>Apply now</button>"),
    ],
)
def test_platform_only_apply(page, site, control):
    page.set_content(f"<main>{IDENTITY}{control}</main>")
    state = observe(page, {**JOB, "url": f"https://{site}"})
    assert state["route"] == "platform_only"
    assert not state["apply_url"]
    assert state["submit"] is None


def test_external_apply_with_platform_redirect_and_unrelated_search_form(page):
    page.set_content(
        f"<main>{IDENTITY}<form><input aria-label='Find another job'></form>"
        "<a href='/safety/go?url=https%3A%2F%2Fboards.example%2Fjobs%2F347%2Fapply'>"
        "Apply on company website</a></main>"
    )
    state = observe(page, {**JOB, "url": "https://www.linkedin.com/jobs/view/347"})
    assert state["route"] == "external"
    assert state["apply_url"] == "https://boards.example/jobs/347/apply"
    assert not state["questions"]


def test_heading_based_recommendations_do_not_supply_posting_identity(page):
    page.set_content(
        "<main><h1>Systems Engineer</h1><p>Other Works</p>"
        "<section><h2>Recommended jobs</h2><p>Example Works</p></section></main>"
    )
    assert not observe(page, JOB)["verified"]


def test_multiple_unmarked_posting_cards_do_not_imply_a_selected_opening(page):
    page.set_content(
        f"<main><article>{IDENTITY}</article>"
        "<article><h2>Another Engineer</h2><p>Other Works</p></article></main>"
    )
    assert not observe(page, JOB)["verified"]


def test_canonical_url_cannot_supply_a_conflicting_posting_or_employer(page):
    posting = {**JOB, "url": "https://boards.example/acme/jobs/347"}
    for path in ("other/jobs/347", "acme/jobs/347?gh_jid=348", "acme/jobs/348"):
        page.set_content(
            f'<link rel="canonical" href="https://boards.example/{path}"><main>{IDENTITY}</main>'
        )
        assert observe(page, posting)["status"] == "different_posting"


def test_restriction_is_not_a_closed_role(page):
    page.set_content("<main><h1>Access denied</h1></main>")
    assert observe(page, JOB)["status"] == "access_restricted"
    page.set_content(f"<main>{IDENTITY}<p>This job is no longer accepting applications.</p></main>")
    assert observe(page, JOB)["status"] == "closed"


def test_fills_approved_questions_and_pdf_without_submitting(page, tmp_path):
    page.set_content((FIXTURES / "application.html").read_text(encoding="utf-8"))
    page.locator("form").evaluate("(el) => el.onsubmit = () => {window.submitted = true; return false}")
    state = observe(page, JOB)
    availability = question(state, "availability")
    assert availability["prompt"] == "Availability attestation"
    assert availability["description"] == "I can work Saturdays during the first six weeks."
    assert [option["label"] for option in availability["options"]] == ["Yes", "No"]
    assert {item["name"] for item in state["questions"]} == {
        "name",
        "start",
        "availability",
        "resume",
        "optional",
    }
    assert state["submit"]["label"] == "Submit application"
    assert not state["submit"]["ready"]

    pdf = tmp_path / "approved.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    ready = fill(
        page,
        JOB,
        {
            question(state, "name")["key"]: "Example Candidate",
            question(state, "start")["key"]: "Two weeks",
            availability["key"]: "Yes",
        },
        pdf_path=pdf,
        pdf_field=question(state, "resume")["key"],
    )
    assert ready["status"] == "ready"
    assert page.locator("#name").input_value() == "Example Candidate"
    assert page.locator("[name=start]").input_value() == "two"
    assert page.locator("[name=availability][value=y]").is_checked()
    assert page.locator("[name=resume]").evaluate("(el) => el.files[0].name") == "resume.pdf"
    assert page.locator("[name=optional]").input_value() == ""
    assert not page.evaluate("Boolean(window.submitted)")


def test_changed_attestation_cannot_use_old_approval(page):
    page.set_content((FIXTURES / "application.html").read_text(encoding="utf-8"))
    state = observe(page, JOB)
    approved = {
        question(state, "name")["key"]: "Example Candidate",
        question(state, "availability")["key"]: "Yes",
    }
    page.locator("#condition").evaluate(
        "(el) => el.textContent = 'I can work every weekend indefinitely.'"
    )
    with pytest.raises(ValueError):
        fill(page, JOB, approved)
    assert page.locator("#name").input_value() == ""
    assert not page.locator("[value=y]").is_checked()


def test_exact_submit_readiness_excludes_disabled_and_ambiguous_controls(page):
    page.set_content(
        f"<main>{IDENTITY}<form data-application-form>"
        "<button disabled>Submit application</button><button type=button>Next</button>"
        "</form></main>"
    )
    state = observe(page, JOB)
    assert state["submit"]["label"] == "Submit application"
    assert not state["submit"]["ready"]
    page.locator("form").evaluate(
        "(el) => el.insertAdjacentHTML('beforeend', '<button>Submit application</button>')"
    )
    assert observe(page, JOB)["submit"] is None


def test_wait_detects_delayed_sms_and_excludes_code_from_answers(page):
    page.set_content(f"<main>{IDENTITY}<p>Enter the verification code sent by SMS.</p></main>")
    state = observe(page, JOB)
    assert state["status"] == "verification"
    assert not state["verification"]["input_visible"]
    page.evaluate(
        "() => setTimeout(() => document.querySelector('main').insertAdjacentHTML("
        "'beforeend', '<label>SMS code <input autocomplete=one-time-code></label>'), 100)"
    )
    assert wait_for_verification(page, 2000) == {"kind": "sms", "input_visible": True}
    assert observe(page, JOB)["questions"] == []
    page.set_content(f"<main>{IDENTITY}</main>")
    assert wait_for_verification(page, 30) is None


@pytest.mark.parametrize(
    "after_content",
    [
        "<p>Sample confirmation: Your application has been received.</p>",
        "<p>Application submitted?</p>",
        "<p>Application submitted.</p><p>This is a preview of the confirmation.</p>",
        "<p>Application submitted.</p><p>We could not process your application.</p>",
        "<p>Application submitted.</p><label>SMS code <input autocomplete=one-time-code></label>",
        "<p>Application submitted.</p><form><button>Submit application</button></form>",
        "<p>Application submitted.</p><input aria-invalid=true>",
        "<p>Thanks for applying to Other Works.</p>",
        "<p>Thanks for applying for Product Engineer at Example Works.</p>",
    ],
)
def test_receipts_reject_preview_error_verification_and_remaining_forms(page, after_content):
    page.set_content(
        f"<main>{IDENTITY}<form data-application-form><button>Submit application</button></form></main>"
    )
    before = observe(page, JOB)
    page.set_content(f"<main>{IDENTITY}{after_content}</main>")
    assert before["submit"]["ready"]
    assert not fresh_receipt(before, observe(page, JOB), response_status=200)


def test_receipt_requires_new_opening_specific_evidence(page):
    page.set_content(
        f'<main data-posting-id="347">{IDENTITY}<form><button>Submit application</button></form></main>'
    )
    before = observe(page, JOB)
    page.set_content(f'<main data-posting-id="348">{IDENTITY}<p>Application submitted.</p></main>')
    assert not fresh_receipt(before, observe(page, JOB), response_status=200)
    page.locator("main").evaluate("(el) => el.dataset.postingId = '347'")
    after = observe(page, JOB)
    assert fresh_receipt(before, after, response_status=200)
    assert not fresh_receipt(before, after)
    assert not fresh_receipt(before, after, response_status=502)
    assert not fresh_receipt(
        {**before, "receipt_signals": after["receipt_signals"]}, after, response_status=200
    )
