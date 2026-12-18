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


def test_paper_table_printed():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, str(D / "verify.py")], capture_output=True, text=True, check=True).stdout
    lines = out.splitlines()
    i = lines.index("Task                Setting                     Metric     Score")
    assert [" ".join(x.split()) for x in lines[i + 1:i + 3]] == [
        "Question answering Schema summary Answer F1 0.407",
        "Summary and three examples Answer F1 0.654"]


def test_funnel_numbers_in_readme():
    root = D.parents[2]
    gate = json.loads((root / "results" / "eval-r3" / "results" / "qa_gate.json").read_text())
    sample = json.loads((root / "results" / "eval-r3" / "qa_sample.json").read_text())
    readme = (D / "README.md").read_text()
    section = readme.split("## How the questions were selected")[1].split("\n## ")[0]
    for v in (gate["templates_total"], gate["templates_dropped"], gate["templates_kept"], gate["asked"],
              gate["dropped_template"], gate["both_empty"], gate["dropped"], gate["kept"],
              sample["n"], sample["seed"], sample["population"], sample["n_strata"], 214, 48):
        assert f"{v:,}" in section or str(v) in section
    assert gate["asked"] - gate["dropped"] == gate["kept"]
    assert gate["dropped_template"] + gate["both_empty"] == gate["dropped"]
    assert "retrospective" not in readme.lower()
