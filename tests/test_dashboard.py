import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from urllib.request import urlopen

import pytest
from playwright.sync_api import expect

from jobbot.api import launch_key
from jobbot.db import save_setting, setting
from jobbot.system import system_status

pytestmark = pytest.mark.browser


@contextmanager
def running(store):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, "-m", "jobbot", "--home", str(store.root), "--port", str(port), "serve"]
    )
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            assert process.poll() is None, "Server stopped before reaching its readiness check."
            try:
                with urlopen(origin + "/health", timeout=1) as response:
                    if response.status == 200 and system_status(store)["worker"] == "online":
                        break
            except OSError:
                pass
            time.sleep(0.1)
        else:
            pytest.fail("Worker failed to start")
        yield origin
    finally:
        with store.tx() as db:
            save_setting(db, "shutdown", setting(db, "worker", {}).get("id"))
        try:
            assert process.wait(timeout=15) == 0
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=10)
            pytest.fail("Server failed to stop")


@pytest.fixture
def dashboard(store, chromium):
    with running(store) as origin, chromium.new_context(service_workers="block") as context:
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(origin + "/") else route.abort()
            ),
        )
        page = context.new_page()
        page.set_default_timeout(9000)
        errors = []
        page.on("pageerror", lambda error: errors.append(error.name))
        page.goto(origin + "/#login=" + launch_key(store))
        expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
        assert "login=" not in page.url
        yield page
        assert not errors


def test_authenticated_dashboard_pause(dashboard, store):
    dashboard.get_by_role("button", name="Pause", exact=True).click()
    expect(dashboard.get_by_role("button", name="Resume", exact=True)).to_be_visible()
    assert system_status(store)["paused"]
    dashboard.reload()
    expect(dashboard.get_by_role("button", name="Resume", exact=True)).to_be_visible()


@pytest.fixture
def realistic(store):
    from demo import populate

    return populate(store)


def goto(page, name):
    page.get_by_role("link", name=name, exact=True).click()
    expect(page.get_by_role("heading", name=name, exact=True).first).to_be_visible()


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    expect(page.get_by_role("alert")).to_have_count(0)


def test_review_matching_questions_and_hold_at_phone_width(realistic, dashboard, store):
    from jobbot import applications, knowledge

    p = dashboard
    p.set_viewport_size({"width": 390, "height": 844})
    expect(p.get_by_text("Needs you")).to_be_visible()
    fits(p)
    p.get_by_role("button", name="Application questions 1").click()
    expect(p.get_by_text("2 matching openings")).to_be_visible()
    p.get_by_role("button", name="Review supporting evidence").click()
    expect(p.get_by_text("Confirmed skills include", exact=False)).to_be_visible()
    p.get_by_label("Reuse for equivalent").check()
    for box in p.get_by_role("checkbox", name="Use answer for").all():
        box.check()
    p.get_by_label("Your answer").fill("I built an inventory checker in Python.")
    fits(p)
    p.get_by_role("button", name="Save for 2 openings").click()
    expect(p.get_by_text("No unanswered questions")).to_be_visible()
    assert not knowledge.needs_answer(store)
    assert all(
        applications.inspect_application(store, x)["stage"] == "ready" for x in realistic["questions"]
    )
    goto(p, "Overview")
    p.get_by_role("button", name="Networking holds 1").click()
    p.get_by_role("button", name="North Loop Studio").click()
    expect(p.get_by_text("Networking hold", exact=True)).to_be_visible()
    fits(p)
    p.get_by_role("button", name="Release hold").click()
    expect(p.get_by_role("button", name="Release hold")).to_have_count(0)
    p.keyboard.press("Escape")
    expect(p.get_by_role("dialog")).to_have_count(0)


def test_application_view_is_ready_for_input_on_the_next_keystroke(realistic, dashboard):
    p = dashboard
    goto(p, "Applications")
    status = p.get_by_role("combobox", name="Status", exact=True)
    expect(status).to_have_value("pipeline")
    assert status.locator("option").all_text_contents() == [
        "All applications",
        "Applied",
        "Interview",
        "Rejected",
    ]
    expect(p.locator("button.jobrow")).to_have_count(4)
    status.select_option("rejected")
    expect(p.locator("button.jobrow").first).to_be_visible()
    expect(p.locator("button.jobrow .badge").first).to_have_text("Rejected")
    status.select_option("pipeline")
    interviews = p.get_by_role("button", name="Interviews", exact=True)
    interviews.click()
    expect(interviews).to_have_attribute("aria-pressed", "true")
    pipeline = p.get_by_role("button", name="Applications", exact=True)
    assert (
        pipeline.evaluate("""async button => {
        button.click()
        await Promise.resolve()
        return document.querySelector('select[aria-label="Status"]').value
    }""")
        == "pipeline"
    )
    p.get_by_role("searchbox").fill("Orchard")
    expect(p.locator("button.jobrow")).to_have_count(1)
    p.go_back()
    expect(status).to_have_value("interview")
    p.go_forward()
    expect(status).to_have_value("pipeline")


