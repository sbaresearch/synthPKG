"""Aggregate the per-persona ER results of er_one.py: rows on all personas and on the test split (persona-bootstrap
CIs). ER_HARD=1 aggregates the harder ER setting (<EVAL_DIR>/er_hard -> er_hard_results.json, plus the hard-case counts);
ER_HARD=1 ER_MASK=1 the masked-label variant of it (<EVAL_DIR>/er_hard_mask -> er_hard_mask_results.json)."""
import json, glob, statistics, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import experiments.eswc.er_benchmark as E, experiments.eswc.er_resolvers as R
from experiments.eswc.lib.bootstrap import add_er_cis
from experiments.eswc.lib.layout import collection_dir, data_root
from experiments.eswc.variants import select_persona_dirs, persona_key
import os
EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
HARD = os.environ.get("ER_HARD") == "1"
MASK = os.environ.get("ER_MASK") == "1"
if MASK and not HARD: sys.exit("ER_MASK=1 requires ER_HARD=1")
SUB, RESULT = ("er_hard_mask", "er_hard_mask_results.json") if MASK else ("er_hard", "er_hard_results.json") if HARD else ("er", "er_results.json")
ORDER = ["exact_label", "fuzzy_label", "tfidf", "llm"]
per, llm = [], {"calls": 0, "parse_failures": 0, "errors": 0, "retries": 0, "in": 0, "out": 0, "secs": 0}
for f in sorted(glob.glob(str(EV / SUB / "*.json"))):
    d = json.load(open(f)); per += d["per_persona"]
    for k in llm: llm[k] += d["llm"][k]


def rows_of(per):
    rows = []
    for (r, c, rate) in sorted({(p["resolver"], p["context"], p["rate"]) for p in per}, key=lambda t: (ORDER.index(t[0]), t[1] == "on", t[2])):
        sc = [p for p in per if (p["resolver"], p["context"], p["rate"]) == (r, c, rate)]
        row = {"resolver": r, "context": c, "rate": rate, "n_personas": len(sc)}
        for k in ("n_aliases", "n_contacts", "n_singleton_gold"): row[k] = statistics.fmean(s[k] for s in sc)
        for view, pre in (("all", ""), ("alias_only", "ao_"), ("alias_anchored", "aa_")):
            for metric, mk in (("pairwise", "pw"), ("bcubed", "bc")):
                for i, m in enumerate("prf"): row[f"{pre}{mk}_{m}"] = statistics.fmean(s[view][metric][i] for s in sc)
        rows.append(row)
    return rows


DATA = data_root(Path(__file__).resolve().parents[2] / "collections")
test = {persona_key(d) for d in select_persona_dirs(DATA, E.ER_COLLECTION, "test")}
per_test = [p for p in per if persona_key(Path(p["persona"])) in test]
llm["usd"] = E._llm_usd(llm["in"], llm["out"])
res = {"rows": rows_of(per), "per_persona": per,
       "meta": {"personas": len({p["persona"] for p in per}), "llm_model": R.LLM_SPEC["model"], "fuzzy_threshold": R.FUZZY_THRESHOLD,
                "tfidf_threshold": R.TFIDF_THRESHOLD, "tfidf_method": R.TFIDF_METHOD, "llm": llm, "persona_set": "all",
                "collection": "synthpkg-60-alias", "hard_cases": HARD, "masked_labels": MASK, "setting": "harder ER setting, masked labels" if MASK else "harder ER setting" if HARD else "standard ER setting",
                "llm_config": R.llm_config(), "n_personas_test": len(test), "test_personas": sorted(test)}}
add_er_cis(res)        # persona-bootstrap CIs per row and the paired LLM - exact_label margin
test_res = add_er_cis({"rows": rows_of(per_test), "per_persona": per_test})
res["rows_test"], res["er_margins_test"] = test_res["rows"], test_res["er_margins"]
if HARD:               # hard-case counts per persona (er_gold/<key>/hard_cases.json, else recomputed)
    from experiments.eswc.er_hard_cases import apply_hard_cases
    from rdflib import Graph
    counts = []
    for pd in sorted({p["persona"] for p in per}):
        f = Path(pd) / "hard_cases.json"
        if f.is_file():
            h = json.loads(f.read_text())
        else:
            h = apply_hard_cases(Graph().parse(str(Path(pd) / "observed_pkg.ttl"), format="turtle"), E.persona_seed(Path(pd)))
        counts.append({"persona": pd, "homonym_pairs": h["n_homonym_pairs"], "variant_aliases": h["n_variant_aliases"],
                       "ops": [v["op"] for v in h["variants"]]})
    res["meta"]["hard"] = {"homonym_pairs_mean": statistics.fmean(c["homonym_pairs"] for c in counts),
                           "variant_aliases_mean": statistics.fmean(c["variant_aliases"] for c in counts),
                           "ops": {op: sum(c["ops"].count(op) for c in counts) for op in sorted({o for c in counts for o in c["ops"]})},
                           "per_persona": counts}
from provenance import stamp  # noqa: E402
stamp(res["meta"])
json.dump(res, open(str(EV / RESULT), "w"), indent=1)
print(llm, res["meta"].get("hard", {}).get("ops"))
for tag, rows in (("all", res["rows"]), ("test", res["rows_test"])):
    for r in rows: print(tag, f"{r['resolver']:12}{r['context']:4}{r['rate']:.2f} P{r['aa_pw_p']:.3f} R{r['aa_pw_r']:.3f} F{r['aa_pw_f']:.3f} B3F{r['aa_bc_f']:.3f} n={r['n_personas']}")
