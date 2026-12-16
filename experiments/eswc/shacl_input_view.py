"""SHACL on the task input view (observed + background) and on the full dataset, per collection.

CLI: python -m experiments.eswc.shacl_input_view <CID> [<CID> ...] [--root DIR] [--out FILE] [--inference none|rdfs]

One persona at a time. Results are merged per collection into FILE (default out/eval-r3/results/shacl_input_view.json).
See privpkg/eval/shacl_views.py for the views and the shapes excluded from the input view.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from experiments.eswc.lib.layout import collection_dir, data_root, load_persona_dataset, persona_dirs
from experiments.eswc.release import COLLECTIONS, REPO
from privpkg.eval import shacl_views as sv

DEFAULT_OUT = REPO / "out" / "eval-r3" / "results" / "shacl_input_view.json"


def run(collection: Path, inference: str = "none") -> dict:
    per, leaked = {}, {}
    for _, group, pdir in persona_dirs(collection):
        ds = load_persona_dataset(pdir)            # four graphs: the group's background KG is added
        pid = f"{group}/{pdir.name}"
        per[pid] = sv.validate_persona(ds, inference)
        for k, v in sv.excluded_focus_in_input_view(ds).items():
            leaked[k] = leaked.get(k, 0) + v
    if not per:
        raise SystemExit(f"no personas under {collection}")
    res = sv.aggregate(per, inference)
    res["input_view"]["excluded_shapes_with_input_focus_nodes"] = leaked
    res["personas"] = {pid: {v: {"conforms": r["conforms"], "violations": r["violations"]} for v, r in p.items()}
                       for pid, p in per.items()}
    return res


def merge(out: Path, cid: str, result: dict) -> dict:
    data = json.loads(out.read_text()) if out.is_file() else {}
    data[cid] = result
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    return data


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cid", nargs="+")
    ap.add_argument("--root", type=Path, default=data_root(COLLECTIONS))
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--inference", choices=("none", "rdfs"), default="none")
    a = ap.parse_args(argv)
    for cid in a.cid:
        res = run(collection_dir(a.root, cid), a.inference)
        merge(a.out, cid, res)
        print(cid, {v: (res[v]["conforms"], res[v]["violations"]) for v in sv.GRAPH_SCOPE})


if __name__ == "__main__":
    main()
