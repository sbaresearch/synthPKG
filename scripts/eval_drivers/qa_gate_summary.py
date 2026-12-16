"""Collection-level QA gate counts for scripts/make_paper_numbers.py: $EVAL_DIR/results/qa_gate.json from the
builder's per-persona qa_gate.json files (asked, kept, dropped by reason, templates kept / dropped / total).

    EVAL_DIR=... python scripts/eval_drivers/qa_gate_summary.py [--collection DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from privpkg.generator.qa_benchmark import DROPPED_TEMPLATES, MERGED_INTO, PARAM_OF, all_templates  # noqa: E402

EV = Path(os.environ.get("EVAL_DIR", REPO / "out" / "eval"))
BEHAVIOUR = ("behaviour_why", "behaviour_which", "behaviour_never")


def summarize(collection: Path) -> dict:
    asked = kept = template_drops = both_empty = 0
    dropped_tpls: set[str] = set()
    for f in sorted(collection.glob("*/persona_*/qa_gate.json")):
        s = json.loads(f.read_text())
        asked += s["asked"]
        kept += s["kept"]
        for d in s["dropped"]:
            if d["template_id"] in DROPPED_TEMPLATES:
                template_drops += 1
                dropped_tpls.add(d["template_id"])
            elif d.get("result_kind") == "both_empty":
                both_empty += 1
            else:
                raise SystemExit(f"{f}: unexpected gate drop {d}")   # a disagreement fails the paper numbers
    total = len(all_templates()) - len(MERGED_INTO) + len(PARAM_OF) + len(BEHAVIOUR)   # merged bases are not asked
    return {"asked": asked, "kept": kept, "dropped": asked - kept, "dropped_template": template_drops,
            "both_empty": both_empty, "templates_total": total, "templates_dropped": len(dropped_tpls),
            "templates_kept": total - len(dropped_tpls)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--collection", type=Path, default=REPO / "collections" / "synthpkg-60")
    res = summarize(ap.parse_args().collection)
    (EV / "results").mkdir(parents=True, exist_ok=True)
    (EV / "results" / "qa_gate.json").write_text(json.dumps(res, indent=1) + "\n")
    print(res)