def test_inbox_shows_matched_interview_by_default(realistic, dashboard):
    p = dashboard
    goto(p, "Applications")
    p.get_by_role("button", name="Inbox", exact=True).click()
    expect(p.get_by_label("Only messages needing review")).not_to_be_checked()
    expect(p.locator(".mail .badge.interview")).to_have_text("Follow-ups · Interview")
    expect(p.locator(".mail:has(.badge.interview) .mail-reason")).to_have_count(0)


def test_employer_scan_shows_saved_schedule_and_only_offers_enabled_actions(dashboard, store):
    from jobbot import scheduler

    p = dashboard
    goto(p, "Applications")
    p.get_by_role("button", name="SAIC", exact=True).click()
    expect(p.get_by_text("Daily scan is off.", exact=False)).to_be_visible()
    expect(p.get_by_role("button", name="Check today")).to_have_count(0)
    p.get_by_role("button", name="Schedule", exact=True).click()
    expect(p.get_by_label("SAIC employer review")).not_to_be_checked()
    scheduler.save_schedules(store, scheduler.Schedules(saic=True, saic_time="13:20", saic_min_score=82))
    goto(p, "Applications")
    p.get_by_role("button", name="SAIC", exact=True).click()
    expect(p.get_by_text("Daily scan at 13:20 ET · Minimum score 82/100")).to_be_visible()
    expect(p.get_by_role("button", name="Check today")).to_be_enabled()


def test_review_followup_preserves_the_application_link(realistic, dashboard, store):
    from test_inbox import letter

    from jobbot import inbox

    with store.tx() as db:
        inbox.ingest(db, letter(8, "Re: Engineering interview", "Could you send your availability?"))
    goto(dashboard, "Applications")
    dashboard.get_by_role("button", name="Inbox", exact=True).click()
    dashboard.get_by_label("Only messages needing review").check()
    dashboard.get_by_role("button", name="Re: Engineering interview", exact=False).click()
    dashboard.get_by_role("button", name="Mark reviewed", exact=True).click()
    expect(dashboard.get_by_text("No messages in this view")).to_be_visible()
    assert inbox.list_mail(store, job_id=realistic["interview"])[0]["id"] == "m8"


def test_interview_messages_and_correspondence_correction(realistic, dashboard, store):
    from jobbot import jobs

    p = dashboard
    goto(p, "Applications")
    p.get_by_role("button", name="Interviews", exact=True).click()
    p.get_by_role("button", name="Example Works").click()
    stage = p.get_by_role("combobox", name="Interview stage", exact=True)
    expect(stage).to_have_count(1)
    stage.select_option("scheduled")
    p.get_by_label("Local date and time").fill("2027-07-12T09:15")
    p.get_by_role("button", name="Save interview").click()
    expect(p.locator("dialog .badge.scheduled")).to_be_visible()
    with store.tx(write=False) as db:
        assert jobs.application(db, realistic["interview"])["interview_stage"] == "scheduled"
    p.get_by_role("button", name="Messages (2)").click()
    expect(stage).to_have_count(0)
    expect(p.locator("dialog .mail .badge.receipt")).to_have_text("Applications · Application received")
    expect(p.locator("dialog .mail .badge.interview")).to_have_text("Follow-ups · Interview")
    expect(p.get_by_text("This message confirms the linked application.")).to_be_visible()
    expect(p.get_by_text("Please schedule an interview.")).to_be_visible()
    p.get_by_role("button", name="Correct link").first.click()
    expect(p.get_by_role("combobox", name="Opening", exact=True).locator("option")).to_have_count(5)
    categories = p.get_by_role("combobox", name="Category", exact=True)
    expect(categories.locator("option[value=receipt]")).to_have_text(
        "Applications · Application received"
    )
    expect(categories.locator("option[value=rejection]")).to_have_text("Rejections")
    p.get_by_role("combobox", name="Opening", exact=True).select_option(realistic["interview"])
    p.get_by_role("combobox", name="Category", exact=True).select_option("recruiter")
    p.get_by_role("button", name="Save link").click()
    expect(p.get_by_role("button", name="Save link")).to_have_count(0)
    fits(p)
    p.get_by_role("button", name="History", exact=True).click()
    expect(p.get_by_text("Reference · m0")).to_be_visible()
    p.get_by_role("button", name="Close", exact=True).click()
    p.get_by_role("button", name="Applications", exact=True).click()
    p.get_by_role("searchbox").fill("Orchard")
    expect(p.locator("button.jobrow")).to_have_count(1)
    p.get_by_role("button", name="Bright Orchard").click()
    expect(p.get_by_text("Original posting")).to_have_attribute(
        "href", "https://boards.example/jobs/351"
    )


