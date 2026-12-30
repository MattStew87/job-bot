import pytest

from jobbot.mail_rules import alert_links, classify, correlate, match, possible_update, verification_code


@pytest.fixture
def msg():
    return {
        "id": "mail1",
        "thread_id": "thread1",
        "sender": "Recruiting <jobs@example.com>",
        "recipient": "candidate@example.test",
        "subject": "We received your application for Software Engineer at Example Labs.",
        "body": "Thank you for applying.",
        "received_at": 102,
        "sender_verified": True,
    }


@pytest.fixture
def job():
    return {
        "id": "job1",
        "company": "Example Labs",
        "title": "Software Engineer",
        "url": "https://example.com/jobs/software-engineer",
        "requisition": "REQ-42",
        "attempted_at": 100,
        "applied_at": None,
        "thread_ids": [],
    }


@pytest.mark.parametrize(
    ("subject", "body", "kind"),
    [
        ("Application update", "We will not move forward with your application.", "rejection"),
        (
            "Update",
            "Thank you for applying. Unfortunately we cannot move forward with your application.",
            "rejection",
        ),
        ("Update", "We can't proceed without your response.", "other"),
        ("Update", "We have not received your interview confirmation.", "other"),
        ("Interview confirmation pending", "Check your portal.", "other"),
        ("Interview invitation", "Select a time.", "interview"),
        ("Next step", "Please complete the technical assessment.", "assessment"),
        ("Your job offer", "", "offer"),
        ("New jobs for you", "", "alert"),
        ("Regarding a position", "Are you open to a new role?", "recruiter"),
        ("Your access code is 456789", "", "verification"),
        ("Update", "We're reviewing the progress today.", "other"),
        (
            "Re: Application received",
            "Can you tell me more?\n\nOn Tuesday, Example wrote:\nYour application was received.",
            "other",
        ),
        ("Application received", "We regret to inform you we will not be moving forward.", "rejection"),
        (
            "Application received",
            "If you're a match, we may schedule an interview. Thank you for applying.",
            "receipt",
        ),
    ],
)
def test_classifies_job_mail(subject, body, kind):
    assert classify({"subject": subject, "body": body}) == kind


@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        ("An update on your application", "Please visit our candidate portal.", True),
        ("Candidate application status", "Your status has changed.", True),
        ("Assessment deadline", "Your deadline is Friday.", True),
        ("Next steps", "Can you share your availability for a call?", True),
        ("Next steps", "We would like to schedule a conversation.", True),
        ("Newsletter", "How to check your application status.", False),
        ("Job tips", "Prepare before an assessment deadline.", False),
        ("Your account", "Update your email preferences.", False),
        ("Next steps", "If selected, we may schedule a call.", False),
    ],
)
def test_unfamiliar_ats_updates_surface_only_for_review(msg, job, monkeypatch, subject, body, expected):
    monkeypatch.setattr("jobbot.mail_rules._ATS_DOMAINS", ("board.example.test",))
    notice = {**msg, "subject": subject, "body": body, "sender": "team@board.example.test"}
    assert classify(notice) == "other"
    assert possible_update(notice) is expected
    assert match(notice, [job]) is None
    assert not possible_update({**notice, "sender": "news@board.example.test.invalid"})


@pytest.mark.parametrize(
    "body",
    [
        "We reviewed your application and won’t be moving forward until you share your availability.",
        "We have some questions and will not proceed until you reply.",
        "We will not move forward with your application unless you reply.",
        "We decided not to proceed without your references.",
        "We won't be continuing, pending confirmation.",
        "We would like to schedule a call.",
        "We will not move forward. Please schedule a call to discuss a different position.",
        "Could you send us your availability?",
        "Reminder: your assessment deadline is tomorrow.",
        "Unfortunately, your background isn’t quite the match we need.",
    ],
)
def test_polite_intro_never_proves_a_conditional_or_unclear_decision(msg, job, monkeypatch, body):
    monkeypatch.setattr("jobbot.mail_rules._ATS_DOMAINS", ("board.example.test",))
    notice = {
        **msg,
        "sender": "jobs@board.example.test",
        "subject": "Your application for Software Engineer at Example Labs",
        "body": "Thanks for applying. " + body,
    }
    assert classify(notice) == "other"
    assert possible_update(notice)
    result = correlate(notice, [job])
    assert not result.current and result.receipt_for is None


