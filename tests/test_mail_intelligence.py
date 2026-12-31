import pytest
from factory import configured
from test_inbox import Mailbox, letter, uncertain

from jobbot import applications, inbox, mail_labels, mail_rules, outcomes, signed_codex
from jobbot.db import Problem, one, save_setting, setting


def receive(store, *messages):
    return inbox.sync_once(store, client=Mailbox([(messages, "58")]))


def indirect(number=2, **changes):
    message = letter(
        number,
        "Your candidacy",
        "After reviewing your application for Systems Engineer at Example Works, "
        "our panel has chosen a different finalist.",
        sender="team@hiring.test",
        thread_id="new-thread",
    )
    return {**message, **changes}


@pytest.fixture
def decisions(store, monkeypatch):
    monkeypatch.setattr(mail_rules, "_ATS_DOMAINS", ("hiring.test",))
    configured(store)
    job = uncertain(store)
    with store.tx() as db:
        save_setting(db, "guided", True)
    calls = []
    result = {"category": "rejection", "candidate": 0, "confidence": 0.95}

    def ask(prompt, schema, *, override):
        assert not override
        with store.tx() as db:
            assert one(db, "SELECT 1 FROM nodes WHERE step='sync_inbox' AND state='running'")
        calls.append(prompt)
        return result

    monkeypatch.setattr(signed_codex, "ask", ask)
    return job, calls, result


@pytest.mark.parametrize("action", ["access", "get back to"])
def test_assessment_messages_on_new_threads_are_private_followups(store, decisions, monkeypatch, action):
    job, calls, _ = decisions
    monkeypatch.setattr(mail_labels, "flush", lambda *args: None)
    with store.tx() as db:
        save_setting(db, "permissions", {"labels": True})
    monkeypatch.setattr(mail_rules, "_ASSESSMENT_DOMAIN", "assessment.test")
    sender = "notifications@assessment.test"
    messages = [
        letter(1, "Assessment invitation", "Please take your assessment.", sender=sender),
        letter(
            2,
            "Test Recovery Link" if action == "get back to" else "Test Link",
            f"Please use your link to {action} your test. https://example.test/private-path",
            sender=sender,
            thread_id="test",
        ),
        letter(
            3,
            "Thank you for completing the assessment for Example Works",
            "Our team is reviewing your submission.",
            sender=sender,
            thread_id="completion",
        ),
    ]
    assert receive(store, *messages)["received"] == 3
    assert receive(store, *messages)["received"] == 0
    assert not calls
    assert {m["id"]: m["category"] for m in inbox.list_mail(store, review=True)} == {
        "m1": "assessment",
        "m2": "assessment",
        "m3": "assessment",
    }
    with store.tx(write=False) as db:
        assert "private-path" not in "\n".join(db.iterdump())
        assert {
            mid: mail_labels.NAMES[k]
            for mid, k in db.execute("SELECT message_id,category FROM pending_labels")
        } == dict.fromkeys(("m1", "m2", "m3"), "Follow-ups")
    assert not applications.inspect_application(store, job)["proofs"]


def test_ambiguous_assessment_needs_verified_hiring_context(store, decisions, monkeypatch):
    _, calls, result = decisions
    result.update(category="assessment", candidate=None)
    monkeypatch.setattr(mail_rules, "_ASSESSMENT_DOMAIN", "assessment.test")
    sender = "notifications@assessment.test"
    link = letter(1, "Test Link", "Use your link to access your test.", sender=sender)
    receive(
        store,
        {**link, "sender": "notify@assessment.test.invalid"},
        {**link, "id": "m2", "sender_verified": False},
        {**link, "id": "m3", "recipient": "other@example.test"},
        letter(4, "Thank you for completing the assessment", "Your health results are ready."),
        letter(5, "Assessment newsletter", "Your assessment tips.", sender=sender),
        letter(6, "Your assessment window changed", "See assessment.test/private-path", sender=sender),
        letter(7, "Next steps", "Your technical assessment window has changed."),
        letter(8, "Thanks for completing the coding challenge", "We are reviewing it."),
    )
    assert len(calls) == 2
    assert {m["id"]: m["category"] for m in inbox.list_mail(store)} == {
        "m6": "assessment",
        "m7": "assessment",
        "m8": "assessment",
    }
    with store.tx(write=False) as db:
        assert "private-path" not in "\n".join(db.iterdump()) + "".join(calls)


