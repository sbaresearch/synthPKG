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
            split = ("test" if persona in meta["test_personas"] else
                     "dev" if persona in meta["dev_personas"] else "train")
            check(split == sample[uid]["split"], uid)
            if split == "dev":  # dev personas are the few-shot example pool, not evaluated
                continue
            base = dict(persona=persona, qid=q["qid"], template_id=q["template_id"],
                        split=split, reference_answer=q["gold"])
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
    check(all(r["split"] != "dev" for r in rows), "Dev persona in evaluation set")
    for row in rows:
        check(set(row["scores"]) == set(MODES), "Missing paired result")
        for score in row["scores"].values():
            check(score["f1"] == float(score["em"]), "Unexpected partial match")
    result = {}
    for label, valid in [("all", ids)] + [(i, [i]) for i in ids]:
        result[label] = {}
        for group in ("all", "test"):
            sub = [r for r in rows if r["template_id"] in valid
                   and (group == "all" or r["split"] == group)]
            stats = summarize(sub)
            result[label][group] = stats
            if label == "all":
                expected = (48, 214, 87, 140) if group == "all" else (12, 51, 22, 35)
                check((stats["personas"], stats["n"], *(stats[m]["exact"] for m in MODES))
                      == expected, "Summary mismatch")
    return result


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
    parser = argparse.ArgumentParser(description=__doc__)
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
    if args.source:
        check(collect(args.source, ids) == rows, "Saved run differs from the exported questions")
    print("Scope      Questions   Schema F1   Three-example F1    Test N    Test F1 (schema / examples)")
    for key, values in stats.items():
        a, t = values["all"], values["test"]
        print(f"{key:7} {a['n']:11} {a[MODES[0]]['mean_f1']:11.3f} {a[MODES[1]]['mean_f1']:18.3f}"
              f" {t['n']:9} {t[MODES[0]]['mean_f1']:11.3f} / {t[MODES[1]]['mean_f1']:.3f}")
    if args.dataset:
        output = list(enrich(rows, args.dataset))
        with args.out.open("x", encoding="utf-8") as dest:
            json.dump(output, dest, ensure_ascii=False, indent=2)
            dest.write("\n")


if __name__ == "__main__":
    main()