def test_hypothetical_next_steps_do_not_override_application_confirmation(msg):
    assert classify({**msg, "body": "If selected, we may schedule a quick call."}) == "receipt"
    assert classify({**msg, "body": "Please complete the coding challenge."}) == "assessment"


@pytest.mark.parametrize(
    ("subject", "body", "category"),
    [
        (
            "Your application for our Developer, Tools role at Example Labs",
            "We considered your application and unfortunately are going in a direction that better fits our plans. Example Labs Recruiting",
            "rejection",
        ),
        (
            "Thanks for your interest",
            "Thanks for applying. We reviewed your application and won’t be moving forward.",
            "rejection",
        ),
        (
            "Application received",
            "We decided to go in a different direction.",
            "rejection",
        ),
        (
            "Application received",
            "If we decide to go in a different direction, we will let you know.",
            "receipt",
        ),
        (
            "Your application",
            "We reviewed it and won't be moving forward. We invite you to interview for another role.",
            "other",
        ),
    ],
)
def test_hiring_decision_beats_opening_or_signoff(subject, body, category):
    assert classify({"subject": subject, "body": body}) == category


def test_rejection_with_comma_in_title_and_several_openings(msg, job):
    notice = {
        **msg,
        "subject": "Your application for our Developer, Tools role at Example Labs",
        "body": "We decided not to proceed.",
    }
    role = {**job, "title": "Developer, Tools"}
    other = {**job, "id": "job2", "title": "Developer"}
    assert match(notice, [role, other]) == "job1"
    assert match(notice, [other]) is None
    assert match({**notice, "sender_verified": False}, [role]) is None


def test_only_a_named_rejection_can_prefer_one_submission_over_unattempted_duplicates(msg, job):
    notice = {**msg, "body": "We decided not to move forward."}
    duplicate = {**job, "id": "job2", "attempted_at": None}
    assert match(notice, [duplicate, job]) == "job1"
    assert match(notice, [duplicate, job, {**job, "id": "job3"}]) is None
    assert match(msg, [duplicate, job]) is None
    assert match({**notice, "subject": "Application for Software Engineer"}, [duplicate, job]) is None


def test_application_title_precedes_a_second_thank_you_in_shared_ats_mail(msg, job, monkeypatch):
    monkeypatch.setattr("jobbot.mail_rules._ATS_DOMAINS", ("board.example.test",))
    notice = {
        **msg,
        "sender": "jobs@board.example.test",
        "subject": "Thanks for your interest in Example Labs",
        "body": "Thanks for applying to the Software Engineer role at Example Labs and for your time. We read your application and won't be moving forward.",
    }
    assert match(notice, [job]) == "job1"
    assert match(notice, [job, {**job, "id": "job2"}]) is None
    assert match(notice, [{**job, "company": "Other"}]) is None
    assert match({**notice, "body": notice["body"] + " Application for Analyst role."}, [job]) is None


