import pytest

from jobbot.db import ROOT
from jobbot.qualification import grade
from tools.evaluate import evaluate


@pytest.mark.parametrize("path", sorted((ROOT / "evals").glob("*.json")), ids=lambda p: p.stem)
def test_qualification_gate(path):
    def blind(job, profile, prefs):
        assert all(not ({"expected", "why", "label"} & item.keys()) for item in (job, profile, prefs))
        return grade(job, profile, prefs)

    result = evaluate(path, blind)
    assert result["precision"] >= 0.95 and result["recall"] >= 0.95, result["errors"]
    assert result["tokens_per_case"] <= 5000
