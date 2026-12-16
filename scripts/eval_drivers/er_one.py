"""One persona of the ER benchmark (all resolvers x ctx x rates), LLM completions disk-cached (resume).
ER_HARD=1: the harder ER setting (er_hard_cases), results in <EVAL_DIR>/er_hard/ (same LLM cache).
ER_HARD=1 ER_MASK=1: the harder setting with masked neighbour labels, results in <EVAL_DIR>/er_hard_mask/.
ER_DRY=1: no LLM call, no result file; counts prompts and cache misses into <EVAL_DIR>/er/dry/<key>.json."""
import json, os, sys, time, hashlib
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
HARD = os.environ.get("ER_HARD") == "1"
MASK = os.environ.get("ER_MASK") == "1"
DRY = os.environ.get("ER_DRY") == "1"
if MASK and not HARD: sys.exit("ER_MASK=1 requires ER_HARD=1 (the masked setting is built on the harder one)")
S = Path(str(EV / "er")); (S / "cache").mkdir(parents=True, exist_ok=True)
OUT = Path(str(EV / ("er_hard_mask" if MASK else "er_hard" if HARD else "er"))); OUT.mkdir(parents=True, exist_ok=True)
os.environ["SYNTHPKG_USAGE_LOG"] = "/dev/null"
from dotenv import load_dotenv
load_dotenv(REPO / ".env")
import experiments.eswc.er_resolvers as R
import experiments.eswc.er_benchmark as E
from experiments.eswc.lib.layout import collection_dir, data_root
from experiments.eswc.variants import RATES
real = R.complete
misses = []
def cached(spec, prompt, max_tokens, **kw):
    p = S / "cache" / (hashlib.sha256(prompt.encode()).hexdigest() + ".json")
    if p.exists():
        d = json.load(open(p)); return R.Completion(d["text"], d["i"], d["o"], d["m"], d.get("f"), {})
    if DRY:
        misses.append(len(prompt)); return R.Completion('{"clusters": []}', 0, 0, "dry", None, {})
    t = time.time()
    c = real(spec, prompt, max_tokens, **kw)
    if R.parse_clusters(c.text) is not None:
        json.dump({"text": c.text, "i": c.input_tokens, "o": c.output_tokens, "m": c.model, "f": c.finish_reason, "secs": time.time() - t}, open(p, "w"))
    return c
R.complete = cached
key = sys.argv[1]
out = OUT / (key.replace("/", "__") + ".json")
if out.exists() and not DRY: sys.exit(0)
pd = collection_dir(data_root(REPO / "collections"), "synthpkg-60-alias") / key
llm = R.LLMResolver()
t = time.time()
res = E.run([pd], {pd: E.persona_seed(pd)}, R.make_resolvers(llm), list(RATES), hard=HARD, mask=MASK)
if DRY:
    D = EV / "er" / "dry"; D.mkdir(exist_ok=True)
    name = ("mask_" if MASK else "hard_" if HARD else "std_") + key.replace("/", "__") + ".json"
    json.dump({"prompts": llm.calls, "misses": len(misses), "miss_chars": misses}, open(D / name, "w")); print(key, llm.calls, len(misses)); sys.exit(0)
res["llm"] = {"calls": llm.calls, "parse_failures": llm.parse_failures, "errors": llm.llm_errors, "retries": llm.retries, "in": llm.tokens_in, "out": llm.tokens_out, "secs": time.time() - t}
json.dump(res, open(out, "w"))
print(key, res["llm"])
