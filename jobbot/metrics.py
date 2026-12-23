"""Aggregate operational evidence without returning private workflow records."""

from .commands import tool
from .db import Store, now, one, require


def count(value, unit):
    return {"value": value, "numerator": value, "denominator": None, "unit": unit}


def ratio(numerator, denominator, unit="fraction"):
    return {
        "value": numerator / denominator if numerator is not None and denominator else None,
        "numerator": numerator,
        "denominator": denominator,
        "unit": unit,
    }


def applications(db, window):
    attempts = one(
        db,
        """
        WITH dispatches AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY job_id ORDER BY dispatched, rowid) AS dispatch_no
            FROM attempts
            WHERE dispatched <= :end AND stamp <> 'retracted'
        ), eligible AS (
            SELECT d.*, e.id AS dispatch_event
            FROM dispatches d
            JOIN events e ON e.subject=d.job_id AND e.kind='submission_unconfirmed'
                AND json_extract(e.details,'$.attempt')=d.id
        ), confirmed AS (
            SELECT e.*, (SELECT MIN(at) FROM events c
                WHERE c.subject=e.job_id AND c.kind='application_claimed' AND c.id<e.dispatch_event
            ) AS first_claim
            FROM eligible e
            WHERE e.state='confirmed' AND e.resolved<=:end
                AND EXISTS (SELECT 1 FROM proofs p WHERE p.attempt_id=e.id AND p.kind<>'retracted')
        ), recovery AS (
            SELECT subject, MAX(id) AS latest_report FROM events
            WHERE kind='application_technical' AND at BETWEEN :start AND :end
            GROUP BY subject
        )
        SELECT
            (SELECT COUNT(*) FROM eligible WHERE dispatched>=:start) AS eligible,
            (SELECT COUNT(*) FROM confirmed WHERE dispatched>=:start) AS confirmed,
            (SELECT COUNT(*) FROM dispatches WHERE dispatched>=:start AND state='uncertain') AS uncertain,
            (SELECT COUNT(*) FROM dispatches WHERE dispatched>=:start AND dispatch_no>1) AS repeats,
            (SELECT COUNT(*) FROM recovery) AS recovery_cases,
            (SELECT COUNT(*) FROM recovery r WHERE EXISTS (
                SELECT 1 FROM confirmed c WHERE c.job_id=r.subject AND c.dispatch_event>r.latest_report
            )) AS recovered,
            (SELECT SUM(resolved-first_claim) FROM confirmed
             WHERE dispatched>=:start AND first_claim<=resolved) AS elapsed,
            (SELECT COUNT(*) FROM confirmed WHERE dispatched>=:start AND first_claim<=resolved) AS timed
        """,
        window,
    )
    owner = one(
        db,
        """
        WITH completed AS (
            SELECT job_id FROM applications a WHERE applied_at BETWEEN :start AND :end
                AND EXISTS (SELECT 1 FROM proofs p WHERE p.job_id=a.job_id AND p.kind<>'retracted')
        ), owner_actions AS (
            SELECT e.subject, COUNT(*) AS touches
            FROM events e JOIN completed c ON c.job_id=e.subject
            WHERE e.at<=:end AND (
                e.kind IN ('hold_released','question_answered','opening_trusted',
                           'question_supported_by_profile','profile_support_removed',
                           'requirement_confirmed','requirement_withdrawn','posting_corrected',
                           'application_retry_authorized','submission_disproved','manual_attempt',
                           'message_unlinked','outcome_corrected')
                OR (e.kind='receipt_confirmed' AND json_extract(e.details,'$.kind_of_proof')='owner')
                OR (e.kind='message_linked' AND json_extract(e.details,'$.by')='owner')
            )
            GROUP BY e.subject
        )
        SELECT COUNT(*) AS completed, COUNT(*)-COUNT(o.subject) AS without_owner_actions,
            COALESCE(SUM(o.touches),0) AS touches
        FROM completed c LEFT JOIN owner_actions o ON c.job_id=o.subject
        """,
        window,
    )
    questions = one(
        db,
        """
        WITH scoped_questions AS (
            SELECT created, ROW_NUMBER() OVER (PARTITION BY topic, scope ORDER BY created, id) AS occurrence
            FROM questions WHERE created<=:end
        )
        SELECT COUNT(*) AS asked, COUNT(CASE WHEN occurrence>1 THEN 1 END) AS repeated
        FROM scoped_questions WHERE created>=:start
        """,
        window,
    )
    return {
        "confirmed_applications_per_eligible_attempt": ratio(
            attempts["confirmed"], attempts["eligible"]
        ),
        "completed_applications": count(owner["completed"], "applications"),
        "applications_completed_without_human_intervention": count(None, "applications"),
        "completed_without_recorded_owner_action": count(owner["without_owner_actions"], "applications"),
        "technical_recovery_success": ratio(attempts["recovered"], attempts["recovery_cases"]),
        "repeated_question_frequency": ratio(questions["repeated"], questions["asked"]),
        "human_interventions_per_application": ratio(None, None, "interventions/application"),
        "recorded_owner_actions_per_completed_application": ratio(
            owner["touches"], owner["completed"], "actions/application"
        ),
        "unconfirmed_submissions": count(attempts["uncertain"], "dispatch attempts"),
        "duplicate_submissions": count(None, "submissions"),
        "repeat_dispatch_attempts": count(attempts["repeats"], "dispatch attempts"),
        "time_per_application": ratio(attempts["elapsed"], attempts["timed"], "seconds/application"),
    }


