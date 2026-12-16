"""One persona of the QA benchmark; resumable per (condition, rate) and per gold/oracle (disk caches)."""
import json, os, sys, time, hashlib
from dataclasses import asdict
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
S = Path(str(EV / "qa")); (S / "cache").mkdir(parents=True, exist_ok=True)
from experiments.eswc.lib.layout import benchmark_dir, collection_dir, data_root, is_archive
DATA = data_root(REPO / "collections")
BENCH = benchmark_dir(DATA) if is_archive(DATA) else Path(str(EV / "release-v1/core/benchmark"))
os.environ["SYNTHPKG_USAGE_LOG"] = str(S / "usage.jsonl")
from privpkg.env import load_env
load_env(REPO / ".env")
import experiments.eswc.qa_benchmark as Q
import experiments.eswc.semantic_quality as sq
from experiments.eswc.variants import persona_key
from privpkg.llm import model_spec
import experiments.eswc.er_resolvers as R

key = sys.argv[1]
workers = int(sys.argv[2]) if len(sys.argv) > 2 else 4
pd = BENCH / "qa" / key
src = collection_dir(DATA, "synthpkg-60") / key
D = S / "persona" / key.replace("/", "__"); D.mkdir(parents=True, exist_ok=True)

# 1) the gold gate was already run for this persona (variants.py == qa_gold_check); do not repeat it here
keep = {q["qid"] for q in json.loads((pd / "qa_questions.json").read_text())}
# QA_SAMPLE=<qa_sample.json>: only the sampled questions of this persona (rate 0.0, no TQA); unset = unchanged
import sys as _s; _s.path.insert(0, str(Path(__file__).resolve().parent))
from sample_filter import sampled_qids
SAMPLE = os.environ.get("QA_SAMPLE")
_only = sampled_qids(SAMPLE, key)
if _only is not None: keep &= _only
DRY = bool(os.environ.get("QA_DRY"))   # count cache hits/misses per condition, no LLM call, no result written
Q.filter_agreeing = lambda qs, ds: ([q for q in qs if q["qid"] in keep], [])

# 2) disk caches for the expensive deterministic parts (resume after timeout)
orig_gold, orig_oracle, orig_bgreq = Q._gold.__wrapped__, Q._oracle.__wrapped__, Q._background_required.__wrapped__
def cached_json(name, fn):
    f = D / name
    if f.exists(): return json.loads(f.read_text())
    v = fn(); f.write_text(json.dumps(v)); return v
def gold(source_dir):
    def go():
        persona, qs, g = orig_gold(source_dir)
        return {"persona": persona, "qs": qs, "gold": g}
    # gold answers are sets/frozensets: keep a pickle instead
    import pickle
    f = D / "gold.pkl"
    if f.exists(): return pickle.load(open(f, "rb"))
    r = orig_gold(source_dir); pickle.dump(r, open(f, "wb")); return r
def oracle(var_dir, rate, background, source_dir):
    f = D / f"oracle_{rate}_{background is not None}.json"
    if f.exists(): return json.loads(f.read_text())
    r = orig_oracle(var_dir, rate, background, source_dir); f.write_text(json.dumps(r)); return r
Q._gold = gold; Q._oracle = oracle
spec = model_spec(R.LLM_SPEC)
cache_dir = S / "cache"
rates = [0.0] if SAMPLE else [0.0, 0.25, 0.5]
dry_log = []
if DRY:
    def _dry_generate(spec_, prompt, usage, cache_dir):
        hit = Q._cache_file(cache_dir, spec_, prompt, Q.MAX_TOKENS).exists()
        with Q._LOCK: dry_log.append((hit, len(prompt)))
        return None, False
    Q.generate = _dry_generate
t0 = time.time()
# few-shot examples come from the dev split only (dev_fewshot_pool raises if a pool persona is in the test split)
pool = Q.dev_fewshot_pool(DATA, BENCH / "qa")
runs = [(c, r) for c in Q.CONDITIONS for r in rates] + [(c, 0.0) for c in Q.FEWSHOT_CONDITIONS]   # few-shot: rate 0 only
for cond, rate in runs:
    if True:
        f = D / f"res_{cond}_{rate}.json"
        if f.exists() and not DRY: continue
        usage = Q.Usage(); t = time.time(); n0 = len(dry_log)
        rs = Q.run_condition(pd, cond, rate, spec, source_dir=src, usage=usage, cache_dir=cache_dir, workers=workers,
                             fewshot_pool=pool if cond in Q.FEWSHOT_CONDITIONS else None)
        if DRY:
            d = dry_log[n0:]
            (S / "dry").mkdir(exist_ok=True)
            (S / "dry" / f"{key.replace('/', '__')}__{cond}.json").write_text(json.dumps(
                {"persona": key, "condition": cond, "n": len(d), "misses": sum(not h for h, _ in d), "chars_miss": sum(c for h, c in d if not h)}))
            continue
        f.write_text(json.dumps({"persona": key, "condition": cond, "rate": rate, "results": [asdict(r) for r in rs],
                                 "usage": asdict(usage), "secs": time.time() - t}))
        print(key, cond, rate, f"F1={Q._mean(r.f1 for r in rs):.3f}", f"{time.time()-t:.0f}s", flush=True)
if DRY: sys.exit(0)
# TQA arm
from experiments.eswc.lib.llm import LLMClient
llm = LLMClient(spec, cache_dir=cache_dir / "tqa")
for rate in (() if SAMPLE else Q.TQA_RATES):   # the sample run does not rerun text-QA
    f = D / f"tqa_{rate}.json"
    if f.exists(): continue
    t = Q.run_tqa(pd, src, rate, llm, Q.TQA_CFG, spec, S / "tqa_work" / key)
    f.write_text(json.dumps({"persona": key, "rate": rate, **t}))
    print(key, "tqa", rate, t["f1"], flush=True)
# background-required stats (as in qa_benchmark.main)
f = D / "bgreq.json"
if not f.exists():
    f.write_text(json.dumps(orig_bgreq(src) if False else Q._background_required(src)))
(D / "done").write_text(str(time.time() - t0))
