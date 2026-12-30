import pytest
from factory import configured, posting, queued
from test_inbox import letter, uncertain

from jobbot import applications, inbox, jobs, outcomes

TITLE = "Software Engineer II, Fullstack (Platform Tools)"
SENIOR = "Senior Software Engineer, Fullstack (Platform Tools)"
DECISION = "We decided not to proceed with your application."
SUBJECT = "Thanks for Your Interest in Example Works!"


@pytest.fixture(autouse=True)
def ats(monkeypatch):
    monkeypatch.setattr("jobbot.mail_rules._ATS_DOMAINS", ("board.example.test",))


def footer(title):
    return (
        "If you’ve applied for more than one position at Example Works, "
        f"please note that this update applies only to the {title} role."
    )


def applied(store, title, number=347):
    job = jobs.import_job(store, posting(number, title=title, employer_domain="example.test"))["job_id"]
    applications.resolve_submission(store, job, "confirmed", f"Portal receipt {number}", True)
    return job


def receive(store, body, subject=SUBJECT, **extra):
    with store.tx() as db:
        assert inbox.ingest(db, letter(1, subject, body, sender="jobs@board.example.test", **extra))
    return inbox.list_mail(store)[0]


def test_final_role_disambiguates_a_rejection_without_proving_submission(store):
    configured(store)
    job = applied(store, TITLE)
    other = applied(store, "Systems Engineer", 348)
    item = receive(store, DECISION + "\n" + footer(TITLE))
    assert item["job_id"] == job and not item["review"]
    assert item["review_reason"] is None and not item["receipt_proven"]
    assert applications.inspect_application(store, job)["stage"] == "rejected"
    assert applications.inspect_application(store, other)["stage"] == "applied"


@pytest.mark.parametrize("closing", ["", "We appreciate your interest in working with us."])
def test_level_difference_is_explained_but_never_matched(store, closing):
    configured(store)
    job = applied(store, TITLE)
    subject = f"Thank you for your interest in {SENIOR} at Example Works!"
    item = receive(store, f"{DECISION} {closing}\n{footer(SENIOR)}", subject)
    assert item["job_id"] is None and item["review"]
    assert item["review_reason"] == "The email says Senior. The saved role is level II."
    assert applications.inspect_application(store, job)["stage"] == "applied"


def test_conflicting_final_role_blocks_an_otherwise_exact_match(store):
    configured(store)
    job = applied(store, TITLE)
    subject = f"Thank you for your interest in {TITLE} at Example Works!"
    item = receive(store, DECISION + "\n" + footer(SENIOR), subject)
    assert item["job_id"] is None and item["review"]
    assert item["review_reason"] == "The email names different roles."
    assert applications.inspect_application(store, job)["stage"] == "applied"


def test_named_company_can_explain_level_even_when_posting_domain_differs(store):
    configured(store)
    job = applied(store, TITLE)
    subject = f"Thank you for your interest in {SENIOR} at Example Works!"
    with store.tx() as db:
        inbox.ingest(
            db,
            letter(1, subject, DECISION + "\n" + footer(SENIOR), sender="hiring@other.test"),
        )
    item = inbox.list_mail(store)[0]
    assert item["review_reason"] == "The email says Senior. The saved role is level II."
    assert item["job_id"] is None and item["review"]
    assert applications.inspect_application(store, job)["stage"] == "applied"


@pytest.mark.parametrize(
    ("subject", "closing"),
    [
        (f"Application update: {SENIOR}", footer(TITLE)),
        (f"Update on your {SENIOR} candidacy", footer(TITLE)),
        ("Thanks for your interest in Another Employer!", footer(TITLE)),
        (f"Application for {TITLE} at Example Works", footer(SENIOR).replace(" role.", "\nrole.")),
        (f"Application for {TITLE} at Example Works", footer(SENIOR).replace(" role.", "…")),
    ],
)
def test_conflicting_or_incomplete_update_never_rejects_either_job(store, subject, closing):
    configured(store)
    submitted = [applied(store, TITLE), applied(store, SENIOR, 348)]
    item = receive(store, DECISION + "\n" + closing, subject)
    assert item["review"] and item["job_id"] is None
    for job in submitted:
        assert applications.inspect_application(store, job)["stage"] == "applied"


def test_decision_footer_cannot_confirm_a_pending_attempt(store):
    configured(store)
    job = uncertain(store)
    subject = "Application received: " + posting()["title"]
    item = receive(store, footer(SENIOR), subject)
    assert item["category"] == "receipt"
    assert item["job_id"] is None and item["receipt_job_id"] is None
    assert applications.inspect_application(store, job)["stage"] == "awaiting_confirmation"


