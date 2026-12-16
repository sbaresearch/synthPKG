"""Parallel resumable semantic_quality run (same _persona/summarize code)."""
import json, sys, time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
S = Path(str(EV / "sq")); S.mkdir(exist_ok=True, parents=True)
_ctx = {}
def one(cid, key):
    import experiments.eswc.semantic_quality as sq
    from experiments.eswc.lib.layout import collection_dir, data_root
    if not _ctx:
        from experiments.eswc.ontologies import ontology_modules
        from privpkg.privacy import PRIVATE_ONLY_PREDICATES
        _ctx.update(llmp=sq._llmp(), vocab=sq._script("vocab_closure"), ontologies=ontology_modules(), private_only=set(PRIVATE_ONLY_PREDICATES))
    p = collection_dir(data_root(REPO / "collections"), cid) / key
    t = time.time()
    r = sq._persona(p, p.parent, True, _ctx)
    r["wall_s"] = round(time.time() - t, 1)
    json.dump(r, open(S / f"{cid}__{key.replace('/', '__')}.json", "w"))
    return cid, key
def run_all(todo, n, runner=None):
    """Run every (cid, key); a failing persona is logged and skipped. Returns the failed 'cid key: error' list."""
    failed = []
    with ProcessPoolExecutor(n) as pool:
        futs = {pool.submit(runner or one, c, k): (c, k) for c, k in todo}
        for f in as_completed(futs):
            try:
                print(f.result(), flush=True)
            except Exception as exc:
                c, k = futs[f]
                failed.append(f"{c} {k}: {type(exc).__name__}: {exc}")
                print("FAILED", failed[-1], file=sys.stderr, flush=True)
    return failed


if __name__ == "__main__":
    n, limit = int(sys.argv[1]), int(sys.argv[2]); cids = sys.argv[3:]
    keys = [k for k in open(str(EV / "keys.txt")).read().split()]
    todo = [(c, k) for c in cids for k in keys if not (S / f"{c}__{k.replace('/', '__')}.json").exists()]
    print("remaining", len(todo), flush=True)
    failed = run_all(todo[:limit], n)
    if failed:
        sys.exit("failed personas:\n" + "\n".join(failed))
