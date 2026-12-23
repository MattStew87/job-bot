"""Fictional state for the local dashboard browser tests."""

from factory import configured, enable, queued
from test_inbox import Mailbox, letter, uncertain
from test_outreach import drafts

from jobbot import activation, applications, graph, inbox, jobs, knowledge, network, outcomes
from jobbot.config import Profile, save_profile


def populate(store):
    configured(store, referral_companies=["North Loop Studio"])
    save_profile(
        store,
        Profile(
            name="Test Candidate",
            email="candidate@example.test",
            skills=["Python", "SQL"],
            years_professional=3,
            country="US",
            state="CO",
            location="Denver, CO",
        ),
    )
    enable(store)
    signed = uncertain(store)
    inbox.sync_once(
        store,
        client=Mailbox(
            [([letter(0), letter(1, "Interview invitation", "Please schedule an interview.")], "23")]
        ),
    )
    applications_for_review = []
    for index, company in enumerate(("Wren Systems", "Lakeview Tools"), 348):
        job = queued(
            store,
            index,
            company=company,
            location="Denver, CO",
            arrangement="hybrid",
            salary_min=108000,
            salary_max=135000,
        )
        token = applications.claim_application(store, job, "fixture")["token"]
        applications.get_candidate_context(
            store,
            job,
            token,
            [
                knowledge.Field(prompt="Describe a tool you built with Python", kind="textarea"),
                knowledge.Field(prompt="Full name"),
            ],
        )
        applications.record_application_progress(store, job, token, "questions")
        applications_for_review.append(job)
    for index, company in enumerate(
        (
            "Bright Orchard",
            "Mosaic River",
            "Sandhill Instruments",
            "North Loop Studio",
            "Cloud Cartography",
        ),
        351,
    ):
        job = queued(
            store,
            index,
            company=company,
            location="United States",
            arrangement="remote",
            salary_min=105000,
        )
        if index < 354:
            applications.resolve_submission(
                store, job, "confirmed", f"Employer test receipt number {index}", True
            )
            if index == 352:
                outcomes.set_outcome(store, job, "rejected")
    activation.disable_permission(store, "applications")
    saved = drafts(store)
    search = network.start_networking_search(store, trigger="professional")
    with store.tx(write=False) as db:
        assert not jobs.application(db, signed)["stopped"]
    assert graph.get_work(store)
    return {
        "interview": signed,
        "questions": applications_for_review,
        "drafts": saved,
        "search": search["id"],
    }
