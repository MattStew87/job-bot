from tools.evaluate_mail import evaluate, summarize


def test_mail_benchmark_gate():
    report = evaluate()
    assert report["dataset_sha256"] == "a9d0aff288779da24dcb6db4ee4af6a6c8d46139cce96a827bd556712bb4324a"
    assert report["gate_passed"], report["errors"]


def test_mail_metrics_distinguish_link_safety_coverage_and_proof():
    first = {
        "manual": False,
        "expected_job": "job-a",
        "actual_job": "job-a",
        "expected_proofs": [],
        "proofs": [],
        "confirmed": [],
        "category": "recruiter",
        "review": False,
    }
    observations = [
        first,
        first | {"actual_job": "job-b", "proofs": ["job-b"], "confirmed": ["job-b"]},
        first | {"expected_job": None, "actual_job": None, "category": None},
        first | {"actual_job": None, "review": True},
        first | {"manual": True, "expected_proofs": ["job-a"]},
    ]

    report = summarize(observations)

    assert report["messages"] == 4
    assert report["manual_steps"] == 1
    assert report["automatic_links"] == 2
    assert report["incorrect_automatic_links"] == 1
    assert report["abstentions"] == 2
    assert report["correct_abstentions"] == 1
    assert report["missed_links"] == 1
    assert report["discarded_messages"] == 1
    assert report["pending_reviews"] == 1
    assert report["matching_accuracy"] == 0.5
    assert report["automatic_coverage"] == 0.5
    assert report["false_proofs"] == 1
    assert report["missing_proofs"] == 1
    assert report["wrong_confirmation_steps"] == 2
    assert not report["gate_passed"]
