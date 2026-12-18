"""Recover the generated SPARQL queries and predicted rows of the 214-question QA evaluation (offline).

The original run (results/eval-r3/qa_results.json) cached every model response on disk, keyed by
sha256(json([model_spec, prompt, max_tokens])). The cache holds the response text but no question id, so this script
rebuilds the exact prompt of every (question, condition) pair with the release code (schema summary of the observed
graph, three retrieved examples for ``schema+fewshot``), looks the response up in the cache, extracts the SPARQL and
runs it on the persona's observed graph with the original executor and scorer. No model is called: a missing cache
entry is reported and that pair is skipped.

Usage (from the repository root):
    python scripts/qa_recover_predictions.py --cache <run>/out/eval-r3/qa/cache \
        [--data data/synthpkg-60-v1.0] [--out results/eval-r3/qa-eval-48/predictions.jsonl]

``--endpoint`` must be the Azure endpoint string of the original run (part of the cache key; the released
``er_resolvers.LLM_SPEC`` carries a placeholder). ``--data`` defaults to $SYNTHPKG_DATA, else ``data/synthpkg-60-v1.0``. Scores are checked against
``question-results.json``; any mismatch is printed and the exit code is 1.
"""
import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
MODES = ("schema", "schema+fewshot")
ROW_CAP = 200          # predicted rows stored per prediction (the number of rows is kept in predicted_n_rows)
QR = REPO / "results/eval-r3/qa-eval-48"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", type=Path, required=True, help="LLM response cache of the original run (qa/cache)")
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("SYNTHPKG_DATA", REPO / "data/synthpkg-60-v1.0")))
    ap.add_argument("--endpoint", help="Azure endpoint string of the original run; it is part of the cache key and is "
                    "scrubbed from the released er_resolvers.LLM_SPEC (default: the value in that file)")
    ap.add_argument("--out", type=Path, default=QR / "predictions.jsonl")
    a = ap.parse_args(argv)

    import experiments.eswc.qa_benchmark as Q
    import experiments.eswc.er_resolvers as R
    from experiments.eswc.lib.layout import benchmark_dir, collection_dir, is_archive
    from privpkg.llm import model_spec
    from experiments.lib.qa import answer_f1, execute
    from experiments.lib.text2sparql import _extract_sparql
    from rdflib.plugins.sparql import prepareQuery

    data = a.data
    if not is_archive(data):
        sys.exit(f"{data} is not an extracted synthpkg-60 release archive")
    bench = benchmark_dir(data)
    spec = model_spec({**R.LLM_SPEC, **({"endpoint": a.endpoint} if a.endpoint else {})})
    saved = {(r["persona"], r["qid"]): r for r in json.loads((QR / "question-results.json").read_text())}
    by_persona = {}
    for (p, q) in saved:
        by_persona.setdefault(p, set()).add(q)
    pool = Q.dev_fewshot_pool(data, bench / "qa")          # few-shot examples come from the dev split only

    out, missing, mismatch = [], [], []
    for key in sorted(by_persona):
        keep = by_persona[key]
        Q.filter_agreeing = lambda qs, ds, keep=keep: ([q for q in qs if q["qid"] in keep], [])  # as in qa_one.py
        pd, src = bench / "qa" / key, collection_dir(data, "synthpkg-60") / key
        persona_iri, questions, gold = Q._gold(src)
        graph = Q._graph(pd, 0.0, None)
        summary = Q._summary(pd, 0.0, None, graph)
        for cond in MODES:
            for q in questions:
                tid = Q.template_id(q["qid"], q["domain"], q["nl"])
                shots = Q.select_examples({**q, "template_id": tid}, Q.persona_key_of(pd),
                                          pool) if cond == "schema+fewshot" else None
                prompt = Q.build_prompt(cond, persona_iri, q["nl"], summary, shots)
                f = Q._cache_file(a.cache, spec, prompt, Q.MAX_TOKENS)
                if not f.exists():
                    missing.append((key, q["qid"], cond)); continue
                text = json.loads(f.read_text())["text"]
                sparql = Q._finish(_extract_sparql(text), persona_iri)
                rows, parse_failure, exec_failure = None, False, False
                try:
                    prepareQuery(sparql)
                except Exception:  # noqa: BLE001
                    parse_failure = True
                if not parse_failure:
                    rows, ok = execute(sparql, graph, Q.GEN_TIMEOUT_S)
                    exec_failure = not ok
                g = gold[q["qid"]]
                f1, em = answer_f1(rows, g), rows is not None and rows == g
                if isinstance(rows, bool) or rows is None:
                    pred, n = rows, None
                else:
                    srt = sorted([str(v) for v in r] for r in rows)
                    pred, n = srt[:ROW_CAP], len(srt)
                s = saved[(key, q["qid"])]["scores"][cond]
                if f1 != s["f1"] or em != s["em"]:
                    mismatch.append((key, q["qid"], cond, f1, s["f1"]))
                out.append({"id": f"{key}/{q['qid']}", "template": tid, "persona": key, "condition": cond,
                            "question": q["nl"], "model_output": text, "generated_query": sparql,
                            "parse_failure": parse_failure, "exec_failure": exec_failure,
                            "predicted_rows": pred, "predicted_n_rows": n, "predicted_rows_cap": ROW_CAP,
                            "gold_answer": saved[(key, q["qid"])]["reference_answer"], "f1": f1, "exact": em})
    out.sort(key=lambda r: (r["template"], r["persona"], r["id"], r["condition"]))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    for c in MODES:
        xs = [r for r in out if r["condition"] == c]
        if xs:
            print(f"{c}: n={len(xs)} mean F1={sum(r['f1'] for r in xs)/len(xs):.4f} exact={sum(r['exact'] for r in xs)}")
    print(f"found {len(out)}/{2 * len(saved)}; missing {len(missing)}; score mismatches {len(mismatch)}")
    for m in missing[:20]: print("missing", m)
    for m in mismatch[:20]: print("mismatch", m)
    return 1 if missing or mismatch else 0


if __name__ == "__main__":
    sys.exit(main())