@pytest.mark.parametrize("guided", [True, False])
def test_assessment_secrets_and_application_proof_stay_separate(store, decisions, guided):
    job, calls, _ = decisions
    with store.tx() as db:
        save_setting(db, "guided", guided)
    before = applications.inspect_application(store, job)["stage"]
    receive(
        store,
        letter(
            1,
            "Thanks for completing the technical assessment",
            "Thank you for applying. Requisition 347. Your passphrase is hidden-phrase.",
        ),
        letter(
            2, "Assessment invitation", "Please take your assessment. Use https://example.test/start"
        ),
        letter(3, "Your technical assessment", "Test code: blue-word"),
        letter(4, "Your technical assessment", "Your verification code is 548729."),
    )
    assert not calls
    assert {m["id"]: m["category"] for m in inbox.list_mail(store)} == {
        "m1": "assessment",
        "m2": "assessment",
        "m3": "other",
    }
    with store.tx(write=False) as db:
        dump = "\n".join(db.iterdump())
        assert not any(s in dump for s in ("hidden-phrase", "example.test/start", "blue-word", "548729"))
    app = applications.inspect_application(store, job)
    assert not app["proofs"] and app["stage"] == before


def test_guided_sync_catches_indirect_rejection_once_and_respects_owner(store, decisions):
    job, calls, _ = decisions
    msg = indirect()
    phone = "0" * 10
    msg["body"] += f"\nCall {phone} or hr@example.test or https://example.test/sensitive"
    assert mail_rules.classify(msg) == "other"
    assert receive(store, letter(1), msg, msg)["received"] == 2
    assert len(calls) == 1
    assert "Systems Engineer" in calls[0] and "347" in calls[0] and "different finalist" in calls[0]
    assert not any(value in calls[0] for value in ("@", phone, "sensitive", "new-thread"))
    assert applications.inspect_application(store, job)["stage"] == "rejected"
    assert inbox.list_mail(store)[0]["linked_by"] == "codex"
    outcomes.link_message(store, "m2", None, "other")
    assert receive(store, msg)["received"] == 0
    assert len(calls) == 1 and applications.inspect_application(store, job)["stage"] == "applied"


@pytest.mark.parametrize("issue", ["pause", "failure"])
def test_provider_failure_preserves_page_and_local_results(store, decisions, monkeypatch, issue):
    job, calls, _ = decisions

    def fail(*args, **kwargs):
        calls.append(1)
        if issue == "pause":
            raise signed_codex.UsagePause("Buffer reached")
        raise Problem("Provider unavailable.")

    monkeypatch.setattr(signed_codex, "ask", fail)
    result = receive(store, letter(1), indirect(), indirect(3))
    assert len(calls) == 1 and result["state"] == "ok"
    assert applications.inspect_application(store, job)["stage"] == "applied"
    assert {m["id"] for m in inbox.list_mail(store, review=True)} == {"m2", "m3"}
    with store.tx(write=False) as db:
        assert setting(db, "mail_cursor")["history_id"] == "58"


@pytest.mark.parametrize(
    "change",
    [
        {"confidence": 0.89},
        {"candidate": 1},
        {"category": "receipt"},
        {"category": "offer", "confidence": float("nan")},
    ],
)
def test_model_cannot_prove_submission_or_mutate_unconfirmed_attempt(store, decisions, change):
    job, calls, result = decisions
    result.update(change)
    receive(store, indirect())
    [item] = inbox.list_mail(store, review=True)
    assert calls and not item["job_id"] and not item["receipt_job_id"]
    assert not applications.inspect_application(store, job)["proofs"]


@pytest.mark.parametrize(
    "conflict",
    [
        " Requisition 888.",
        " Requisition 347 and Requisition 348.",
        " This update applies only to the Senior Systems Engineer role.",
    ],
)
def test_model_cannot_overrule_title_or_requisition_conflicts(store, decisions, conflict):
    job, calls, _ = decisions
    receive(store, letter(1))
    msg = indirect()
    msg["body"] += conflict
    receive(store, msg)
    [item] = inbox.list_mail(store, review=True)
    assert calls and not item["job_id"]
    assert applications.inspect_application(store, job)["stage"] == "applied"


def test_excludes_unrelated_mail_alerts_credentials_and_wrong_mailbox(store, decisions):
    _, calls, _ = decisions
    receive(
        store,
        letter(1),
        letter(2, "Job alert", "New jobs"),
        letter(3, "Weekend trip", "Dinner on Saturday?"),
        letter(
            9, "Your application for a credit card", "Check your balance.", sender="bank@finance.test"
        ),
        indirect(4, recipient="another@example.test"),
        indirect(5, sender_verified=False),
        indirect(6, subject="Verification code 542193"),
        indirect(7, subject="Password for your application"),
        indirect(8, subject="Application status", body="Application update. API key: secret"),
    )
    assert not calls
    with store.tx(write=False) as db:
        assert "API key: secret" not in "\n".join(db.iterdump())


