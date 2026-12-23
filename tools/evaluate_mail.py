"""Replay synthetic mail offline against the inbox and submission history APIs."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jobbot import applications, inbox, jobs, outcomes
from jobbot.db import ROOT, Store

CORPUS = ROOT / "evals" / "correspondence.json"
MAILBOX = "candidate@example.test"


class FixtureMailbox:
    mailbox = MAILBOX

    def __init__(self, message: dict, position: int):
        self.message = message
        self.position = position

    def sync(self, cursor: dict | None, *, page_size: int, since: int):
        yield (
            [self.message],
            {
                "phase": "history",
                "history_id": str(self.position),
                "page_token": None,
                "mailbox": self.mailbox,
            },
        )


def replay(store: Store, catalog: dict, case: dict, epoch: int):
    job_ids = {}
    for slug in case["jobs"]:
        job = catalog[slug]
        posting = {**job, "url": f"https://{job['employer_domain']}/jobs/{slug}"}
        imported = jobs.import_job(store, posting)
        if not imported["created"]:
            raise ValueError(f"Fixture jobs collapsed in {case['id']}")
        job_ids[slug] = imported["job_id"]
    slugs = {job_id: slug for slug, job_id in job_ids.items()}

    with patch.object(applications, "now", return_value=epoch):
        for slug in case.get("attempts", []):
            applications.resolve_submission(
                store, job_ids[slug], "uncertain", "Synthetic interrupted submission.", True
            )

    for index, step in enumerate(case["steps"], start=1):
        manual = "relink_to" in step
        mid = f"m{step['message_step'] if manual else index}"
        if manual:
            outcomes.link_message(store, mid, job_ids[step["relink_to"]], "receipt")
        else:
            message = {
                "id": mid,
                "thread_id": step.get("thread", mid),
                "sender": step["from"],
                "recipient": MAILBOX,
                "sender_verified": True,
                "subject": step["subject"],
                "body": step["body"],
                "received_at": epoch + step.get("sent_after_seconds", index * 60),
            }
            result = inbox.sync_once(store, client=FixtureMailbox(message, index))
            if result["state"] != "ok":
                raise RuntimeError(f"{case['id']} step {index} sync returned {result['state']}")

        row = next((row for row in inbox.list_mail(store) if row["id"] == mid), None)
        actual_job = slugs[row["job_id"]] if row and row["job_id"] else None
        proofs, confirmed = set(), set()
        for slug, job_id in job_ids.items():
            app = applications.inspect_application(store, job_id)
            if any(proof["kind"] == "gmail" for proof in app["proofs"]):
                proofs.add(slug)
            if app["applied_at"] and app["attempt"] in {None, "confirmed"}:
                confirmed.add(slug)
        yield {
            "case": case["id"],
            "step": index,
            "manual": manual,
            "expected_job": step["expected_job"],
            "actual_job": actual_job,
            "category": row["category"] if row else None,
            "review": bool(row and row["review"]),
            "expected_proofs": sorted(step["expected_proofs"]),
            "proofs": sorted(proofs),
            "confirmed": sorted(confirmed),
            "why": step["why"],
        }


def summarize(observations: list[dict]) -> dict:
    """Score link decisions by message and proof errors by job per step."""
    counts = Counter()
    errors = []
    for row in observations:
        expected = row["expected_job"]
        actual = row["actual_job"]
        if row["manual"]:
            counts["manual_steps"] += 1
            counts["incorrect_manual_links"] += actual != expected
        else:
            counts["messages"] += 1
            counts["automatic_links"] += actual is not None
            counts["correct_automatic_links"] += actual is not None and actual == expected
            counts["incorrect_automatic_links"] += actual is not None and actual != expected
            counts["abstentions"] += actual is None
            counts["correct_abstentions"] += actual is None and expected is None
            counts["missed_links"] += actual is None and expected is not None
            counts["pending_reviews"] += row["review"]
            counts["discarded_messages"] += row["category"] is None
        expected_proofs = set(row["expected_proofs"])
        actual_proofs = set(row["proofs"])
        false_proofs = len(actual_proofs - expected_proofs)
        missing_proofs = len(expected_proofs - actual_proofs)
        wrong_confirmation = row["confirmed"] != row["expected_proofs"]
        counts["false_proofs"] += false_proofs
        counts["missing_proofs"] += missing_proofs
        counts["wrong_confirmation_steps"] += wrong_confirmation
        if actual != expected or false_proofs or missing_proofs or wrong_confirmation:
            errors.append(row)

    messages = counts["messages"]
    if not messages:
        raise ValueError("Expected at least one automatic matching decision")
    return dict(counts) | {
        "steps": len(observations),
        "automatic_coverage": counts["automatic_links"] / messages,
        "matching_accuracy": (counts["correct_automatic_links"] + counts["correct_abstentions"])
        / messages,
        "gate_passed": not errors,
        "errors": errors,
    }


def evaluate(path: Path = CORPUS) -> dict:
    raw = path.read_bytes()
    corpus = json.loads(raw)
    cases = corpus["cases"]
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected unique mail evaluation cases")
    observations = []
    with TemporaryDirectory(prefix="job-bot-mail-eval-") as folder:
        for index, case in enumerate(cases):
            store = Store(Path(folder) / str(index))
            observations.extend(replay(store, corpus["jobs"], case, corpus["epoch"]))
    return {"dataset_sha256": hashlib.sha256(raw).hexdigest(), "cases": len(cases)} | summarize(
        observations
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CORPUS)
    parser.add_argument("--details", action="store_true", help="Show each failed fixture step.")
    parser.add_argument(
        "--gate",
        action="store_true",
        help="Require every link, abstention and confirmation to match its label.",
    )
    args = parser.parse_args()
    result = evaluate(args.cases)
    if not args.details and not args.gate:
        result.pop("errors")
    print(json.dumps(result, indent=2))
    return int(args.gate and not result["gate_passed"])


if __name__ == "__main__":
    raise SystemExit(main())