def costs(db, window):
    batches = one(
        db,
        """
        WITH qualification_batches AS (
            SELECT
                COUNT(CASE WHEN cost_status<>'estimated' OR ended>:end THEN 1 END) AS unpriced_attempts,
                COUNT(CASE WHEN outcome<>'not_sent' OR ended>:end THEN 1 END) AS dispatched_attempts,
                CASE WHEN COUNT(item_count)=COUNT(*) AND MIN(item_count)=MAX(item_count)
                    THEN MIN(item_count) END AS evaluations,
                SUM(estimated_microusd) AS estimated_cost
            FROM model_attempt_costs
            WHERE provider='openai' AND purpose='qualification' AND started<=:end
            GROUP BY batch_id HAVING MIN(started)>=:start
        )
        SELECT COUNT(*) AS batches, SUM(estimated_cost) AS estimated_cost,
            COUNT(CASE WHEN unpriced_attempts>0 THEN 1 END) AS unpriced_batches,
            COUNT(CASE WHEN dispatched_attempts>0 AND evaluations IS NULL THEN 1 END) AS unsized_batches,
            COALESCE(SUM(CASE WHEN dispatched_attempts>0 THEN evaluations END),0) AS evaluations
        FROM qualification_batches
        """,
        window,
    )
    spend = one(
        db,
        """
        SELECT COALESCE(SUM(estimated_microusd),0) AS estimated_cost,
            COUNT(CASE WHEN cost_status='pending' OR ended>:end THEN 1 END) AS pending,
            COUNT(CASE WHEN ended<=:end AND cost_status='missing_usage' THEN 1 END) AS missing_usage,
            COUNT(CASE WHEN ended<=:end AND cost_status='unknown_price' THEN 1 END) AS unknown_price,
            (SELECT COUNT(*) FROM applications a WHERE applied_at BETWEEN :start AND :end
                AND EXISTS (SELECT 1 FROM proofs p WHERE p.job_id=a.job_id AND p.kind<>'retracted'))
                AS completed
        FROM model_attempt_costs WHERE provider='openai' AND started BETWEEN :start AND :end
        """,
        window,
    )
    qualification_cost = None if batches["unpriced_batches"] else batches["estimated_cost"]
    model_cost = (
        None
        if spend["pending"] or spend["missing_usage"] or spend["unknown_price"]
        else spend["estimated_cost"]
    )
    return {
        "cost_per_evaluation": ratio(
            qualification_cost,
            None if batches["unsized_batches"] else batches["evaluations"],
            "microdollars/evaluation",
        ),
        "cost_per_confirmed_application": ratio(
            model_cost, spend["completed"], "microdollars/application"
        ),
        "estimated_cost_per_qualification_model_batch": ratio(
            qualification_cost, batches["batches"], "microdollars/batch"
        ),
        "qualification_model_batches_with_unknown_cost": count(batches["unpriced_batches"], "batches"),
        "qualification_model_batches_with_unknown_item_count": count(
            batches["unsized_batches"], "batches"
        ),
        "paid_model_attempts_with_missing_usage": count(spend["missing_usage"], "attempts"),
        "paid_model_attempts_with_unknown_price": count(spend["unknown_price"], "attempts"),
        "pending_paid_model_attempts": count(spend["pending"], "attempts"),
    }