def test_disabled_mode_and_duplicate_history_skip_codex(store, decisions):
    _, calls, _ = decisions
    with store.tx() as db:
        save_setting(db, "guided", False)
    receive(store, indirect())
    assert not calls


def test_kind_override_cannot_create_receipt_evidence(store, decisions):
    msg = indirect()
    with store.tx(write=False) as db:
        assert not mail_rules.correlate(msg, inbox.history(db, "t1"), kind="receipt").receipt_for


@pytest.mark.parametrize("title", ["Systems Engineer", "Senior Systems Engineer"])
def test_explicit_subject_role_must_match_even_in_existing_thread(store, decisions, title):
    job, calls, _ = decisions
    receive(store, letter(1))
    message = indirect(
        subject=title, thread_id="t1", body="Example Works has chosen a different finalist."
    )
    receive(store, message)
    assert calls and '"same_thread":true' in calls[0]
    if title.startswith("Senior"):
        assert inbox.list_mail(store, review=True)[0]["job_id"] is None
    else:
        assert applications.inspect_application(store, job)["stage"] == "rejected"


def test_subject_role_with_verified_employer_can_identify_unique_application(store, decisions):
    job, calls, _ = decisions
    receive(store, letter(1))
    message = indirect(subject="Systems Engineer", body="Example Works has chosen a different finalist.")
    receive(store, message)
    assert calls and applications.inspect_application(store, job)["stage"] == "rejected"


def test_mixed_thank_you_cannot_create_proof(store, decisions):
    job, calls, _ = decisions
    message = indirect()
    message["body"] = "Thank you for applying. " + message["body"]
    receive(store, message)
    assert calls and not applications.inspect_application(store, job)["proofs"]
    assert inbox.list_mail(store, review=True)[0]["category"] == "rejection"


def test_model_cannot_select_different_role_from_thread(store, decisions):
    job, calls, result = decisions
    with store.tx() as db:
        save_setting(db, "guided", False)
    other = uncertain(store, 348)
    receive(store, letter(1), letter(2, body="Requisition 348.", thread_id="t2"))
    with store.tx() as db:
        save_setting(db, "guided", True)
    calls.clear()
    result["candidate"] = 1
    msg = indirect(3, thread_id="t1")
    msg["body"] += " Requisition 348."
    receive(store, msg)
    assert calls and inbox.list_mail(store, review=True)[0]["job_id"] is None
    for jid in (job, other):
        assert applications.inspect_application(store, jid)["stage"] == "applied"


def test_unconfirmed_employer_domain_is_a_suggestion_only(store, decisions):
    job, calls, _ = decisions
    receive(store, letter(1))
    receive(store, indirect(sender="hiring@exampleworks.test"))
    assert len(calls) == 1 and '"applied":"' in calls[0] and '"received":"' in calls[0]
    [item] = inbox.list_mail(store, review=True)
    assert (
        item["job_id"] is None
        and "Codex suggested Systems Engineer at Example Works" in item["review_reason"]
    )
    assert applications.inspect_application(store, job)["stage"] == "applied"


def test_non_job_outcome_keywords_stay_out_of_prompt(store, decisions):
    _, calls, _ = decisions
    receive(
        store,
        letter(
            2,
            "Mortgage decision",
            "We cannot proceed with your mortgage request. Property: 122 Main Street. Balance: $42,000.",
            sender="officer@finance.test",
        ),
    )
    assert not calls and not inbox.list_mail(store)


def test_mortgage_industry_hiring_mail_still_reaches_review(store, decisions):
    _, calls, result = decisions
    result["candidate"] = None
    receive(
        store,
        letter(
            2,
            "Mortgage Loan Officer interview invitation",
            "Please schedule an interview for the Mortgage Loan Officer position.",
            sender="office@finance.test",
        ),
    )
    assert calls and inbox.list_mail(store, review=True)[0]["category"] == "interview"


@pytest.mark.parametrize("candidate", ["interview", "rejection"])
@pytest.mark.parametrize(
    "text",
    [
        "We cannot proceed. Please schedule an interview.",
        "If we cannot proceed, we will let you know.",
        "If we schedule an interview, someone will call you.",
    ],
)
def test_contradiction_or_hypothetical_never_becomes_label_or_outcome(
    store, decisions, monkeypatch, candidate, text
):
    job, _, result = decisions
    receive(store, letter(1))
    labels = []
    monkeypatch.setattr(inbox.mail_labels, "enqueue", lambda db, mid, kind: labels.append(kind))
    result["category"] = candidate
    receive(store, indirect(body="Example Works. Requisition 347. " + text))
    [item] = inbox.list_mail(store, review=True)
    assert item["category"] == "other" and not item["job_id"]
    assert not set(labels).intersection({"interview", "rejection"})
    assert applications.inspect_application(store, job)["stage"] == "applied"


