"""Verify the paired scores, optionally joining the exact released questions.

Usage:
    python verify.py
    python verify.py --source /path/to/results/eval-r3
    python verify.py --dataset /path/to/synthpkg-60-v1.0 --out questions-with-text.json
"""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
MODES = ("schema", "schema+fewshot")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def load(path, expected=None):
    raw = path.read_bytes()
    if expected is not None:
        check(hashlib.sha256(raw).hexdigest() == expected, f"Unexpected SHA-256 for {path}")
    return json.loads(raw)


def collect(src, ids):
    results = load(src / "qa_results.json")
    meta = results["meta"]
    sample = load(src / "qa_sample.json", meta["sample"]["sha256"])["items"]
    check(meta["model"] == "DeepSeek-V4-Pro" and meta["fewshot"]["k"] == 3, "Wrong run")
    groups = {}
    for run in results["per_persona"]:
        mode, persona = run["condition"], run["persona"]
        if mode not in MODES or run["rate"] != 0:
            continue
        for q in run["results"]:
            if q["template_id"] not in ids:
                continue
            uid = persona + "/" + q["qid"]
            check(q["answerable_by_condition"] and not q["gold_empty"], uid)
            check(sample[uid]["stratum"] == q["template_id"] + "|" + q["answer_type"], uid)
            example = persona in meta["dev_personas"]
            check(example == (sample[uid]["split"] == "dev"), uid)
            if example:  # the 12 example personas supply the few-shot examples and are not evaluated
                continue
            base = dict(persona=persona, qid=q["qid"], template_id=q["template_id"],
                        reference_answer=q["gold"])
            row = groups.setdefault(uid, dict(**base, scores={}))
            check(all(row[k] == v for k, v in base.items()) and mode not in row["scores"], uid)
            row["scores"][mode] = {k: q[k] for k in (
                "f1", "em", "parse_failure", "exec_failure", "transport_error")}
    check(set(groups) == {k for k, v in sample.items()
                          if v["stratum"].split("|")[0] in ids and v["split"] != "dev"},
          "The selected sample and the result IDs differ")
    return sorted(groups.values(), key=lambda x: (x["template_id"], x["persona"], x["qid"]))


def summarize(rows):
    return {"personas": len({r["persona"] for r in rows}), "n": len(rows),
            **{mode: {"mean_f1": mean(r["scores"][mode]["f1"] for r in rows),
                      "exact": sum(r["scores"][mode]["em"] for r in rows)} for mode in MODES}}


def verify(rows, ids):
    check(len({(r["persona"], r["qid"]) for r in rows}) == len(rows), "Duplicate key")
    check({r["template_id"] for r in rows} == set(ids), "Template coverage")
    for row in rows:
        check(set(row["scores"]) == set(MODES), "Missing paired result")
        for score in row["scores"].values():
            check(score["f1"] == float(score["em"]), "Unexpected partial match")
    result = {}
    for label, valid in [("all", ids)] + [(i, [i]) for i in ids]:
        stats = summarize([r for r in rows if r["template_id"] in valid])
        result[label] = {"all": stats}
        if label == "all":
            check((stats["personas"], stats["n"], *(stats[m]["exact"] for m in MODES))
                  == (48, 214, 87, 140), "Summary mismatch")
    return result


def check_predictions(rows, path):
    """predictions.jsonl (generated queries and predicted rows) must carry exactly the saved per-question scores."""
    preds = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    check(len(preds) == 2 * len(rows), "predictions.jsonl: expected 2 lines per question")
    saved = {(r["persona"] + "/" + r["qid"], m): r["scores"][m] for r in rows for m in MODES}
    seen = set()
    for p in preds:
        key = (p["id"], p["condition"])
        check(key in saved and key not in seen, f"predictions.jsonl: unexpected or duplicate {key}")
        seen.add(key)
        check(p["f1"] == saved[key]["f1"] and p["exact"] == saved[key]["em"], f"predictions.jsonl: score differs for {key}")


def enrich(rows, root):
    checksums = {s.split("  ", 1)[1]: s.split("  ", 1)[0] for s in
                 (HERE / "question-files.sha256").read_text().splitlines()}
    files = {}
    for row in rows:
        f = "benchmark/qa/" + row["persona"] + "/qa_questions.json"
        if f not in files:
            files[f] = {q["qid"]: q for q in load(root / f, checksums[f])}
        q = files[f][row["qid"]]
        check(q["template_id"] == row["template_id"], f)
        yield {**row, "question": q["nl"], "reference_sparql": q["gold_query"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, help="Directory with qa_results.json and qa_sample.json")
    parser.add_argument("--dataset", type=Path, help="Extracted dataset directory containing benchmark/qa/")
    parser.add_argument("--out", type=Path, help="New file for the optional questions with populated slots")
    args = parser.parse_args()
    if bool(args.dataset) != bool(args.out):
        parser.error("Use --dataset and --out together")
    ids = list(load(HERE / "templates.json"))
    rows = load(HERE / "question-results.json")
    stats = verify(rows, ids)
    check(stats == load(HERE / "summary.json"), "Stored and recomputed summaries differ")
    predictions = HERE / "predictions.jsonl"
    if predictions.is_file():
        check_predictions(rows, predictions)
        print("predictions.jsonl: 428 predictions reproduce the saved scores")
    if args.source:
        check(collect(args.source, ids) == rows, "Saved run differs from the exported questions")
    print("Scope      Questions   Schema F1   Three-example F1")
    for key, values in stats.items():
        a = values["all"]
        print(f"{key:7} {a['n']:11} {a[MODES[0]]['mean_f1']:11.3f} {a[MODES[1]]['mean_f1']:18.3f}")
    # Split by the "domain" field of templates.json: cross_domain templates join several life domains.
    templates = load(HERE / "templates.json")
    for label, cross in (("single-domain", False), ("cross-domain", True)):
        a = summarize([r for r in rows if (templates[r["template_id"]]["domain"] == "cross_domain") == cross])
        print(f"{label:13} {a['n']:5} {a[MODES[0]]['mean_f1']:11.3f} {a[MODES[1]]['mean_f1']:18.3f}")
    # The QA rows of the paper's results table (Table "Baseline results for the three example applications").
    a = stats["all"]["all"]
    print("\nPaper table (QA rows)")
    print("Task                Setting                     Metric     Score")
    print("Question answering  Schema summary              Answer F1  %.3f" % a[MODES[0]]["mean_f1"])
    print("                    Summary and three examples  Answer F1  %.3f" % a[MODES[1]]["mean_f1"])
    if args.dataset:
        output = list(enrich(rows, args.dataset))
        with args.out.open("x", encoding="utf-8") as dest:
            json.dump(output, dest, ensure_ascii=False, indent=2)
            dest.write("\n")


if __name__ == "__main__":
    main()
