"""Replay independent synthetic qualification cases without exposing labels to the grader."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from jobbot.db import ROOT
from jobbot.qualification import grade

LABELS = {"eligible", "unsuitable", "clarify", "insufficient"}


def evaluate(path: Path, grader=grade):
    raw = path.read_bytes()
    corpus = json.loads(raw)
    cases = corpus["cases"]
    if (
        not cases
        or len({x["id"] for x in cases}) != len(cases)
        or {x["expected"] for x in cases} != LABELS
    ):
        raise ValueError("Expected unique cases covering all four decisions")
    confusion = Counter()
    errors = []
    for row in cases:
        result = grader(
            row["job"],
            corpus["profile"] | row.get("profile", {}),
            corpus["preferences"] | row.get("preferences", {}),
        )
        actual = result["decision"]
        if actual not in LABELS:
            raise ValueError("Invalid decision")
        expected = row["expected"]
        confusion[expected, actual] += 1
        if actual != expected:
            errors.append(
                {
                    "id": row["id"],
                    "expected": expected,
                    "actual": actual,
                    "why": row["why"],
                    "reasons": result["reasons"],
                }
            )

    def count(positive, predicted):
        return sum(n for (e, a), n in confusion.items() if e in positive and a in predicted)

    yes = {"eligible"}
    hard = {"unsuitable"}
    unknown = LABELS - yes - hard
    kept = LABELS - hard
    hits = count(yes, yes)
    return {
        "dataset_sha256": hashlib.sha256(raw).hexdigest(),
        "cases": len(cases),
        "accuracy": 1 - len(errors) / len(cases),
        "precision": hits / max(1, count(LABELS, yes)),
        "recall": hits / count(yes, LABELS),
        "review_retention": count(kept, kept) / count(kept, LABELS),
        "unknowns_held": count(unknown, unknown),
        "unknowns": count(unknown, LABELS),
        "hard_exclusions": count(hard, hard),
        "hard_exclusions_expected": count(hard, LABELS),
        "false_approvals": count(LABELS - yes, yes),
        "false_rejections": count(kept, hard),
        "missed_eligible": count(yes, LABELS - yes),
        "provider_calls": 0,
        "tokens_per_case": 0,
        "matrix": {label: {v: confusion[label, v] for v in sorted(LABELS)} for label in sorted(LABELS)},
        "errors": errors,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases", type=Path, default=ROOT / "evals" / "qualification.json")
    p.add_argument("--details", action="store_true")
    p.add_argument("--gate", action="store_true")
    args = p.parse_args()
    result = evaluate(args.cases)
    if not args.details:
        result.pop("errors")
    print(json.dumps(result, indent=2))
    if args.gate and (
        result["precision"] < 0.95 or result["recall"] < 0.95 or result["tokens_per_case"] > 5000
    ):
        raise SystemExit(1)