def test_short_thank_you_with_only_requisition_stays_local(store, decisions):
    job, calls, _ = decisions
    receive(store, letter(1, "Thank you for applying", "Requisition 347."))
    assert not calls and applications.inspect_application(store, job)["proofs"]


def defer(store, monkeypatch, *messages):
    reset = inbox.now() + 3600

    def pause(*args, **kwargs):
        raise signed_codex.UsagePause("Exhausted", resets_at=reset)

    with monkeypatch.context() as patch:
        patch.setattr(signed_codex, "ask", pause)
        assert receive(store, *messages)["state"] == "ok"
    return reset


def test_only_deferred_messages_retry_after_reset_without_new_mail(store, decisions, monkeypatch):
    job, calls, result = decisions
    receive(store, letter(1))
    result["confidence"] = 0.4
    receive(store, indirect(4))
    calls.clear()
    result["confidence"] = 0.95
    reset = defer(store, monkeypatch, indirect())
    assert len(inbox.list_mail(store, review=True)) == 2
    receive(store, indirect(3))
    assert not calls
    monkeypatch.setattr(inbox, "now", lambda: reset + 60)
    assert receive(store)["received"] == 0
    assert len(calls) == 2 and applications.inspect_application(store, job)["stage"] == "rejected"
    assert inbox.list_mail(store)[0]["review"]
    receive(store)
    assert len(calls) == 2


@pytest.mark.parametrize("intervention", ["owner", "claim", "changed", "disabled", "concurrent"])
def test_retry_never_overrides_operator_or_changed_context(store, decisions, monkeypatch, intervention):
    job, calls, _ = decisions
    receive(store, letter(1))
    reset = defer(store, monkeypatch, indirect())
    [item] = inbox.list_mail(store, review=True)
    if intervention == "owner":
        outcomes.link_message(store, item["id"], None, "other")
    elif intervention == "claim":
        inbox.graph.claim_task(store, item["node_id"], "analyst")
    elif intervention == "concurrent":

        def override(*args, **kwargs):
            outcomes.link_message(store, item["id"], None, "other")
            return {"category": "rejection", "confidence": 1, "candidate": 0}

        monkeypatch.setattr(signed_codex, "ask", override)
    else:
        with store.tx() as db:
            if intervention == "disabled":
                save_setting(db, "guided", False)
            else:
                db.execute("UPDATE mail_messages SET body='new material' WHERE id='m2'")
    monkeypatch.setattr(inbox, "now", lambda: reset + 60)
    receive(store)
    assert not calls and applications.inspect_application(store, job)["stage"] == "applied"
    if intervention == "concurrent":
        assert inbox.list_mail(store)[0]["linked_by"] == "owner"


def test_deferred_receipt_advice_cannot_supply_proof(store, decisions, monkeypatch):
    job, calls, result = decisions
    reset = defer(store, monkeypatch, indirect())
    monkeypatch.setattr(inbox, "now", lambda: reset + 60)
    result["category"] = "receipt"
    receive(store)
    assert calls and not applications.inspect_application(store, job)["proofs"]
    assert inbox.list_mail(store, review=True)[0]["category"] == "receipt"


@pytest.mark.parametrize(
    "heading",
    ["Application update: Marketing Director", "Re: Application update: Senior Systems Engineer"],
)
@pytest.mark.parametrize(
    "body",
    [
        "Example Works has chosen another finalist.",
        "Example Works cannot proceed. We will not move forward.",
    ],
)
def test_new_title_in_subject_overrides_thread_history(store, decisions, heading, body):
    job, calls, _ = decisions
    receive(store, letter(1))
    receive(
        store,
        indirect(thread_id="t1", subject=heading, body=body),
    )
    assert calls and inbox.list_mail(store, review=True)[0]["job_id"] is None
    assert applications.inspect_application(store, job)["stage"] == "applied"


def test_retry_is_bounded_and_bound_to_original_mailbox(store, decisions, monkeypatch):
    _, calls, result = decisions
    result["category"] = "uncertain"
    reset = defer(store, monkeypatch, *(indirect(i) for i in range(2, 7)))
    monkeypatch.setattr(inbox, "now", lambda: reset + 60)
    wrong = Mailbox([])
    wrong.mailbox = "other@example.test"
    inbox.sync_once(store, client=wrong)
    assert not calls
    receive(store)
    assert len(calls) == 3
    receive(store)
    assert len(calls) == 5 and len(inbox.list_mail(store, review=True)) == 5
