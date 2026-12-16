"""bgfix rerun: schema+background only. rate 0: all questions (the schema summary of the bg graph changed order
after fhir:code was added to background nodes, so its prompts differ). rates 0.25/0.5: only t45-t48 (new); the
other questions keep their earlier answers. none/schema are untouched (prompts byte-identical, cached)."""
import json, os, sys, time, pickle, shutil
import sys as _s, pathlib as _p; _s.path.insert(0, str(_p.Path(__file__).resolve().parent)); from provenance import stamp  # noqa: E402
from dataclasses import asdict
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
S = Path(str(EV / "qa"))
from experiments.eswc.lib.layout import benchmark_dir, collection_dir, data_root, is_archive
DATA = data_root(REPO / "collections")
BENCH = benchmark_dir(DATA) if is_archive(DATA) else Path(str(EV / "release-v1/core/benchmark"))
os.environ["SYNTHPKG_USAGE_LOG"] = str(S / "usage_bgfix.jsonl")
from privpkg.env import load_env
load_env(REPO / ".env")
import experiments.eswc.qa_benchmark as Q
from privpkg.llm import model_spec
import experiments.eswc.er_resolvers as R

key = sys.argv[1]; workers = int(sys.argv[2]) if len(sys.argv) > 2 else 4
pd = BENCH / "qa" / key; src = collection_dir(DATA, "synthpkg-60") / key
D = S / "persona" / key.replace("/", "__")
keep = {q["qid"] for q in json.loads((pd / "qa_questions.json").read_text())}
Q.filter_agreeing = lambda qs, ds: ([q for q in qs if q["qid"] in keep], [])
BG = {f"persona_001_qa_{n}" for n in (45, 46, 47, 48)}
orig_gold, orig_oracle = Q._gold.__wrapped__, Q._oracle.__wrapped__
old = D / "stale_pre_bgfix"; old.mkdir(exist_ok=True)
for n in ["gold.pkl", "bgreq.json"] + [p.name for p in D.glob("oracle_*_True.json")]:
    if (D / n).exists(): shutil.move(str(D / n), str(old / n))
subset = {"on": False}
def gold(source_dir):
    f = D / "gold.pkl"
    if f.exists(): r = pickle.load(open(f, "rb"))
    else:
        r = orig_gold(source_dir); pickle.dump(r, open(f, "wb"))
    if subset["on"]:
        p, qs, g = r; qs = [q for q in qs if q["qid"] in BG]; return p, qs, {q["qid"]: g[q["qid"]] for q in qs}
    return r
def oracle(var_dir, rate, background, source_dir):
    f = D / f"oracle_{rate}_{background is not None}{'_bg' if subset['on'] else ''}.json"
    if f.exists(): return json.loads(f.read_text())
    r = orig_oracle(var_dir, rate, background, source_dir); f.write_text(json.dumps(r)); return r
Q._gold = gold; Q._oracle = oracle
spec = model_spec(R.LLM_SPEC); cache_dir = S / "cache"; cond = "schema+background"
for rate in (0.0, 0.25, 0.5):
    out = D / f"res_{cond}_{rate}.json"
    prev = json.loads((D / f"res_{cond}_{rate}.json.pre_bgfix").read_text()) if (D / f"res_{cond}_{rate}.json.pre_bgfix").exists() else json.loads(out.read_text())
    if not (D / f"res_{cond}_{rate}.json.pre_bgfix").exists(): shutil.copy(out, D / f"res_{cond}_{rate}.json.pre_bgfix")
    if prev.get("bgfix"): continue
    subset["on"] = rate != 0.0
    usage = Q.Usage(); t = time.time()
    rs = [asdict(r) for r in Q.run_condition(pd, cond, rate, spec, source_dir=src, usage=usage, cache_dir=cache_dir, workers=workers)]
    if rate != 0.0:
        new = {r["qid"]: r for r in rs}
        rs = [new.get(r["qid"], r) for r in prev["results"]]
    u = {k: v + prev["usage"].get(k, 0) for k, v in asdict(usage).items()}
    out.write_text(json.dumps({"persona": key, "condition": cond, "rate": rate, "results": rs, "usage": u,
                               "secs": prev["secs"] + time.time() - t, "bgfix": True, "new_usage": asdict(usage), **stamp({})}))
    print(key, rate, "tokens_in", usage.tokens_in, "tokens_out", usage.tokens_out, "hits", usage.cache_hits, flush=True)
subset["on"] = False
(D / "bgreq.json").write_text(json.dumps(Q._background_required(src)))
(D / "bgfix_done").write_text("1")