@pytest.mark.parametrize(
    ("sender", "subject", "body", "kind"),
    [
        (
            "jobs@example.test",
            "Welcome to our career site!",
            "Complete your profile and explore job opportunities.",
            "other",
        ),
        (
            "jobs@example.test",
            "Welcome to Example Careers",
            "Your onboarding checklist: upload a resume, find new job opportunities and meet our recruiting team.",
            "other",
        ),
        (
            "news@linkedin.test",
            "Your weekly hiring trends",
            "Discover which companies are hiring and explore job opportunities.",
            "other",
        ),
        (
            "premium@linkedin.test",
            "Get more from your LinkedIn Premium perks",
            "Connect with a recruiter and discover job opportunities.",
            "other",
        ),
        (
            "premium@linkedin.test",
            "Get more from your LinkedIn Premium perks",
            "Discover a new opening that matches your profile.",
            "other",
        ),
        (
            "jobs@example.test",
            "Welcome to Example Careers",
            "We received your application for the Analyst role.",
            "receipt",
        ),
        ("jobs@example.test", "Welcome to Example Careers", "Are you open to a new role?", "recruiter"),
        (
            "messages@linkedin.test",
            "New InMail from a recruiter",
            "Are you open to a new role?",
            "recruiter",
        ),
        (
            "news@linkedin.test",
            "Your weekly hiring trends",
            "We invite you to interview for the Analyst role.",
            "interview",
        ),
        (
            "jobs@example.test",
            "Welcome to Example Careers",
            "We regret to inform you that we will not move forward with your application.",
            "rejection",
        ),
        ("jobs@example.test", "Welcome to Example Careers", "Your application is incomplete.", "other"),
        ("jobs@example.test", "Recruiter", "Explore another opening.", "recruiter"),
    ],
)
@pytest.mark.usefixtures("linkedin_domain")
def test_promotional_subjects_only_suppress_generic_recruiting_content(sender, subject, body, kind):
    assert classify({"sender": sender, "subject": subject, "body": body}) == kind


@pytest.mark.parametrize(
    ("sender", "subject", "body", "kind"),
    [
        ("synthetic@wellfound.test", "New job: Analyst and 4 more matches - Wellfound", "", "alert"),
        (
            "synthetic@linkedin.test",
            "You may be a fit for the Analyst role - Actively recruiting",
            "Explore this opportunity.",
            "alert",
        ),
        ("synthetic@linkedin.test", "Data Engineer at Example and 12 more jobs", "", "alert"),
        ("synthetic@example.test", "Data Engineer at Example and 12 more jobs", "", "other"),
        (
            "synthetic@linkedin.test.example.test",
            "Data Engineer at Example and 12 more jobs",
            "",
            "other",
        ),
        (
            "synthetic@wellfound.test",
            "New job: Analyst and 4 more matches - Wellfound",
            "We have received your application for the Analyst role.",
            "receipt",
        ),
        (
            "synthetic@linkedin.test",
            "You may be a fit for the Analyst role - Actively recruiting",
            "We invite you to interview for the Analyst role.",
            "interview",
        ),
        (
            "synthetic@linkedin.test",
            "Data Engineer at Example and 12 more jobs",
            "We have decided not to move forward with your application.",
            "rejection",
        ),
    ],
)
@pytest.mark.usefixtures("linkedin_domain")
def test_board_alert_subjects_preserve_outcomes(sender, subject, body, kind, monkeypatch):
    monkeypatch.setattr("jobbot.mail_rules._WELLFOUND_DOMAIN", "wellfound.test")
    assert classify({"sender": sender, "subject": subject, "body": body}) == kind


def test_matches_unique_role_with_employer_and_application_evidence(msg, job):
    assert classify(msg) == "receipt"
    assert match(msg, [job]) == "job1"
    assert match({**msg, "sender_verified": False}, [job]) is None
    assert match({**msg, "received_at": 99}, [job]) is None
    assert match(msg, [{**job, "attempted_at": None}]) is None
    assert match(msg, [job, {**job, "id": "job2"}]) is None
    assert match({**msg, "sender": "jobs@example.com.untrusted.test"}, [job]) is None
    assert match(msg, [{**job, "title": "Senior Software Engineer"}]) is None


@pytest.mark.usefixtures("linkedin_domain")
def test_board_digests_with_only_a_role_as_subject(monkeypatch):
    monkeypatch.setattr("jobbot.mail_rules._HANDSHAKE_DOMAIN", "handshake.test")
    for sender, body in [
        ("jobs@linkedin.test", "Your job alert. View job. See all jobs"),
        ("jobs@notifications.handshake.test", "New job. View job. Job recommendations"),
        ("jobs@notifications.handshake.test", "New matches for your search. View more jobs"),
    ]:
        msg = {"subject": "Data Engineer at Example", "sender": sender, "body": body}
        assert classify(msg) == "alert"
        assert classify({**msg, "sender": "fake@example.test"}) == "other"
        assert classify({**msg, "subject": "Re: Data Engineer"}) == "other"


