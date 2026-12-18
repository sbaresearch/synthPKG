"""predictions.jsonl of the 214-question QA evaluation: generated queries and predicted rows, with the paper's scores."""
import json
from pathlib import Path
from statistics import mean

D = Path(__file__).resolve().parents[2] / "results/eval-r3/qa-eval-48"


def _preds():
    return [json.loads(line) for line in (D / "predictions.jsonl").read_text(encoding="utf-8").splitlines()]


def test_predictions_scores_match_paper():
    rows = _preds()
    assert len(rows) == 428 and len({(r["id"], r["condition"]) for r in rows}) == 428
    by = {c: [r for r in rows if r["condition"] == c] for c in ("schema", "schema+fewshot")}
    assert [len(v) for v in by.values()] == [214, 214]
    assert round(mean(r["f1"] for r in by["schema"]), 3) == 0.407 and sum(r["exact"] for r in by["schema"]) == 87
    assert round(mean(r["f1"] for r in by["schema+fewshot"]), 3) == 0.654 and sum(r["exact"] for r in by["schema+fewshot"]) == 140
    assert all(r["generated_query"] and r["question"] for r in rows)


def test_predictions_match_question_results():
    saved = {(r["persona"] + "/" + r["qid"], m): s for r in json.loads((D / "question-results.json").read_text())
             for m, s in r["scores"].items()}
    for r in _preds():
        assert saved[(r["id"], r["condition"])]["f1"] == r["f1"]
