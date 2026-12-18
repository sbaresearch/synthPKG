"""QA evaluation covers the 48 non-example personas (the 12 example personas are excluded): 214 questions."""
import json
from pathlib import Path

D = Path(__file__).resolve().parents[1] / "results" / "eval-r3" / "qa-eval-48"
SPLITS = Path(__file__).resolve().parents[1] / "data" / "synthpkg-60-v1.0" / "benchmark" / "splits.json"


def _summary():
    return json.loads((D / "summary.json").read_text())["all"]["all"]


def test_counts():
    s = _summary()
    assert (s["n"], s["personas"]) == (214, 48)
    assert len(json.loads((D / "templates.json").read_text())) == 9


def test_no_dev_persona():
    rows = json.loads((D / "question-results.json").read_text())
    assert len({r["persona"] for r in rows}) == 48
    assert len({r["template_id"] for r in rows}) == 9
    if SPLITS.exists():
        dev = set(json.loads(SPLITS.read_text())["splits"]["dev"])
        assert not dev & {r["persona"] for r in rows}


def test_scores():
    s = _summary()
    assert round(s["schema"]["mean_f1"], 3) == 0.407 and s["schema"]["exact"] == 87
    assert round(s["schema+fewshot"]["mean_f1"], 3) == 0.654 and s["schema+fewshot"]["exact"] == 140