def test_thread_and_requisition_evidence_fail_closed_on_conflict(msg, job):
    company_only = {**msg, "subject": "Thank you for applying to Example Labs"}
    assert match(company_only, [job]) is None
    assert match(company_only, [{**job, "thread_ids": ["thread1"]}]) == "job1"
    assert match({**company_only, "body": "Requisition: REQ-42"}, [job]) == "job1"
    wrong_job = {**job, "id": "job2", "title": "Analyst", "thread_ids": ["thread1"]}
    assert match(msg, [job, wrong_job]) is None
    assert match({**msg, "body": "Job ID: REQ-98"}, [job]) is None
    assert match({**msg, "body": "Application for Analyst role."}, [job]) is None
    assert match({**msg, "body": "Application for Software Engineer at Other Employer."}, [job]) is None


def test_shared_ats_requires_employer_and_role_or_requisition(msg, job, monkeypatch):
    monkeypatch.setattr("jobbot.mail_rules._ATS_DOMAINS", ("board.example.test",))
    ats = {**msg, "sender": "jobs@board.example.test"}
    assert match(ats, [job]) == "job1"
    assert match({**ats, "subject": "Application received: Software Engineer"}, [job]) is None
    assert match({**ats, "subject": "Application received at Example Labs"}, [job]) is None


def test_alerts_return_only_clean_posting_urls_from_authenticated_source(msg):
    alert = {
        **msg,
        "subject": "Your new jobs",
        "body": (
            "https://example.com/jobs/123?tracker=private#anchor\n"
            "https://example.com/jobs/123\n"
            "https://example.com/jobs/redirect/1\n"
            "https://example.com/jobs/\x25123%2f..%2f1\n"
            "https://example.com.untrusted.test/jobs/1\n"
            "https://example.com@untrusted.test/jobs/1\n"
            "http://example.com/jobs/3\n"
            "https://example.com/login\n"
        ),
        "links": ["https://example.com/positions/4?token=hidden"],
    }
    assert alert_links(alert) == ["https://example.com/jobs/123", "https://example.com/positions/4"]
    assert alert_links({**alert, "sender_verified": False}) == []


def test_verification_code_is_bound_to_issuer_recipient_employer_and_attempt(msg):
    message = {
        **msg,
        "sender": "verification@example.com",
        "subject": "Verify your email for Example Labs",
        "body": "Use this verification code:\n\n123456",
        "delivered_to": "candidate@example.test",
    }
    criteria = dict(
        issuer="verification@example.com",
        recipient="candidate@example.test",
        employer="Example Labs",
        attempted_at=100,
        now=110,
    )
    assert verification_code(message, **criteria) == "123456"
    for changes in [
        {"issuer": "other@example.com"},
        {"issuer": "example.com.untrusted.test"},
        {"recipient": "different@example.test"},
        {"employer": "Other Labs"},
        {"attempted_at": 103},
        {"now": 1001},
    ]:
        assert verification_code(message, **(criteria | changes)) is None
    assert verification_code({**message, "sender_verified": False}, **criteria) is None
    assert verification_code({**message, "delivered_to": "elsewhere@example.test"}, **criteria) is None
    assert (
        verification_code(
            {**message, "body": "Use this verification code: 123456 or 543210"}, **criteria
        )
        is None
    )


@pytest.mark.parametrize("domain", ["com", "gmail.com", "co.uk", ["example.com"], 2027])
def test_a_shared_or_invalid_employer_domain_is_never_enough(msg, job, domain):
    sender = "jobs@example.com"
    if domain in ("gmail.com", "co.uk"):
        sender = sender.replace("example.com", domain)
    assert match({**msg, "sender": sender}, [{**job, "employer_domain": domain}]) is None
