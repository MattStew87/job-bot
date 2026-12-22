from jobbot.db import ROOT
from tools.evaluate import evaluate


def test_grader_replays_every_case_and_rejects_always_yes():
    source = ROOT / "evals" / "qualification.json"
    result = evaluate(source)
    assert result["cases"] == 80
    assert result["precision"] >= 0.95 and result["recall"] >= 0.95
    assert not result["false_approvals"] and result["unknowns_held"] == result["unknowns"]
    seen = set()

    def yes(job, profile, prefs):
        assert not {"why", "expected", "id"} & job.keys()
        seen.add(job["url"])
        return {"decision": "eligible", "reasons": []}

    broken = evaluate(source, yes)
    assert len(seen) == 80
    assert broken["precision"] < 0.5 and broken["false_approvals"] == 49
