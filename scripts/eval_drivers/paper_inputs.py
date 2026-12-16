"""Collection-level inputs of scripts/make_paper_numbers.py, computed from the built collections:
stats.json, language_tags.json, vocab_counts.json, core_manifest.json, audits.json and timings.json in $EVAL_DIR/results.

    EVAL_DIR=... python scripts/eval_drivers/paper_inputs.py [--llm-run JSON]

Rebuild wall times run from each collection's manifest ``started`` to the end of its coherence audit.
The Core rebuild replays the narrative cache, so the writer-LLM time comes from the last full LLM run of
Core, given as ``--llm-run`` ({"wall_s", "personas", "jobs", "source"}); the semantic-check time per persona
is the mean single-process ``wall_s`` of the sq.py results (``--checks-single`` lists the keys run alone).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import statistics
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
from experiments.eswc.describe import collection_stats  # noqa: E402
from lang_tags_report import tag_counts  # noqa: E402
from vocab_table import PREFIXES, used_terms  # noqa: E402

EV = Path(os.environ.get("EVAL_DIR", REPO / "out" / "eval"))
COLLECTIONS = ("synthpkg-60", "synthpkg-60-alias", "synthpkg-2")


def _t(s: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(s)


def rebuild_wall(cdir: Path) -> dict:
    """Build wall time: the manifest's ``started`` to the end of the coherence audit that closes the build
    (the audit report's modification time; the manifest itself is rewritten by reproduce --write-reference)."""
    m = json.loads((cdir / "manifest.json").read_text())
    audit = cdir / "coherence_audit.json"
    end = datetime.datetime.fromtimestamp(audit.stat().st_mtime, datetime.timezone.utc)
    built = [_t(g["built_at"]) for g in m["groups"].values() if "built_at" in g]   # absent since the 1.0 manifests
    if built and end < max(built):
        raise SystemExit(f"{audit} is older than the build in {cdir}/manifest.json")
    return {"wall_s": round((end - _t(m["started"])).total_seconds(), 1), "personas": m["succeeded"],
            "source": f"{cdir.name}: manifest started {m['started']} .. coherence audit written {end.isoformat()}"}


def audit_counts(root: Path) -> dict:
    """Violations of the coherence audit (which includes the consistency audit) per collection."""
    out = {}
    for cid in COLLECTIONS:
        r = json.loads((root / cid / "coherence_audit.json").read_text())
        out[cid] = {"personas": r["personas"], "violations": len(r["violations"])}
    return out


def declared_privpkg() -> dict:
    from rdflib import OWL, RDF, RDFS, Graph
    g = Graph().parse(str(REPO / "ontology" / "synthpkg.ttl"))
    ns = "https://w3id.org/synthpkg/"
    cls = {s for t in (OWL.Class, RDFS.Class) for s in g.subjects(RDF.type, t) if str(s).startswith(ns)}
    props = {s for t in (OWL.ObjectProperty, OWL.DatatypeProperty) for s in g.subjects(RDF.type, t)
             if str(s).startswith(ns)}
    return {"classes": len(cls), "properties": len(props)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--collections", type=Path, default=REPO / "collections")
    ap.add_argument("--llm-run", type=Path, required=True, help="JSON of the last full Core LLM run")
    ap.add_argument("--checks-single", type=Path, required=True,
                    help="dir of sq.py results run single-process (<cid>__<group>__<persona>.json)")
    a = ap.parse_args()
    out = EV / "results"; out.mkdir(parents=True, exist_ok=True)
    root = a.collections

    stats = {cid: collection_stats(root / cid) for cid in COLLECTIONS}
    from provenance import stamp  # scripts/eval_drivers is on sys.path when run as a script
    prov = stamp({})
    (out / "provenance.json").write_text(json.dumps(prov, indent=1) + "\n")
    (out / "stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")

    lang = {}
    for cid in COLLECTIONS:
        total, personas, other = tag_counts(root, cid)
        tags = {t: n for t, n in total.items() if t}
        lang[cid] = {"personas": personas, "tags": tags, "personas_with_other_tags": len(other),
                     "other_tag_literals": sum(n for t, n in tags.items() if t != "en")}
    (out / "language_tags.json").write_text(json.dumps(lang, indent=1) + "\n")

    personas, classes, props = used_terms(root, "synthpkg-60")
    observed = {PREFIXES.get(ns, ns): {"classes": len(classes[ns]), "properties": len(props[ns])}
                for ns in sorted(set(classes) | set(props), key=lambda n: PREFIXES.get(n, "~" + n))}
    (out / "vocab_counts.json").write_text(json.dumps(
        {"files": personas, "observed": observed, "privpkg_declared": declared_privpkg()}, indent=1) + "\n")

    shutil.copy(root / "synthpkg-60" / "manifest.json", out / "core_manifest.json")
    (out / "audits.json").write_text(json.dumps(audit_counts(root), indent=1) + "\n")

    single = {}
    for f in sorted(a.checks_single.glob("*.json")):
        single.setdefault(f.name.split("__")[0], []).append(json.loads(f.read_text())["wall_s"])
    timings = {"core_llm": json.loads(a.llm_run.read_text()),
               "core_rebuild": rebuild_wall(root / "synthpkg-60"), "alias_rebuild": rebuild_wall(root / "synthpkg-60-alias"),
               "mini_rebuild": rebuild_wall(root / "synthpkg-2"),
               "checks_s_per_persona": {cid: round(statistics.fmean(v), 1) for cid, v in single.items()}
               | {"note": "single-process semantic_quality suite, mean over "
                          + ", ".join(f"{len(v)} {cid}" for cid, v in single.items()) + " personas"}}
    (out / "timings.json").write_text(json.dumps(timings, indent=1) + "\n")
    print(json.dumps(timings, indent=1))


if __name__ == "__main__":
    main()
