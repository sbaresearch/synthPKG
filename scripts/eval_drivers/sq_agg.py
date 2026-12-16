"""Aggregate the per-persona sq.py results into $EVAL_DIR/results/semantic_quality.json (semantic_quality.summarize)."""
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from experiments.eswc.semantic_quality import summarize, summarize_measurements  # noqa: E402

EV = Path(os.environ.get("EVAL_DIR", REPO / "out" / "eval"))
data = {}
for f in sorted((EV / "sq").glob("*.json")):
    cid, group, persona = f.stem.split("__")
    data.setdefault(cid, {})[f"{cid}/{group}/{persona}"] = json.loads(f.read_text())
out = {cid: {"mode": "full", "personas_total": len(p), "checks": summarize(p),
           "measurements": summarize_measurements(p), "personas": p} for cid, p in data.items()}
(EV / "results").mkdir(parents=True, exist_ok=True)
from provenance import stamp  # noqa: E402
prov = stamp({})
for v in out.values():
    v["provenance"] = prov
(EV / "results" / "semantic_quality.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
for cid, r in out.items():
    bad = {k: v for k, v in r["checks"].items() if v["violations"] or v["passing"] != v["total"]}
    print(cid, r["personas_total"], "findings:", bad or 0, "measurements:", r["measurements"])
