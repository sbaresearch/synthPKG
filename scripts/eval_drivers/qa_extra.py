import json, collections as C
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
import sys; sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.eswc.qa_benchmark import CONDITIONS, FEWSHOT_CONDITIONS
from privpkg.generator.qa_benchmark import PARAM_OF, template_family
from experiments.eswc.lib.layout import benchmark_dir, data_root, is_archive
DATA = data_root(Path(__file__).resolve().parents[2] / "collections")
B = str((benchmark_dir(DATA) if is_archive(DATA) else EV / "release-v1/core/benchmark") / "qa") + "/"
res = json.load(open(str(EV / "qa_results.json")))
meta = {}
for p in res["meta"]["personas"]:
    for q in json.load(open(B + p + "/qa_questions.json")): meta[(p, q["qid"])] = q
def mean(x): x = list(x); return sum(x) / len(x) if x else None
rows = []
for x in res["per_persona"]:
    for r in x["results"]:
        m = meta[(x["persona"], r["qid"])]
        rows.append({**r, "persona": x["persona"], "condition": x["condition"], "rate": x["rate"], "tpl": m["template_id"], "atype": m["answer_type"], "kind": m["result_kind"]})
out = {}
BG = {"t45", "t46", "t47", "t48"}
# Booleans are decidable answers: yes = gold True, no = gold False (stored `gold`; results without it use the old
# convention where an empty gold marked a false ASK).
def yes(r): return r["gold"] is True if r.get("gold") is not None else not r["gold_empty"]
def no(r): return r["gold"] is False if r.get("gold") is not None else r["gold_empty"]
BASE_KEYS = ("bool_acc", "n_bool", "n_bool_yes", "bool_yes_share", "f1_nonbool_ne", "base_majority_fit")
for cond in CONDITIONS + FEWSHOT_CONDITIONS:
    for rate in (0.0, 0.25, 0.5):
        sel = [r for r in rows if r["condition"] == cond and r["rate"] == rate]
        if not sel: continue
        ne = [r for r in sel if r["answerable_by_condition"] and not r["gold_empty"]]
        c = out.setdefault(f"{cond}|{rate}", {})
        c["domain_ne"] = {d: {"n": len([r for r in ne if r["domain"] == d]), "f1": mean(r["f1"] for r in ne if r["domain"] == d)} for d in sorted({r["domain"] for r in ne})}
        c["domain_all"] = {d: {"n": len([r for r in sel if r["domain"] == d]), "f1": mean(r["f1"] for r in sel if r["domain"] == d)} for d in sorted({r["domain"] for r in sel})}
        bg = [r for r in sel if r["tpl"] in BG]
        c["bg_tpl_all"] = {"n": len(bg), "f1": mean(r["f1"] for r in bg), "em": mean(r["em"] for r in bg), "abstained": mean(r["abstained"] for r in bg), "parse_fail": sum(r["parse_failure"] for r in bg)}
        c["bg_tpl_by_t"] = {t: {"n": len([r for r in bg if r["tpl"] == t]), "f1": mean(r["f1"] for r in bg if r["tpl"] == t)} for t in sorted(BG)}
        c["single_all"] = mean(r["f1"] for r in sel if not r["cross_domain"] and r["domain"] != "behaviour")
        c["cross_all"] = mean(r["f1"] for r in sel if r["cross_domain"])
        bo = [r for r in sel if r["atype"] == "boolean"]
        nonbo_ne = [r for r in ne if r["atype"] != "boolean"]
        bo_ne = [r for r in ne if r["atype"] == "boolean"]
        c["boolean"] = {"n_all": len(bo), "n_true": sum(yes(r) for r in bo), "n_false": sum(no(r) for r in bo),
                        "model_em_all": mean(r["em"] for r in bo), "model_f1_all": mean(r["f1"] for r in bo),
                        "n_ne": len(bo_ne), "model_em_ne": mean(r["em"] for r in bo_ne), "nonbool_em_ne": mean(r["em"] for r in nonbo_ne), "nonbool_f1_ne": mean(r["f1"] for r in nonbo_ne), "n_nonbool_ne": len(nonbo_ne),
                        "model_abstain_on_true": mean(r["abstained"] for r in bo if yes(r)), "model_em_true": mean(r["em"] for r in bo if yes(r)),
                        "model_correct_on_false": mean(r["em"] for r in bo if no(r))}
        c["boolean"]["const_true_acc_all"] = c["boolean"]["n_true"] / len(bo)
        c["boolean"]["majority_acc_all"] = max(c["boolean"]["n_true"], c["boolean"]["n_false"]) / len(bo)
        c["boolean"]["const_true_acc_ne"] = mean(yes(r) for r in bo_ne)
        c["boolean"]["xdomain_ask_n"] = len([r for r in bo if r["cross_domain"]])
        c["boolean"]["xdomain_ask_true"] = sum(yes(r) for r in bo if r["cross_domain"])
        row = next((x for x in res["rows"] if x["condition"] == cond and x["rate"] == rate), {})
        c["baselines"] = {k: v for k, v in row.items() if k.startswith("base_") or k in BASE_KEYS}   # from qa_agg (CIs there)
# yes/no balance of the benchmark (gold is condition-independent: schema, rate 0), per template and per family
sel = [r for r in rows if r["condition"] == "schema" and r["rate"] == 0.0 and r["atype"] == "boolean"]
per_t, per_f = {}, {}
for r in sel:
    for d, k in ((per_t, r["tpl"]), (per_f, template_family(r["tpl"]))):
        d.setdefault(k, {"yes": 0, "no": 0})["yes" if yes(r) else "no"] += 1
ny = sum(v["yes"] for v in per_t.values()); nn = sum(v["no"] for v in per_t.values())
out["balance"] = {"n_bool": ny + nn, "n_yes": ny, "n_no": nn, "yes_share": ny / (ny + nn) if ny + nn else None,
                  "by_template": dict(sorted(per_t.items())), "by_family": dict(sorted(per_f.items())),
                  "n_param_templates": len(set(per_t) & set(PARAM_OF))}
from provenance import stamp  # noqa: E402
out = {**out, "provenance": stamp({})} if isinstance(out, dict) else out
json.dump(out, open(str(EV / "qa_extra.json"), "w"), indent=1)
print("balance", {k: v for k, v in out["balance"].items() if not k.startswith("by_")})
sys.path.insert(0, str(Path(__file__).resolve().parent)); from sample_filter import present_keys  # noqa: E402
for k in present_keys(out, ("none|0.0", "schema|0.0", "schema+background|0.0", "schema|0.5")):   # rates not run are absent
    c = out[k]; print(k); print(" bg", c["bg_tpl_all"], c["bg_tpl_by_t"]); print(" bool", c["boolean"]); print(" dom_ne", {d: (v["n"], round(v["f1"], 3)) for d, v in c["domain_ne"].items()}); print(" single_all", c["single_all"], "cross_all", c["cross_all"])
