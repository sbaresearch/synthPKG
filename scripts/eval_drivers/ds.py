import json, sys, time
from concurrent.futures import ProcessPoolExecutor, as_completed
import multiprocessing
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(REPO))
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
S = Path(str(EV / "ds")); S.mkdir(exist_ok=True, parents=True)
import experiments.eswc.downstream as D
from experiments.eswc.lib.layout import collection_dir, data_root
DATA = data_root(REPO / "collections")
def one(key):
    t = time.time()
    onto = D.ontologies()
    p = collection_dir(DATA, "synthpkg-60") / key
    _, r = D._one((key, p, onto)); r["wall"] = time.time() - t
    (S / (key.replace("/", "__") + ".json")).write_text(json.dumps(r)); return key
if __name__ == "__main__":
    keys = [k for k in open(str(EV / "keys.txt")).read().split() if not (S / (k.replace("/", "__") + ".json")).exists()]
    print("remaining", len(keys), flush=True)
    with ProcessPoolExecutor(int(sys.argv[1]), mp_context=multiprocessing.get_context("fork")) as ex:
        for f in as_completed([ex.submit(one, k) for k in keys[:int(sys.argv[2])]]): print(f.result(), flush=True)