@pytest.mark.parametrize(
    "phrase",
    [
        f"applying to the {SENIOR}",
        f"your interest in the {SENIOR}",
        "applying to the " + SENIOR.replace(", ", ",\n"),
    ],
)
def test_prior_sentence_conflicts_with_footer(store, phrase):
    configured(store)
    job = applied(store, TITLE)
    applied(store, SENIOR, 348)
    body = f"Thank you for {phrase} position. {DECISION} {footer(TITLE)}"
    item = receive(store, body, "Application update")
    assert item["review"] and item["job_id"] is None
    assert applications.inspect_application(store, job)["stage"] == "applied"


def test_footer_cannot_choose_between_confirmed_and_uncertain_attempts(store):
    configured(store)
    job = applied(store, posting()["title"])
    uncertain(store, 348)
    item = receive(store, DECISION + "\n" + footer(posting()["title"]))
    assert item["review"] and item["job_id"] is None
    assert item["review_reason"] == "A matching application has no confirmed submission."
    assert applications.inspect_application(store, job)["stage"] == "applied"


@pytest.mark.parametrize("disproved", [True, False])
def test_footer_cannot_reject_an_unconfirmed_attempt(store, disproved):
    configured(store)
    job = uncertain(store)
    if disproved:
        applications.resolve_submission(
            store, job, "not_submitted", "Portal verified no submission", True
        )
    prior = applications.inspect_application(store, job)["stage"]
    item = receive(store, DECISION + "\n" + footer(posting()["title"]))
    assert item["job_id"] is None and item["review"]
    assert applications.inspect_application(store, job)["stage"] == prior


def test_ambiguous_level_never_guesses_which_saved_application(store):
    configured(store)
    applied(store, TITLE)
    applied(store, TITLE.replace(" II,", " III,"), 348)
    item = receive(store, DECISION + "\n" + footer(SENIOR))
    assert item["job_id"] is None and item["review"]
    assert (
        item["review_reason"]
        == "The job title doesn’t match a submitted application from this employer."
    )


def test_stale_rejection_has_a_reason_and_no_effect(store):
    configured(store)
    job = applied(store, TITLE)
    item = receive(store, DECISION + "\n" + footer(TITLE), received_at=100)
    assert item["job_id"] == job and item["review"]
    assert item["review_reason"] == "This email predates the latest application attempt."
    assert applications.inspect_application(store, job)["stage"] == "applied"


@pytest.mark.parametrize("prefix", [DECISION + "\n> ", DECISION + "\nOn Tuesday wrote:\n", ""])
def test_quoted_or_non_decision_footer_cannot_link_or_prove_a_receipt(store, prefix):
    configured(store)
    job = applied(store, TITLE)
    item = receive(store, prefix + footer(TITLE), SUBJECT if prefix else "Application received")
    assert item["job_id"] is None and item["review"] and not item["receipt_proven"]
    assert applications.inspect_application(store, job)["stage"] == "applied"


@pytest.mark.parametrize(
    "closing",
    [
        "",
        "Thanks for your interest in Example Works and we hope to share "
        "future opportunities that align with your skills and experience.",
    ],
)
def test_missing_role_counts_only_applications_at_this_employer_and_clears_after_review(store, closing):
    configured(store)
    applied(store, TITLE)
    applied(store, "Systems Engineer", 348)
    queued(store, 349)
    item = receive(store, DECISION + " " + closing)
    assert item["review_reason"] == "Two applications here. The email doesn’t specify which."
    outcomes.link_message(store, item["id"], None, "other")
    assert inbox.list_mail(store)[0]["review_reason"] is None


@pytest.mark.parametrize(
    ("subject", "body", "verified", "reason"),
    [
        (SUBJECT, DECISION, True, "No job title or posting ID in this email."),
        (SUBJECT, DECISION, False, "The sender couldn’t be verified."),
        ("Re: Interview", "Can you meet on Friday?", True, "This follow-up may need a reply."),
        (SUBJECT, DECISION + " Requisition 347.", True, "No application attempt recorded for this job."),
    ],
)
def test_specific_review_reasons(store, subject, body, verified, reason):
    configured(store)
    queued(store)
    item = receive(store, body, subject, sender_verified=verified)
    assert item["review"] and item["review_reason"] == reason