def networking(db, window):
    candidates = one(
        db,
        """
        SELECT COUNT(*) AS observations, COUNT(*)-COUNT(c.contact_id) AS unresolved,
            COUNT(DISTINCT c.contact_id) AS identified,
            COUNT(DISTINCT CASE WHEN json_array_length(c.routes)>0 THEN c.contact_id END) AS reachable
        FROM networking_candidates c JOIN networking_queries q ON q.id=c.query_id
        WHERE q.completed BETWEEN :start AND :end
        """,
        window,
    )
    outreach = one(
        db,
        """
        SELECT
            (SELECT COUNT(*) FROM outreach_drafts WHERE created BETWEEN :start AND :end) AS drafts,
            COUNT(CASE WHEN state='sent' AND message_id IS NOT NULL AND
                resolved BETWEEN :start AND :end THEN 1 END) AS acknowledged,
            COUNT(CASE WHEN state='uncertain' AND
                dispatched BETWEEN :start AND :end THEN 1 END) AS unknown
        FROM outreach_attempts
        """,
        window,
    )
    return {
        "networking_candidates_discovered": count(candidates["identified"], "identified contacts"),
        "networking_candidate_observations": count(candidates["observations"], "observations"),
        "networking_unresolved_candidate_observations": count(candidates["unresolved"], "observations"),
        "reachable_candidates": count(candidates["reachable"], "identified contacts"),
        "prepared_drafts": count(outreach["drafts"], "drafts"),
        "confirmed_outreach_sends": count(outreach["acknowledged"], "acknowledged sends"),
        "outreach_dispatches_with_unknown_delivery": count(outreach["unknown"], "dispatch attempts"),
    }


def email(db, window):
    links = one(
        db,
        """
        WITH link_history AS (
            SELECT at, kind, json_extract(details,'$.by') AS linked_by,
                LEAD(kind) OVER (PARTITION BY json_extract(details,'$.message_id') ORDER BY id) AS next_change
            FROM events WHERE kind IN ('message_linked','message_unlinked') AND at<=:end
        )
        SELECT COUNT(*) AS automatic_links, COUNT(CASE WHEN next_change='message_unlinked' THEN 1 END)
            AS corrected_links
        FROM link_history WHERE at>=:start AND kind='message_linked' AND linked_by='rules'
        """,
        window,
    )
    return {
        "email_matching_accuracy": ratio(None, None),
        "automatic_email_link_correction_rate": ratio(
            links["corrected_links"], links["automatic_links"]
        ),
    }


@tool(owner=True)
def operational_metrics(store: Store, days: int = 30) -> dict:
    require(type(days) is int and 1 <= days <= 365, "Use a metrics window of 1 to 365 days.")
    end = now()
    window = {"days": days, "start": end - days * 86400, "end": end}
    with store.tx(write=False) as db:
        return {
            "window": window,
            "metrics": applications(db, window)
            | costs(db, window)
            | networking(db, window)
            | email(db, window),
        }
