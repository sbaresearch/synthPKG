"""Aggregate the per-persona ds.py results into $EVAL_DIR/results/downstream.json (downstream.summarize)."""
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from experiments.eswc.downstream import summarize  # noqa: E402

EV = Path(os.environ.get("EVAL_DIR", REPO / "out" / "eval"))
personas = {f.stem.replace("__", "/"): json.loads(f.read_text()) for f in sorted((EV / "ds").glob("*.json"))}
from provenance import stamp  # noqa: E402
res = {**stamp({}), "personas_total": len(personas), **summarize(personas), "personas": personas}
(EV / "results").mkdir(parents=True, exist_ok=True)
(EV / "results" / "downstream.json").write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
for k, q in res["queries"].items():
    print(k, {m: (v["mean"], v["nonempty"], v["total"]) for m, v in q["reasoning"].items()},
          q.get("direct_class_baseline", {}).get("mean"))
