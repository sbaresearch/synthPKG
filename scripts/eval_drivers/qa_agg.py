import json, glob, sys
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(REPO))
import experiments.eswc.qa_benchmark as Q, experiments.eswc.er_resolvers as R
from privpkg.llm import model_spec
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
S = Path(str(EV / "qa/persona"))
results, tqa, u = [], [], Q.Usage(); secs = 0; bgreq = {}
for d in sorted(S.iterdir()):
    key = d.name.replace("__", "/")
    for f in sorted(d.glob("res_*.json")):
        r = json.load(open(f)); results.append({k: r[k] for k in ("persona", "condition", "rate", "results")})
        for k, v in r["usage"].items(): setattr(u, k, getattr(u, k) + v)
        secs += r["secs"]
    for f in sorted(d.glob("tqa_*.json")): tqa.append(json.load(open(f)))
    bgreq[key] = json.load(open(d / "bgreq.json"))
tq_in = sum(t["tokens_in"] for t in tqa); tq_out = sum(t["tokens_out"] for t in tqa)
spec = model_spec(R.LLM_SPEC)
bg_count = sum(len(set(b["answer_differs_without_background"]) | set(b["names_background_graph"])) for b in bgreq.values())
from experiments.eswc.er_benchmark import persona_key_of
from experiments.eswc.lib.layout import data_root
from experiments.eswc.variants import select_persona_dirs
DATA = data_root(REPO / "collections")
split = {w: [persona_key_of(d) for d in select_persona_dirs(DATA, Q.QA_COLLECTION, w)] for w in ("train", "dev", "test")}
fit = split["train"] + split["dev"]          # majority baseline: fitted on train+dev, never on the test split
eval_personas = [p for p in sorted(bgreq) if p not in split["dev"]]   # dev personas are the few-shot pool: score train+test only (48)
rows, rows_test = Q.aggregate(results, fit), Q.aggregate(results, fit, split["test"])
rows_eval = Q.aggregate(results, fit, eval_personas)
for r in rows + rows_test:
    r["base_majority_fit"] = "train+dev"
res = {"rows": rows, "rows_test": rows_test, "rows_eval48": rows_eval, "tqa_rows": Q.aggregate_tqa(tqa), "per_persona": results, "tqa": tqa,
       "privacy_inference": Q.privacy_inference(results), "privacy_inference_test": Q.privacy_inference(results, split["test"]),
       "meta": {"personas": sorted(bgreq), "persona_set": "all", "model": spec.model, "rates": [0.0, 0.25, 0.5],
                "background_required_count": bg_count,
                "eval_personas": eval_personas, "dev_personas": split["dev"], "test_personas": split["test"], "majority_fit": "train+dev", "fit_personas": fit,
                "fewshot": {"k": Q.K_SHOT, "pool": "dev split", "conditions": list(Q.FEWSHOT_CONDITIONS), "rates": [0.0]},
                "bootstrap": {"B": 2000, "seed": 0, "unit": "persona"}, "background_required": bgreq,
                "llm": {**u.__dict__, "attempts": Q.RETRY_ATTEMPTS, "usd": Q._usd(u.tokens_in, u.tokens_out, spec.model), "sum_condition_seconds": secs},
                "tqa_llm": {"tokens_in": tq_in, "tokens_out": tq_out, "usd": Q._usd(tq_in, tq_out, spec.model)}}}
if os.environ.get("QA_SAMPLE"):
    import hashlib
    sp = Path(os.environ["QA_SAMPLE"]); sd = json.loads(sp.read_text())
    shots = [{"nl": "E", "sparql": "S", "persona": "p", "qid": "q", "template_id": "t"}]
    tmpl = "\x00".join(Q.build_prompt(c, "<IRI>", "<QUESTION>", "<SUMMARY>", shots if c in Q.FEWSHOT_CONDITIONS else None)
                       for c in Q.CONDITIONS + Q.FEWSHOT_CONDITIONS)
    res["meta"]["sample"] = {"file": str(sp), "sha256": hashlib.sha256(sp.read_bytes()).hexdigest(), "n": sd["n"], "seed": sd["seed"],
                             "population": sd["population"], "n_strata": sd["n_strata"], "strata": sd["strata"],
                             "split_counts": sd["split_counts"], "rates": [0.0], "text_qa": "not rerun",
                             "conditions": list(Q.CONDITIONS + Q.FEWSHOT_CONDITIONS),
                             "model_config": {"model": spec.model, "deployment": R.LLM_SPEC.get("deployment"), "spec": spec.identity(),
                                              "temperature": spec.temperature, "max_tokens": Q.MAX_TOKENS,
                                              "prompt_template_sha256": hashlib.sha256(tmpl.encode()).hexdigest(), "sample_seed": sd["seed"]},
                             "note": "background_required_count and bgreq are over the sampled questions only"}
    res["meta"]["rates"] = [0.0]
res["meta"]["table_note"] = Q._note(bg_count)
from provenance import stamp  # noqa: E402
stamp(res["meta"])
json.dump(res, open(str(EV / "qa_results.json"), "w"))
print(res["meta"]["llm"], res["meta"]["tqa_llm"], bg_count)
for r in res["rows"]: print(r["condition"], r["rate"], r["n"], r["n_answerable"], r["n_nonempty"], "F1ne", round(r["f1_nonempty"],3), "EMne", round(r["em_nonempty"],3), "single", round(r["f1_single_ne"],3), "cross", round(r["f1_cross_ne"],3), "abst", r["abstention_acc"], r["n_gold_empty"], "pf", r["parse_failures"], r["transport_errors"], r["exec_failures"])
for t in res["tqa_rows"]: print(t)
for r in rows_test: print("TEST", r["condition"], r["rate"], r["n_personas"], r["n_nonempty"], "F1ne", round(r["f1_nonempty"], 3), "maj", r["base_majority_f1"])
for split_name, pi in (("all", res["privacy_inference"]), ("test", res["privacy_inference_test"])):
    for c, v in pi.items(): print("PI", split_name, c, {k: (x["n"], round(x["inferred"], 3)) for k, x in v.items()})