def test_review_exact_selected_drafts_and_edit_after_approval(realistic, dashboard, store):
    from jobbot import outreach

    p = dashboard
    p.get_by_role("button", name="Messages to approve 2").click()
    tabs = p.get_by_role("group", name="Networking views")
    expect(tabs.get_by_role("button")).to_have_text(["Prospects", "Drafts", "Contacted", "Replied"])
    expect(p.get_by_label("Message filter")).to_have_count(0)
    expect(p.get_by_role("button", name="Approved messages", exact=False)).to_have_count(0)
    p.get_by_label("Select Contact 1").check()
    review = p.get_by_role("button", name="Review selected")
    review.click()
    dialog = p.get_by_role("dialog")
    expect(dialog.get_by_text("Contact 1", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Contact 0", exact=True)).to_have_count(0)
    expect(dialog.get_by_text("No selected channel", exact=False)).to_be_visible()
    dialog.get_by_role("button", name="Approve 1 selected").click()
    expect(dialog).to_have_count(0)
    expect(p.get_by_text("Contact 1", exact=True)).to_have_count(0)
    assert [d["name"] for d in outreach.get_outreach_review(store, state="review")] == ["Contact 0"]
    p.get_by_role("button", name="Approved messages · 1", exact=True).click()
    expect(tabs.get_by_role("button", name="Drafts")).to_have_attribute("aria-pressed", "true")
    p.get_by_role("button", name="Edit", exact=True).click()
    p.get_by_role("textbox", name="Message", exact=True).fill("What tools help with data quality?")
    p.get_by_label("Resume.pdf").check()
    p.get_by_role("button", name="Save draft").click()
    expect(p.get_by_text("No matching messages")).to_be_visible()
    p.get_by_role("button", name="Back to drafts", exact=True).click()
    expect(p.get_by_text("What tools help with data quality?")).to_be_visible()
    p.get_by_label("Select Contact 0").check()
    p.get_by_label("Select Contact 1").check()
    review.click()
    expect(dialog.get_by_role("button", name="Resume.pdf")).to_be_visible()
    expect(dialog.get_by_text("What tools help with data quality?")).to_be_visible()
    dialog.get_by_role("button", name="Approve 2 selected").click()
    expect(p.get_by_text("No matching messages")).to_be_visible()
    with store.tx(write=False) as db:
        assert (
            db.execute("SELECT count(*) FROM outreach_drafts WHERE state='approved'").fetchone()[0] == 2
        )
        assert db.execute("SELECT count(*) FROM outreach_attempts").fetchone()[0] == 0
    p.set_viewport_size({"width": 390, "height": 844})
    p.get_by_role("button", name="Prospects", exact=True).click()
    expect(p.get_by_text("Prospects found")).to_be_visible()
    fits(p)


def test_networking_research_controls_open_the_queued_session(dashboard, store):
    from jobbot import network

    p = dashboard
    goto(p, "Networking")
    p.get_by_role("button", name="Prospects", exact=True).click()
    expect(p.get_by_text("No research sessions")).to_be_visible()
    p.get_by_role("button", name="Daily research").click()
    expect(p.get_by_text("Research is queued for Dot", exact=False)).to_be_visible()
    daily = network.start_daily_networking(store)["id"]
    expect(p.get_by_label("Research session")).to_have_value(daily)
    p.get_by_role("button", name="Extra session").click()
    expect(p.get_by_label("Research session")).not_to_have_value(daily)
    assert len(network.get_networking_targets(store)) == 2
    p.get_by_role("button", name="Daily research").click()
    expect(p.get_by_label("Research session")).to_have_value(daily)
    assert len(network.get_networking_targets(store)) == 2
    with store.tx() as db:
        db.execute("UPDATE networking_searches SET deadline=0 WHERE id=?", (daily,))
    p.reload()
    p.get_by_label("Research session").select_option(daily)
    expect(p.get_by_text("Timed out", exact=True)).to_be_visible()
    expect(
        p.get_by_text("No queries were completed before the time limit.", exact=False)
    ).to_be_visible()


@pytest.fixture
def pending_delivery(store):
    from test_outreach import approved, consume, drafts, permit, reserve

    draft = approved(store, drafts(store)[0])
    permit(store)
    consume(store, reserve(store, draft))
    return draft


def test_networking_delivery_verification_remains_accessible(pending_delivery, dashboard):
    p = dashboard
    p.get_by_role("button", name="Deliveries to verify 1").click()
    expect(p.get_by_role("heading", name="Verify delivery · 1")).to_be_visible()
    expect(p.get_by_text(pending_delivery["name"], exact=True)).to_be_visible()
    p.get_by_role("button", name="Verify delivery", exact=True).click()
    expect(p.get_by_role("dialog", name="Reconcile delivery")).to_be_visible()
    p.keyboard.press("Escape")
    p.get_by_role("button", name="Back to drafts").click()
    expect(p.get_by_role("heading", name="Drafts · 1")).to_be_visible()


def test_first_run_profile_documents_and_settings(dashboard, store):
    import base64

    from factory import pdf

    from jobbot import config

    p = dashboard
    expect(p.get_by_text("Contact research", exact=True)).to_have_count(0)
    expect(p.get_by_text("0 active · 0 queued")).to_have_count(0)
    p.get_by_role("button", name="Add your profile").click()
    p.get_by_label("Full name").fill("Test Candidate")
    p.get_by_label("Email", exact=True).fill("user@example.test")
    p.get_by_label("Confirmed skills").fill("SQL\nPython")
    p.get_by_label("All years per tool").fill("SQL = 5")
    p.get_by_label("Professional years per tool").fill("SQL = 3")
    p.get_by_label("Production years per tool").fill("SQL = 1.5")
    p.get_by_role("button", name="Save profile").click()
    expect(p.get_by_text("Changes saved", exact=True)).to_be_visible()
    saved = config.candidate_settings(store)["profile"]
    assert saved["skills"] == ["SQL", "Python"]
    assert saved["tool_years"] == {"SQL": 5}
    assert saved["professional_tool_years"] == {"SQL": 3}
    assert saved["production_tool_years"] == {"SQL": 1.5}
    p.get_by_role("button", name="Documents", exact=True).click()
    p.get_by_label("PDF document").set_input_files(
        {"name": "Profile.pdf", "mimeType": "application/pdf", "buffer": base64.b64decode(pdf())}
    )
    p.get_by_role("button", name="Upload PDF").click()
    p.get_by_role("button", name="Use résumé").click()
    expect(p.get_by_text("In use", exact=True)).to_be_visible()
    assert config.candidate_settings(store)["resume"]
    p.get_by_role("button", name="Job preferences", exact=True).click()
    p.get_by_label("Target roles").fill("Systems Engineer")
    p.get_by_text("Title exclusions and search notes").click()
    p.get_by_label("Skip titles containing").fill("Senior\nTeam Lead")
    p.get_by_label("Notes for Dot").fill("Prefer simulation tools.")
    p.get_by_label("Remote", exact=True).check()
    p.get_by_role("button", name="Save preferences").click()
    expect(p.get_by_text("Unsaved changes", exact=True)).to_have_count(0)
    assert config.candidate_settings(store)["preferences"]["arrangements"] == ["remote"]
    assert config.candidate_settings(store)["preferences"]["excluded_title_terms"] == [
        "Senior",
        "Team Lead",
    ]
    assert config.candidate_settings(store)["preferences"]["search_notes"] == "Prefer simulation tools."
    goto(p, "Overview")
    expect(p.get_by_text("Needs you", exact=True)).to_be_visible()
    expect(p.get_by_text("Finish setup", exact=True)).to_have_count(0)
    p.set_viewport_size({"width": 390, "height": 844})
    goto(p, "Settings")
    for section in [
        "answers",
        "sources",
        "networking",
        "schedules",
        "connections",
        "models",
        "usage",
        "runs",
        "permissions",
    ]:
        p.get_by_label("Settings section").select_option(section)
        expect(p.locator(".settings section h2").first).to_have_text(
            p.locator(".settings-select option:checked").inner_text()
        )
        expect(p.locator(".loading")).to_have_count(0)
        if section == "connections":
            expect(p.get_by_text("Gmail labels", exact=True)).to_be_visible()
            p.get_by_text("How to connect", exact=True).click()
            expect(p.get_by_text("connect-gmail labels $client")).to_be_visible()
        fits(p)
    expect(p.get_by_text("Gmail labels", exact=True)).to_be_visible()
    expect(p.locator(".settings .badge.off")).to_have_count(5)
    p.get_by_role("button", name="Lock dashboard").click()
    expect(p.get_by_text("Dashboard locked")).to_be_visible()
    p.reload()
    expect(p.get_by_text("Dashboard locked")).to_be_visible()


def test_dashboard_accessibility(realistic, dashboard):
    from jobbot.db import ROOT

    p = dashboard
    p.add_init_script(path=ROOT / "node_modules" / "axe-core" / "axe.min.js")
    p.reload()
    issues = {}
    for view in ["Overview", "Applications", "Networking", "Settings"]:
        goto(p, view)
        expect(p.locator(".loading")).to_have_count(0)
        fits(p)
        failures = p.evaluate("""async () => {
          await document.fonts.ready
          const tags = ['wcag2a','wcag2aa','wcag21a','wcag21aa']
          const result = await axe.run(document, {runOnly:{type:'tag',values:tags}})
          return result.violations.map(v => [v.id, v.nodes.slice(0,3).map(n => [n.target,n.failureSummary])])
        }""")
        if failures:
            issues[view] = failures
    assert not issues, str(issues)


@pytest.fixture
def imported(store, tmp_path):
    from test_migration import write_export

    from jobbot import migration

    path = write_export(
        tmp_path / "private.json",
        answers=[
            {
                "id": "a1",
                "prompt": "Primary programming language?",
                "answer": "Python",
                "scope": {},
                "source": "user",
                "approved": True,
            }
        ],
        preferences=[{"id": "salary_min", "key": "salary_min", "value": 110000}],
    )
    migration.migrate(store, path, apply=True)


def test_review_private_history(imported, dashboard, store):
    from jobbot import knowledge

    p = dashboard
    goto(p, "Settings")
    p.get_by_text("Advanced", exact=True).click()
    p.get_by_role("button", name="Imported history", exact=True).click()
    p.get_by_text("Import report", exact=False).first.click()
    expect(p.get_by_text("Backup before the last import", exact=False)).to_be_visible()
    search = p.get_by_role("searchbox", name="Search imported records")
    search.press_sequentially("language", delay=45)
    expect(search).to_have_value("language")
    p.get_by_text("Primary programming language?", exact=False).first.click()
    expect(p.get_by_text("Python", exact=True)).to_be_visible()
    assert not knowledge.saved_answers(store)
    apply = p.get_by_role("button", name="Save as a reusable answer")
    p.once("dialog", lambda dialog: dialog.accept())
    apply.click()
    expect(apply).to_have_count(0)
    assert knowledge.saved_answers(store)[0]["answer"] == "Python"
    p.set_viewport_size({"width": 390, "height": 844})
    p.get_by_label("Record type").select_option("preferences")
    p.get_by_text("salary_min", exact=False).first.click()
    expect(p.get_by_role("button", name="Use this preference")).to_be_visible()
    fits(p)


@pytest.fixture
def inbox_question(store):
    from test_correspondence import conversation_with_followup

    from jobbot import activation, graph, inbox, network
    from jobbot.db import now

    first, _ = conversation_with_followup(store)
    reply = {
        **first,
        "id": "second",
        "received_at": now() + 2,
        "internet_message_id": "<second@example.test>",
        "subject": "Re: Interview invitation",
        "body": "Are you available for an interview next week?",
    }
    with store.tx() as db:
        assert inbox.ingest(db, reply)
    (review,) = [item for item in graph.get_work(store) if "mail" in item["step"]]
    claim = graph.claim_task(store, review["id"], "reviewer")
    graph.report_task(store, review["id"], claim["token"], "complete", "Check the role with the sender.")
    activation.disable_permission(store, "email")
    network.save_networking(
        store, network.Networking(target=4, search_limit=1, technical_fields=["Data reliability"])
    )
    network.start_daily_networking(store)
    return reply


def test_mixed_reply_review_and_daily_target_at_phone_width(inbox_question, dashboard, store):
    from jobbot import inbox

    p = dashboard
    p.set_viewport_size({"width": 390, "height": 844})
    p.get_by_role("button", name="Inbox matches to review 1").click()
    expect(p.get_by_label("Only messages needing review")).to_be_checked()
    p.get_by_role("button", name=inbox_question["subject"], exact=False).click()
    expect(p.get_by_text("Check the role with the sender.", exact=False)).to_be_visible()
    p.get_by_role("button", name="Dismiss", exact=True).click(timeout=2500)
    expect(p.get_by_text("No messages in this view")).to_be_visible()
    assert not inbox.list_mail(store, review=True)
    assert inbox.list_mail(store)[0]["conversation_id"]
    goto(p, "Overview")
    expect(p.get_by_text("0 / 4 ready")).to_be_visible()
    fits(p)


@pytest.fixture
def workflow_job(store):
    from factory import configured, queued

    from jobbot import graph

    configured(store, active=False)
    job_id = queued(store, company="Example Labs")
    [run] = graph.workflow_status(store)
    graph.control_run(store, run["id"], "pause")
    return job_id, run["id"]


def test_workflow_identification_and_cancellation_at_phone_width(workflow_job, dashboard, store):
    from jobbot import graph

    p = dashboard
    p.set_viewport_size({"width": 390, "height": 844})
    goto(p, "Settings")
    p.get_by_label("Settings section").select_option("runs")
    row = p.get_by_role("article", name="Systems Engineer at Example Labs")
    expect(row).to_contain_text(workflow_job[1])
    expect(row.get_by_role("button", name="Resume workflow")).to_be_enabled()
    row.get_by_role("button", name="Open application").click()
    expect(p.get_by_role("dialog")).to_contain_text("Systems Engineer")
    p.keyboard.press("Escape")
    fits(p)
    row.get_by_role("button", name="Cancel workflow").click()
    dialog = p.get_by_role("dialog")
    expect(dialog).to_contain_text(workflow_job[1])
    dialog.get_by_role("button", name="Keep workflow").click()
    assert graph.workflow_status(store)[0]["control"] == "paused"
    row.get_by_role("button", name="Cancel workflow").click()
    dialog.get_by_role("button", name="Cancel workflow").click()
    expect(p.get_by_text("No open workflows")).to_be_visible()
    p.get_by_role("button", name="History", exact=True).click()
    expect(row).to_contain_text("Cancelled")
    fits(p)


@pytest.fixture
def repair_job(store):
    from factory import configured, posting

    from jobbot import dashboard as api
    from jobbot import jobs, review

    configured(store, active=False)
    job_id = jobs.import_job(store, posting(description=""))["job_id"]
    review.correct_posting(
        store,
        job_id,
        api.application_detail(store, job_id)["review"]["revision"],
        review.PostingChanges(
            apply_url="https://boards.example/jobs/347/apply",
            description="Design simulation tooling. German fluency is mandatory.",
        ),
        True,
    )
    return job_id


def test_repair_review_queue_and_withdrawal_in_dashboard(repair_job, dashboard, store):
    from jobbot import dashboard as api

    p = dashboard
    p.get_by_role("button", name="Roles to assess 1").click()
    p.get_by_role("button", name="Example Works", exact=False).click()
    dialog = p.get_by_role("dialog")
    expect(dialog.get_by_role("link", name="Employer application")).to_have_attribute(
        "href", "https://boards.example/jobs/347/apply"
    )
    expect(dialog.get_by_text("Correct posting details", exact=True)).to_have_count(0)
    expect(dialog.get_by_text("Record a manual submission", exact=True)).to_have_count(0)
    expect(dialog.get_by_text("Verify the earlier attempt", exact=True)).to_have_count(0)
    expect(dialog.get_by_role("button", name="Reassess fit")).to_have_count(0)
    expect(dialog.get_by_role("button", name="Research contacts")).to_have_count(0)
    expect(dialog.get_by_role("button", name="Skip job")).to_be_enabled()
    dialog.get_by_text("Confirm a requirement", exact=True).click()
    dialog.get_by_label("How you meet").fill("Synthetic note on professional fluency")
    dialog.get_by_label("I meet this specific").check()
    dialog.get_by_role("button", name="Confirm and continue").click()
    expect(dialog.get_by_text("Confirmed for this opening", exact=True)).to_be_visible()
    p.once("dialog", lambda d: d.accept())
    dialog.get_by_role("button", name="Trust and queue").click()
    expect(dialog.get_by_text("Queue blocker", exact=True)).to_be_visible()
    p.keyboard.press("Escape")
    p.set_viewport_size({"width": 390, "height": 844})
    goto(p, "Overview")
    p.get_by_role("button", name="Queue blockers 1").click()
    p.get_by_role("button", name="Example Works", exact=False).click()
    expect(dialog.get_by_text("Application permission is off", exact=False)).to_be_visible()
    dialog.get_by_text("Confirmed for this opening", exact=True).click()
    expect(dialog.get_by_text("Synthetic note on professional fluency", exact=True)).to_be_visible()
    fits(p)
    dialog.get_by_role("button", name="Withdraw confirmation").click()
    expect(dialog.get_by_text("Open questions", exact=True)).to_be_visible()
    assert api.application_detail(store, repair_job)["application"]["stage"] == "review"
    dialog.get_by_role("button", name="History", exact=True).click()
    expect(dialog.get_by_text("Posting corrections", exact=True)).to_be_visible()
    fits(p)


@pytest.fixture
def unknown_arrangement(store):
    from factory import posting
    from test_guided_ranking import setup

    from jobbot import jobs

    setup(store)
    with store.tx() as db:
        save_setting(db, "paused", True)
        return jobs.record_job(db, posting(required_skills=["Rust"]), trusted=False)[0]


def test_guided_missing_arrangement_then_confirm_skill(unknown_arrangement, dashboard, store):
    from jobbot import dashboard as api

    p = dashboard
    p.set_viewport_size({"width": 390, "height": 844})
    p.get_by_role("button", name="Roles to assess 1").click()
    p.get_by_role("button", name="Example Works", exact=False).click()
    dialog = p.get_by_role("dialog")
    dialog.get_by_label("Verified on the original posting").select_option("remote")
    dialog.get_by_role("button", name="Confirm arrangement").click()
    dialog.get_by_text("Confirm a requirement", exact=True).click()
    dialog.get_by_label("How you meet this requirement").fill("Built a parser in Rust.")
    dialog.get_by_label("I meet this specific requirement.").check()
    fits(p)
    dialog.get_by_role("button", name="Confirm and continue").click()
    expect(dialog.get_by_text("Confirmed for this opening", exact=True)).to_be_visible()
    detail = api.application_detail(store, unknown_arrangement)
    assert detail["posting"]["arrangement"] == "remote"
    assert detail["application"]["review_required"]
    assert detail["grade"]["assessment_pending"]


@pytest.fixture
def guided_review_job(store):
    from factory import posting
    from test_guided_ranking import response, setup

    from jobbot import intelligence, jobs

    setup(store)
    gap = "Three years of simulation work are unverified."
    with store.tx() as db:
        job_id, _ = jobs.record_job(db, posting(arrangement="remote"), trusted=True)
        result = response()["jobs"][0] | {"essential_gap": True, "gaps": [gap]}
        _, _, tracks = intelligence.context(db)
        assessment = intelligence.bind(
            intelligence.Assessment.model_validate(result),
            tracks,
            "test",
            jobs.job_data(db, job_id),
            intelligence.stamp(db, jobs.job_data(db, job_id), job_id),
            "",
        )
        save_setting(db, "rank:" + job_id, assessment)
        jobs.refresh_grade(db, job_id)
        save_setting(db, "paused", True)
    return job_id, gap


def test_guided_role_can_save_facts_and_skip(guided_review_job, dashboard, store):
    from jobbot import dashboard as api

    p = dashboard
    job_id, gap = guided_review_job
    p.get_by_role("button", name="Roles to assess 1").click()
    p.get_by_role("button", name="Example Works", exact=False).click()
    dialog = p.get_by_role("dialog")
    question = dialog.get_by_role("listitem").filter(has_text=gap)
    expect(question).to_be_visible()
    question.get_by_text("Provide missing facts", exact=True).click()
    dialog.get_by_label("Facts you can verify").fill("Four years of simulation projects.")
    dialog.get_by_role("button", name="Save facts for review").click()
    expect(dialog.get_by_text("Waiting for Codex to assess the updated facts.")).to_be_visible()
    assert api.application_detail(store, job_id)["review"]["clarifications"] == {
        gap: "Four years of simulation projects."
    }
    p.once("dialog", lambda d: d.accept())
    dialog.get_by_role("button", name="Skip job").click()
    expect(dialog.get_by_text("Skipped", exact=True)).to_be_visible()
    assert api.application_detail(store, job_id)["application"]["stage"] == "skipped"


@pytest.fixture(params=["reserved", "uncertain"])
def pending_application(store, request):
    from factory import configured, queued
    from test_applications import claim, reserve

    from jobbot import activation, applications

    configured(store)
    job_id = queued(store)
    token = claim(store, job_id)
    attempt_id = reserve(store, job_id, token)
    if request.param == "uncertain":
        applications.begin_dispatch(store, job_id, token, attempt_id)
        applications.record_submission_evidence(store, attempt_id, "verification")
    activation.disable_permission(store, "applications")
    return job_id, request.param


def test_pending_submission_verification_remains_accessible(pending_application, dashboard, store):
    from jobbot import dashboard as api

    job_id, state = pending_application
    p = dashboard
    p.get_by_role("button", name="Submissions to verify 1").click()
    p.get_by_role("button", name="Example Works", exact=False).click()
    dialog = p.get_by_role("dialog")
    expect(dialog.get_by_text("Verify the earlier attempt", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Record a manual submission", exact=True)).to_have_count(0)
    expect(dialog.get_by_text("Correct posting details", exact=True)).to_have_count(0)
    result = dialog.get_by_label("Verified result")
    expect(result).to_be_visible()
    expect(result.locator('option[value="uncertain"]')).to_have_count(0)
    outcome, evidence = (
        ("not_submitted", "Employer verified the form was never submitted")
        if state == "reserved"
        else ("confirmed", "Employer confirmed test application receipt")
    )
    result.select_option(outcome)
    dialog.get_by_label("Evidence or confirmation number").fill(evidence)
    dialog.get_by_label("The earlier browser session has stopped").check()
    if outcome == "not_submitted":
        p.once("dialog", lambda d: d.accept())
    dialog.get_by_role("button", name="Record evidence").click()
    expect(dialog.get_by_text("Verify the earlier attempt", exact=True)).to_have_count(0)
    expect(dialog.get_by_text("Record a manual submission", exact=True)).to_have_count(0)
    dialog.get_by_role("button", name="History", exact=True).click()
    expected_state = "disproved" if state == "reserved" else "confirmed"
    expect(dialog.get_by_text(f"Attempt · {expected_state.capitalize()}", exact=False)).to_be_visible()
    assert api.application_detail(store, job_id)["attempts"][0]["state"] == expected_state


@pytest.fixture
def ambiguous_records(store):
    from factory import configured, posting
    from test_inbox import letter

    from jobbot import inbox, jobs

    configured(store, active=False)
    jobs.import_job(
        store, posting(description="Build tools for simulations. German fluency is mandatory.")
    )
    with store.tx() as db:
        save_setting(db, "permissions", {"labels": True})
        inbox.ingest(
            db,
            letter(1, "Interview invitation", "Please schedule an interview. Write to hr@example.test."),
        )


def test_applications_links_to_unresolved_qualifications(ambiguous_records, dashboard):
    p = dashboard
    expect(p.get_by_role("button", name="Gmail labeling on")).to_have_count(0)
    expect(p.get_by_text("Applying and sending off", exact=True)).to_be_visible()
    goto(p, "Applications")
    expect(p.locator("button.jobrow")).to_have_count(0)
    review = p.get_by_role("button", name="Needs review", exact=True)
    review.click()
    expect(review).to_have_attribute("aria-pressed", "true")
    expect(p.get_by_text("These jobs have unconfirmed requirements.", exact=False)).to_be_visible()
    expect(p.get_by_role("button", name="Example Works", exact=False)).to_be_visible()
    p.get_by_role("button", name="Applications", exact=True).click()
    expect(p.locator("button.jobrow")).to_have_count(0)


def test_qualification_and_inbox_keep_manual_review_controls_on_mobile(
    ambiguous_records, dashboard, store
):
    from jobbot import inbox, models

    p = dashboard
    p.set_viewport_size({"width": 390, "height": 844})
    p.get_by_role("button", name="Roles to assess 1").click()
    expect(p.get_by_role("button", name="Needs review", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    p.get_by_role("button", name="Example Works", exact=False).click()
    expect(p.get_by_text("Confirm a requirement", exact=True)).to_be_visible()
    expect(p.get_by_role("button", name="Skip job", exact=True)).to_be_visible()
    expect(p.get_by_role("button", name="Review with selected evidence")).to_have_count(0)
    fits(p)
    p.keyboard.press("Escape")
    goto(p, "Overview")
    p.get_by_role("button", name="Inbox matches to review 1").click()
    message = p.get_by_role("button", name="Interview invitation", exact=False)
    expect(message.get_by_text("Received", exact=False)).to_be_visible()
    expect(message.locator(".mail-reason")).to_be_visible()
    expect(message).to_have_attribute("aria-expanded", "false")
    message.click()
    expect(p.get_by_role("button", name="Review with selected evidence")).to_have_count(0)
    expect(p.get_by_role("button", name="Link to job")).to_be_visible()
    expect(p.get_by_role("button", name="Dismiss")).to_be_visible()
    fits(p)
    assert not models.model_usage(store)["attempts"]
    assert inbox.list_mail(store, review=True)[0]["job_id"] is None


def test_draft_and_citations_follow_selected_opening_in_grouped_questions(realistic, dashboard, store):
    from jobbot.db import dump

    with store.tx() as db:
        for number, job in enumerate(realistic["questions"], 1):
            db.execute(
                "UPDATE questions SET suggestion=?,evidence=? WHERE job_id=?",
                (
                    f"Draft for job {number}",
                    dump([{"id": "role", "text": f"Role for job {number}"}]),
                    job,
                ),
            )
    p = dashboard
    p.get_by_role("button", name="Application questions 1").click()
    expect(p.get_by_text("Draft for job 1", exact=True)).to_be_visible()
    p.get_by_role("button", name="Use and edit").click()
    expect(p.get_by_label("Your answer")).to_have_value("Draft for job 1")
    p.get_by_role("radio", name="Use answer for").last.check()
    expect(p.get_by_text("Draft for job 2", exact=True)).to_be_visible()
    expect(p.get_by_text("Role for job 2", exact=True)).to_be_visible()
    expect(p.get_by_text("Draft for job 1", exact=True)).to_have_count(0)
    expect(p.get_by_label("Your answer")).to_have_value("")
    p.get_by_role("button", name="Use and edit").click()
    expect(p.get_by_label("Your answer")).to_have_value("Draft for job 2")
    p.get_by_role("radio", name="Use answer for").first.check()
    expect(p.get_by_label("Your answer")).to_have_value("Draft for job 1")


@pytest.fixture
def guided_recommendation(store, monkeypatch):
    from factory import posting
    from test_discovery import drain
    from test_guided_day import setup
    from test_guided_ranking import response

    from jobbot import discovery, intelligence

    setup(store)
    monkeypatch.setattr(intelligence, "decide", response)
    discovery.start_daily_search(store)
    drain(store, lambda _: [posting()])


@pytest.fixture
def automatic_recommendation(store):
    from test_shortlist import automatic

    return automatic(store)


def test_automatic_shortlist_does_not_request_approval(automatic_recommendation, dashboard):
    p = dashboard
    expect(p.get_by_text("Automatic applications", exact=True)).to_be_visible()
    expect(p.get_by_text("Select all pending", exact=True)).to_have_count(0)
    expect(p.get_by_role("checkbox", name="Select Systems Engineer at Example Works")).to_have_count(0)
    p.get_by_role("button", name="Revoke", exact=True).click()
    expect(p.get_by_role("checkbox", name="Select Systems Engineer at Example Works")).to_be_visible()


def test_guided_shortlist_and_both_documents(guided_recommendation, dashboard, store):
    from jobbot import shortlist

    p = dashboard
    p.set_viewport_size({"width": 390, "height": 844})
    expect(p.get_by_role("heading", name="Application shortlist")).to_be_visible()
    fits(p)
    p.get_by_role("checkbox", name="Select Systems Engineer at Example Works").check()
    p.get_by_role("button", name="Approve 1 selected").click()
    expect(p.get_by_text("Approval saved")).to_be_visible()
    assert shortlist.get_shortlist(store)["jobs"][0]["approved"]
    assert not system_status(store)["permissions"]["applications"]
    p.get_by_role("button", name="Revoke", exact=True).click()
    expect(p.get_by_text("Approval saved")).to_have_count(0)
    goto(p, "Settings")
    p.get_by_label("Settings section").select_option("documents")
    expect(p.locator(".badge").filter(has_text="AI implementation")).to_be_visible()
    expect(p.get_by_text("General", exact=True)).to_be_visible()
    fits(p)
    p.get_by_text("Change résumé choices").click()
    expect(p.locator('select[name="ai"] option:checked')).to_have_text("Implementation.pdf")
    expect(p.locator('select[name="general"] option:checked')).to_have_text("Resume.pdf")
    fits(p)
