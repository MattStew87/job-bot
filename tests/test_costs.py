import json
from shutil import copyfile

from factory import configured, queued
from test_models import EVIDENCE, SUGGESTION, allow, configure, mock_transport, response

from jobbot import applications, db, metrics, models


def test_cost_metrics_separate_retries_cache_and_proof_backed_completions(store, monkeypatch):
    configured(store)
    for number in (347, 348, 349):
        job = queued(store, number)
        if number != 349:
            applications.resolve_submission(
                store, job, "confirmed", f"Checked employer receipt for fixture {number}", True
            )

    hits = []
    items = [{"question": f"Evaluate role {index}?", "evidence": EVIDENCE} for index in range(2)]

    def handle(request):
        encoded_items = json.loads(json.loads(request.content)["input"])["items"]
        hits.append(len(encoded_items))
        result = {"decisions": [{"item": item["item"], **SUGGESTION} for item in encoded_items]}
        return response(result, status=503 if len(hits) == 1 else 200)

    configure(store, purpose="qualification")
    configure(store, purpose="answer_draft")
    allow(store)
    mock_transport(monkeypatch, handle)
    assert models.decide_batch(store, "qualification", items) == [SUGGESTION] * 2
    assert models.decide_batch(store, "qualification", items) == [SUGGESTION] * 2
    assert models.decide(store, "answer_draft", EVIDENCE, question="Draft an answer?") == SUGGESTION
    assert hits == [2, 2, 1]

    actual = metrics.operational_metrics(store)["metrics"]
    assert actual["cost_per_evaluation"] == {
        "value": 30,
        "numerator": 60,
        "denominator": 2,
        "unit": "microdollars/evaluation",
    }
    assert actual["cost_per_confirmed_application"] == {
        "value": 45,
        "numerator": 90,
        "denominator": 2,
        "unit": "microdollars/application",
    }

    usage = models.model_usage(store)
    assert [attempt["item_count"] for attempt in usage["attempts"]] == [1, 2, 2]


def test_missing_usage_unknown_price_and_pending_attempts_are_distinct(store, monkeypatch):
    configured(store)
    job = queued(store, 347)
    applications.resolve_submission(store, job, "confirmed", "Checked employer receipt", True)
    configure(store, purpose="qualification")
    configure(store, purpose="answer_draft")
    allow(store)
    mock_transport(monkeypatch, lambda _: response(usage=False))
    assert models.decide(store, "qualification", EVIDENCE, question="Evaluate the match?") is None
    mock_transport(monkeypatch, lambda _: response(tier="priority"))
    assert models.decide(store, "answer_draft", EVIDENCE, question="Draft an answer?") is None

    with store.tx() as db:
        db.execute(
            """INSERT INTO model_attempts(batch_id,request_key,attempt,started,provider,purpose,model,
                                          outcome,reserved_microusd)
               VALUES('pending','pending',1,?,'openai','inbox','fixture','pending',350)""",
            (metrics.now(),),
        )

    actual = metrics.operational_metrics(store)["metrics"]
    assert actual["cost_per_evaluation"]["value"] is None
    assert actual["cost_per_evaluation"]["denominator"] == 1
    assert actual["cost_per_confirmed_application"]["value"] is None
    assert actual["cost_per_confirmed_application"]["denominator"] == 1
    assert actual["paid_model_attempts_with_missing_usage"]["value"] == 1
    assert actual["paid_model_attempts_with_unknown_price"]["value"] == 1
    assert actual["pending_paid_model_attempts"]["value"] == 1
    assert [row["cost_status"] for row in models.model_usage(store)["attempts"]] == [
        "pending",
        "unknown_price",
        "missing_usage",
    ]


def test_retry_of_earlier_batch_counts_only_toward_period_spend(store, monkeypatch):
    end = metrics.now()
    start = end - models.DAY
    clock = start - 1
    monkeypatch.setattr(metrics, "now", lambda: end)
    monkeypatch.setattr(models, "now", lambda: clock)
    monkeypatch.setattr(applications, "now", lambda: end)
    configured(store)
    job = queued(store, 347)
    applications.resolve_submission(store, job, "confirmed", "Checked employer receipt", True)
    configure(store, purpose="qualification")
    allow(store)

    def handle(_):
        nonlocal clock
        if clock < start:
            clock = start + 1
            return response(status=503)
        return response()

    mock_transport(monkeypatch, handle)
    assert models.decide(store, "qualification", EVIDENCE, question="Earlier evaluation?") == SUGGESTION
    assert models.decide(store, "qualification", EVIDENCE, question="Current evaluation?") == SUGGESTION

    actual = metrics.operational_metrics(store, days=1)["metrics"]
    assert actual["cost_per_evaluation"]["value"] == 30
    assert actual["cost_per_evaluation"]["denominator"] == 1
    assert actual["cost_per_confirmed_application"]["value"] == 60


def test_upgrade_preserves_priced_batches_without_inventing_item_counts(tmp_path, monkeypatch):
    old_schema = tmp_path / "previous-schema"
    old_schema.mkdir()
    for migration in db.MIGRATIONS.glob("00[1-7]_*.sql"):
        copyfile(migration, old_schema / migration.name)
    with monkeypatch.context() as original:
        original.setattr(db, "MIGRATIONS", old_schema)
        old_store = db.Store()
        with old_store.tx() as connection:
            connection.execute(
                """INSERT INTO model_attempts(batch_id,request_key,attempt,started,ended,provider,purpose,
                                              model,outcome,reserved_microusd,estimated_microusd)
                   VALUES('legacy','legacy',1,?,?,'openai','qualification','fixture','completed',350,30)""",
                (metrics.now(), metrics.now()),
            )

    store = db.Store()
    [attempt] = models.model_usage(store)["attempts"]
    assert attempt["item_count"] is None
    assert attempt["cost_status"] == "estimated"
    actual = metrics.operational_metrics(store)["metrics"]
    assert actual["estimated_cost_per_qualification_model_batch"]["value"] == 30
    assert actual["cost_per_evaluation"]["denominator"] is None
    assert actual["cost_per_evaluation"]["value"] is None
    assert actual["qualification_model_batches_with_unknown_item_count"]["value"] == 1
