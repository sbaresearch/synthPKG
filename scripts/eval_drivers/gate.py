"""Parallel, resumable QA gold gate (same code as release.export_benchmark verify=True) for all core personas."""
import json, sys, time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
S = Path(str(EV / "gate")); S.mkdir(exist_ok=True, parents=True)

def one(key):
    from experiments.eswc.qa_gold_check import export_persona
    from experiments.eswc.lib.layout import collection_dir, data_root, load_persona_dataset
    p = collection_dir(data_root(REPO / "collections"), "synthpkg-60") / key
    t = time.time()
    ds = load_persona_dataset(p)
    kept, ann, summ = export_persona(ds)
    f = S / key.replace("/", "__")
    ann.serialize(str(f) + ".ttl", format="turtle")
    summ["secs"] = time.time() - t
    json.dump({"kept": kept, "summary": summ}, open(str(f) + ".json", "w"))
    return key

if __name__ == "__main__":
    n = int(sys.argv[1]); limit = int(sys.argv[2])
    keys = [k for k in open(str(EV / "keys.txt")).read().split() if not (S / (k.replace("/", "__") + ".json")).exists()]
    print("remaining", len(keys), flush=True)
    with ProcessPoolExecutor(n) as pool:
        for f in as_completed([pool.submit(one, k) for k in keys[:limit]]):
            print(f.result(), flush=True)
