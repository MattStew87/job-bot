import pytest

from jobbot.db import ROOT
from jobbot.qualification import grade
from tools.evaluate import evaluate

COHORTS = {
    "qualification": "963169c5b4e89f5eea29ebbe8f81739dddc6e0388cbacfaa5a4be7e25145ddea",
    "independent": "0a9254e0156f2eb31b895e505e7b11c3134be7d2b15204a709f3fcbacd059751",
    "holdout": "2897604773061715f6bac5b56a58607294ce7da52878021eca0f9a1d7916cf3b",
    "field": "e6242cdcffa15d8ce31111c984dcf270fe21e0979b16274004f336f0d52305b3",
    "release": "8df905496db16e3280ac035a4462a001ad94f3d1d5d2e570a73bcc06fec43d30",
}


@pytest.mark.parametrize("cohort", COHORTS)
def test_qualification_gate(cohort):
    path = ROOT / "evals" / f"{cohort}.json"

    def blind(job, profile, prefs):
        assert all(not ({"expected", "why", "label"} & item.keys()) for item in (job, profile, prefs))
        return grade(job, profile, prefs)

    result = evaluate(path, blind)
    assert result["precision"] >= 0.95 and result["recall"] >= 0.95, result["errors"]
    assert result["tokens_per_case"] <= 5000
    assert result["dataset_sha256"] == COHORTS[cohort]
    assert result["false_approvals"] == result["false_rejections"] == 0
    assert result["review_retention"] == 1
