import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser
from threading import Barrier
from types import SimpleNamespace

import pytest
from factory import configured, enable, posting
from test_inbox import ACCOUNT, Mailbox, letter
from test_network import candidate

from jobbot import db, delivery, discovery, gmail, inbox, scheduler
from jobbot.commands import dispatch
from jobbot.db import Problem, Store, save_setting

QUESTION = {"prompt": "Describe your experience maintaining simulations", "field": "experience"}
ANSWER = "I maintained a synthetic forecasting simulator."


def run_local_search(store, feeds):
    fetched = []

    def fetch(source):
        fetched.append(source["name"])
        return feeds[source["name"]]

    for expected_step in ("fetch_source", "fetch_source", "rank_search"):
        lease = discovery.claim_search(store, "local")
        assert lease["step"] == expected_step
        discovery.process(store, lease, fetch=fetch)
    assert sorted(fetched) == sorted(feeds)
    assert discovery.claim_search(store, "local") is None


def research(call, search_id, people):
    search = call("get_networking_targets", search_id=search_id)
    task = call("claim_task", node_id=search["node_id"], owner="researcher")
    return call(
        "save_contact_research",
        search_id=search_id,
        query_id=search["next_queries"][0]["id"],
        candidates=people,
        token=task["token"],
    )


def test_synthetic_day_from_shared_trigger_to_reconciled_recap(store, monkeypatch):
    start = int(datetime(2026, 7, 3, 14, tzinfo=UTC).timestamp())
    elapsed = 0
    monkeypatch.setattr(db, "time", SimpleNamespace(time=lambda: start + elapsed))

    class DayClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(start + elapsed, tz)

    monkeypatch.setattr(scheduler, "datetime", DayClock)

    def call(name, *, as_owner=False, **payload):
        return dispatch(store, name, payload, owner=as_owner)

    def inspect(job_id):
        return call("inspect_application", job_id=job_id)

    def claim(job_id, owner="applicant"):
        return call("claim_application", job_id=job_id, owner=owner)["token"]

    status = call("system_status")
    assert not any(status["permissions"].values())
    assert not any(status["connections"].values())
    configured(store, active=False, daily_target=5, referral_companies=["Referral Works"])
    with store.tx() as connection:
        save_setting(connection, "catalog_loaded", True)
    call("save_networking", as_owner=True, networking={"job_target": 1, "search_limit": 1})
    call(
        "save_schedules",
        as_owner=True,
        schedules={
            "timezone": "UTC",
            "daily": True,
            "networking": True,
            "inbox": True,
            "inbox_minutes": 2,
            "platforms": ["linkedin"],
        },
    )
    for name in ("Science", "Systems"):
        call(
            "save_source",
            as_owner=True,
            source={
                "name": name,
                "locator": name.lower(),
                "kind": "greenhouse",
                "enabled": True,
                "trusted": True,
            },
        )

    start_gate = Barrier(2, timeout=5)

    def windows_start():
        start_gate.wait()
        return scheduler.due(store)

    with ThreadPoolExecutor(2) as workers:
        windows = workers.submit(windows_start)
        start_gate.wait()
        daily = call("start_daily_search")
        proactive = call("start_daily_networking")
        started = [daily, proactive, *windows.result()]
    assert len({run["id"] for run in started}) == sum(run["created"] for run in started) == 2
    assert scheduler.due(store) == []

    first_posting = posting(employer_domain="example.test", required_skills=["Python"])
    second_posting = posting(348, employer_domain="example.test", preferred_skills=["Fortran"])
    held_posting = posting(349, company="Referral Works")
    run_local_search(
        store,
        {
            "Science": [first_posting, second_posting, held_posting],
            "Systems": [
                first_posting | {"url": first_posting["url"] + "?utm_source=fixture"},
                posting(350, required_skills=["COBOL"]),
            ],
        },
    )
    run_id = daily["id"]
    results = call("get_search_results", run_id=run_id)
    assert results["status"] == "complete" and results["duplicates"] == 1
    assert results["counts"] == {"ready": 2, "held": 1, "clarify": 1}
    ranked = results["jobs"]
    assert [job["score"] for job in ranked] == sorted((job["score"] for job in ranked), reverse=True)
    jobs_by_url = {job["url"]: job["job_id"] for job in ranked}
    first, second, held = [
        jobs_by_url[job["url"]] for job in (first_posting, second_posting, held_posting)
    ]
    (supplement,) = [work for work in call("get_work") if work["step"] == "supplement"]
    lease = call("claim_task", node_id=supplement["id"], owner="supplementer")
    work = {"node_id": lease["id"], "token": lease["token"]}
    untrusted = call("add_supplement", **work, postings=[second_posting, posting(351)])
    assert untrusted["added"] == 1 and inspect(untrusted["jobs"][0])["stage"] == "review"
    call("report_task", **work, outcome="complete", note="Checked two fixture postings.")

    # Turn on policy only in this temporary store, with all provider I/O injected.
    enable(store, outreach=True, channels=["email"])
    initial_mail = Mailbox([([], "40")])
    assert inbox.due(store)
    assert inbox.sync_once(store, client=initial_mail, scheduled=True)["state"] == "ok"
    with pytest.raises(Problem):
        claim(held)
    for job_id in (first, second):
        token = claim(job_id)
        with pytest.raises(Problem, match="not available"):
            claim(job_id, owner="other applicant")
        (answer,) = call("get_candidate_context", job_id=job_id, token=token, fields=[QUESTION])
        assert answer["needs_answer"]
        assert (
            call("record_application_progress", job_id=job_id, token=token, outcome="questions")["stage"]
            == "needs_answer"
        )
    assert call("get_daily_summary")["waiting"]["questions"] == 1
    (group,) = call("needs_answer", as_owner=True)
    assert group["scope"] == "global" and {job["job_id"] for job in group["jobs"]} == {first, second}
    call(
        "answer_question",
        as_owner=True,
        question_id=group["id"],
        answer=ANSWER,
        reuse=True,
        question_ids=[job["id"] for job in group["jobs"]],
    )
    assert call("needs_answer", as_owner=True) == []
    assert (
        call(
            "record_application_progress",
            job_id=first,
            token=claim(first),
            outcome="technical",
            blocker="The application moved to a second panel.",
        )["stage"]
        == "recovery"
    )

    def reserve(job_id, url):
        token = claim(job_id)
        (answer,) = call("get_candidate_context", job_id=job_id, token=token, fields=[QUESTION])
        assert answer["answer"] == ANSWER and answer["evidence"].startswith("answer:")
        attempt = call(
            "reserve_submission",
            job_id=job_id,
            token=token,
            url=url,
            fields=[QUESTION["field"]],
            identity_verified=True,
        )
        return {"job_id": job_id, "token": token, "attempt_id": attempt["attempt_id"]}

    elapsed = 5
    interrupted = reserve(first, first_posting["url"])
    assert call("begin_dispatch", **interrupted)["may_submit"]
    assert call(
        "record_submission_evidence", attempt_id=interrupted["attempt_id"], outcome="interrupted"
    ) == {"stage": "awaiting_confirmation", "may_submit": False}
    assert call("begin_dispatch", **reserve(second, second_posting["url"]))["may_submit"]

    assert research(call, proactive["id"], [])["status"] == "exhausted"
    (referral,) = [search for search in call("get_networking_targets") if search["job_id"] == held]
    manager = candidate(1, company=held_posting["company"]) | {
        "relationship": "hiring_manager",
        "evidence": [
            {
                "kind": "opening",
                "scope": held,
                "topic": held_posting["title"],
                "excerpt": "I'm hiring a Systems Engineer for my team at Referral Works.",
                "url": held_posting["url"],
            }
        ],
    }
    contacts = research(call, referral["id"], [manager, candidate(2, routes=[])])
    assert (contacts["found"], contacts["ready"], contacts["status"]) == (2, 1, "target_reached")
    (draft,) = call("get_outreach_review", as_owner=True)
    approval = {"as_owner": True, "draft_id": draft["id"], "allow_delivery": True}
    assert call("approve_outreach", **approval, expected_digest=draft["digest"])["approval_valid"]
    subject, body = "Question about the simulator opening", "Could we discuss the team's work?"
    edited = call(
        "edit_outreach",
        as_owner=True,
        draft_id=draft["id"],
        expected_digest=draft["digest"],
        subject=subject,
        body=body,
    )
    assert not edited["approval_valid"] and delivery.pending_email(store) is None
    with pytest.raises(Problem, match="draft changed"):
        call("approve_outreach", **approval, expected_digest=draft["digest"])
    assert call("approve_outreach", **approval, expected_digest=edited["digest"])["approval_valid"]

    sent = []

    def send(method, path, *, json):
        assert method == "POST" and path.endswith("/messages/send")
        sent.append(BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(json["raw"])))
        return {"id": "fixture-ack", "threadId": "network-thread"}

    sender = gmail.GmailClient(send, mailbox=ACCOUNT, scope=gmail.SEND_SCOPE)
    assert delivery.deliver_email(store, draft["id"], client=sender)["state"] == "sent"
    (mime,) = sent
    assert (str(mime["To"]), str(mime["Subject"]), mime.get_body().get_content().splitlines()) == (
        "contact1@example.com",
        subject,
        [body],
    )

    # The owner verifies independently that this receipt carries the wrong requisition.
    elapsed = 120
    false_receipt = letter(
        1,
        body="Thank you for applying. Requisition: 348",
        thread_id="wrong-receipt",
        received_at=db.now(),
    )
    outage = Mailbox([([false_receipt], "41"), gmail.GmailError("Fixture outage", status=401)])
    assert inbox.due(store)
    assert inbox.sync_once(store, client=outage, scheduled=True)["state"] == "auth_required"
    assert outage.starts[0]["history_id"] == "40"
    assert inspect(second)["stage"] == "applied"
    assert inspect(first)["stage"] == "awaiting_confirmation"
    call("set_pause", as_owner=True, paused=True)

    store = Store(store.root)
    assert call("system_status")["paused"] and call("get_work") == []
    call("set_pause", as_owner=True, paused=False)
    assert not inbox.due(store)
    with pytest.raises(Problem):
        call("begin_dispatch", **interrupted)
    with pytest.raises(Problem):
        delivery.deliver_email(store, draft["id"], client=sender)
    assert len(sent) == 1
    call("link_message", as_owner=True, message_id=false_receipt["id"], job_id=None, category="other")
    corrected = inspect(second)
    assert corrected["stage"] == "awaiting_confirmation" and not corrected["applied_at"]
    assert [proof["kind"] for proof in corrected["proofs"]] == ["retracted"]

    elapsed = 1930
    receipt = letter(2, received_at=db.now() - 2)
    other_role = letter(
        3,
        "Recruiter invitation",
        "Interview for Product Manager at Example Works. Requisition: 999",
        received_at=db.now() - 1,
    )
    reply = letter(
        4,
        "Re: A question",
        "Friday works.",
        sender="contact1@example.com",
        thread_id="network-thread",
        in_reply_to=str(mime["Message-ID"]),
        received_at=db.now(),
    )
    restored = Mailbox([([false_receipt, receipt, other_role, reply], "42")])
    assert inbox.due(store)
    polled = inbox.sync_once(store, client=restored, scheduled=True)
    assert (polled["state"], polled["received"], restored.starts[0]["history_id"]) == ("ok", 3, "41")
    assert inspect(first)["stage"] == "applied" and inspect(first)["proofs"] == [
        {"kind": "gmail", "at": receipt["received_at"]}
    ]
    (unmatched,) = call("list_mail", as_owner=True, review=True)
    assert unmatched["id"] == other_role["id"] and unmatched["job_id"] is None
    (conversation,) = call(
        "get_networking_conversations", as_owner=True, conversation_id=draft["conversation_id"]
    )
    assert [item["id"] for item in conversation["replies"]] == [reply["id"]]
    assert inspect(held)["stage"] == "held"

    recap = call("get_daily_summary")
    assert recap["today"] == {
        "date": "2026-07-03",
        "evaluated": 5,
        "confirmed": 1,
        "attempted": 2,
        "drafts": 1,
        "sent": 1,
        "replies": 1,
        "interviews": 0,
    }
    assert recap["waiting"] == {
        "questions": 0,
        "drafts": 0,
        "deliveries": 0,
        "holds": 1,
        "uncertain": 1,
        "recovery": 0,
        "mail": 1,
        "clarify": 1,
    }
    assert recap["search"]["id"] == run_id and recap["search"]["qualified"] == 4
    assert recap["networking"]["status"] == "exhausted"
    assert recap["networking"]["shortfall"] == 50
    assert recap["networking"]["ready"] == 0
    assert recap["outcomes"] == {"offers": 0, "rejections": 0, "assessments": 0}
    assert recap["mail"]["state"] == "ok"

    report = call("operational_metrics", as_owner=True, days=1)["metrics"]
    expected = {
        "confirmed_applications_per_eligible_attempt": (0.5, 1, 2),
        "completed_applications": (1, 1, None),
        "completed_without_recorded_owner_action": (0, 0, None),
        "recorded_owner_actions_per_completed_application": (1, 1, 1),
        "technical_recovery_success": (1, 1, 1),
        "repeated_question_frequency": (0.5, 1, 2),
        "unconfirmed_submissions": (1, 1, None),
        "repeat_dispatch_attempts": (0, 0, None),
        "duplicate_submissions": (None, None, None),
        "time_per_application": (1930, 1930, 1),
        "applications_completed_without_human_intervention": (None, None, None),
        "networking_candidates_discovered": (2, 2, None),
        "reachable_candidates": (1, 1, None),
        "prepared_drafts": (1, 1, None),
        "confirmed_outreach_sends": (1, 1, None),
        "automatic_email_link_correction_rate": (0.5, 1, 2),
        "email_matching_accuracy": (None, None, None),
        "estimated_cost_per_qualification_model_batch": (None, None, 0),
    }
    assert {
        key: tuple(report[key][part] for part in ("value", "numerator", "denominator"))
        for key in expected
    } == expected
