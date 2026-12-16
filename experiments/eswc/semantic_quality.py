"""Semantic quality suite over a collection: SHACL, persona cards, LLMP usage, vocabulary closure,
competency questions and unintended OWL-RL entailments, per persona.

CLI: .venv/bin/python -m experiments.eswc.semantic_quality <CID> [--full|--shacl-only]
Results are merged per collection into PAPER/data/semantic_quality.json and PAPER/tables/semantic_quality.tex.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import time
from pathlib import Path

from rdflib import Dataset, Graph

from experiments.eswc.entailment_checks import check_llmp_usage, unintended_entailments
from experiments.eswc.lib.layout import BACKGROUND_GRAPH, collection_dir, load_persona_dataset, persona_dirs  # noqa: F401
from privpkg.namespaces import NAMED_GRAPHS
from experiments.eswc.release import COLLECTIONS, PAPER, REPO

CQ_IDS = [f"cq{i}" for i in range(1, 9)]
LABELS = {
    "shacl": "SHACL shapes", "card": "Persona card shapes", "llmp_usage": "LLMP domain/range, deprecated terms",
    "vocab_closure": "Vocabulary closure (released data)", "cq_executable": "CQ1--CQ8 executable", "cq_nonempty": "CQ1--CQ8 non-empty (coverage)",
    "sameas_collapse": "sameAs collapse",
    "disjoint_type_conflicts": "Disjoint-type conflicts",
}
FULL_CHECKS = list(LABELS)
# Derivation measurements of the public part (not checks: no pass/fail), summed in the `measurements` block.
MEASURE_COUNTS = ("inferred_private_triples", "inferred_withheld_values",
                  "asserted_private_triples", "asserted_private_in_card")
ENTAIL_KEYS = MEASURE_COUNTS + ("per_predicate", "sameas_collapse", "disjoint_type_conflicts")


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _llmp() -> Graph:
    g = Graph()
    g.parse(str(REPO / "ontology" / "external" / "llmp" / "llmp-ontology.ttl"), format="turtle")
    return g


def cq_status(persona, background_ttl: Path | None = None) -> dict[str, str]:
    """CQ1..CQ8 (base queries only) -> "ok" | "empty" | "persona-dependent" | "error: <msg>".
    One path with the coverage report (privpkg.eval.cq_check.run_persona_coverage): "empty" is an
    unexplained empty answer (defect), "persona-dependent" an empty answer whose required data the
    persona lacks. The group background KG is loaded so background-joining CQs (CQ6) can answer."""
    from privpkg.eval.cq_check import DEFECT, NON_EMPTY, run_persona_coverage
    out = {}
    for r in run_persona_coverage(persona, REPO / "queries" / "competency", background_ttl):
        out[r.cq_id] = (f"error: {r.error}"[:200] if r.error else
                        "ok" if r.status == NON_EMPTY else "empty" if r.status == DEFECT
                        else "persona-dependent")
    return out


def _persona(pdir: Path, group_dir: Path, full: bool, ctx: dict) -> dict:
    from privpkg.card import check_card
    from privpkg.eval.shacl import shacl_violations
    observed = Graph()
    observed.parse(str(pdir / "observed_pkg.ttl"), format="turtle")
    # SHACL runs over every named graph of the persona (observed, private, annotations: persona.nq, or the
    # per-graph Turtle files of a released persona), not observed alone: the portrait activity lives in
    # private_truth and its violations went unreported. source_projection.ttl is an attribution sidecar
    # outside the shapes' scope.
    everything = Graph()
    for s, p, o, _ in load_persona_dataset(pdir, background=False).quads((None, None, None, None)):
        everything.add((s, p, o))
    out = {"shacl": shacl_violations(everything), "card": 0 if check_card(pdir / "persona_card.ttl").conforms else 1}
    if not full:
        return out
    out["llmp_usage"] = len(check_llmp_usage(observed, ctx["llmp"]))
    persona = load_persona_dataset(pdir, background=False)   # one read for vocabulary closure and the CQs
    errs, _ = ctx["vocab"].check(REPO, persona)
    out["vocab_closure"] = sum("in the released data but not declared" in e for e in errs)
    bg = group_dir / "background_kg.ttl"
    out["cq"] = cq_status(persona, bg)
    background = Graph()
    if bg.is_file():
        background.parse(str(bg), format="turtle")
    t0 = time.monotonic()
    private_truth = Graph()
    for t in persona.get_context(NAMED_GRAPHS["private_truth"]):
        private_truth.add(t)
    card = Graph()
    card.parse(str(pdir / "persona_card.ttl"), format="turtle")
    ent = unintended_entailments(observed, background, ctx["ontologies"], ctx["private_only"], private_truth, card)
    out["owl_rl_seconds"] = round(time.monotonic() - t0, 1)
    out.update(ent)
    return out


def _cq_count(p: dict, kind: str):
    return sum(v.startswith(kind) for v in p["cq"].values()) if "cq" in p else None


def summarize(personas: dict) -> dict:
    """Per check: personas passing / total and total violations. CQ errors are hard failures; empty CQs
    are coverage gaps, reported separately with the number of personas answering each CQ."""
    checks: dict = {}
    for name in FULL_CHECKS:
        vals = [_cq_count(p, "error" if name == "cq_executable" else "empty") if name.startswith("cq_")
                else p.get(name) for p in personas.values() if name in p or (name.startswith("cq_") and "cq" in p)]
        if not vals:
            continue
        ok = [v for v in vals if v is not None and v >= 0]
        c = {"passing": sum(v == 0 for v in ok), "total": len(ok), "violations": sum(ok)}
        if len(ok) < len(vals):
            c["unavailable"] = len(vals) - len(ok)
        if name == "cq_nonempty":
            c["per_cq_nonempty"] = {q: sum(p["cq"].get(q) == "ok" for p in personas.values() if "cq" in p) for q in CQ_IDS}
        checks[name] = c
    return checks


def summarize_measurements(personas: dict) -> dict:
    """Sum the OWL RL derivation counts over personas, with the per-predicate breakdown. Raises KeyError
    when a persona lacks a key (no silent default)."""
    out: dict = {"personas": len(personas)}
    for k in MEASURE_COUNTS:
        out[k] = sum(p[k] for p in personas.values())
    per: dict[str, int] = {}
    for p in personas.values():
        for pred, n in p["per_predicate"].items():
            per[pred] = per.get(pred, 0) + n
    out["per_predicate"] = dict(sorted(per.items()))
    return out


def run(collection_dir: Path, mode: str = "full") -> dict:
    full = mode == "full"
    ctx: dict = {}
    if full:
        from experiments.eswc.ontologies import ontology_modules
        from privpkg.privacy import PRIVATE_ONLY_PREDICATES
        ctx = {"llmp": _llmp(), "vocab": _script("vocab_closure"), "ontologies": ontology_modules(),
               "private_only": set(PRIVATE_ONLY_PREDICATES)}
    personas = {}
    for variant, group, pdir in persona_dirs(collection_dir):
        personas[f"{variant}/{group}/{pdir.name}"] = _persona(pdir, pdir.parent, full, ctx)
    res = {"mode": mode, "personas_total": len(personas), "checks": summarize(personas), "personas": personas}
    if full:
        res["measurements"] = summarize_measurements(personas)
    return res


def merge(out: Path, cid: str, result: dict) -> dict:
    data = json.loads(out.read_text()) if out.is_file() else {}
    data[cid] = result
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    return data


def _tex_escape(name: str) -> str:
    return name.replace("_", "\\_")


def table_tex(data: dict) -> str:
    """Bare tabular: one row per check, a (passing/total, violations) column pair per collection."""
    cids = sorted(data)
    rows = [r"\begin{tabular}{l" + "rr" * len(cids) + "}", r"\toprule",
            "Check & " + " & ".join(rf"\multicolumn{{2}}{{c}}{{{_tex_escape(c)}}}" for c in cids) + r" \\",
            " & " + " & ".join(["Pass & Viol."] * len(cids)) + r" \\", r"\midrule"]
    for name in FULL_CHECKS:
        if not any(name in data[c].get("checks", {}) for c in cids):
            continue
        cells = []
        for c in cids:
            ch = data[c].get("checks", {}).get(name)
            cells += [f"{ch['passing']}/{ch['total']}", str(ch["violations"])] if ch else ["--", "--"]
        rows.append(LABELS[name] + " & " + " & ".join(cells) + r" \\")
    rows += [r"\bottomrule", r"\end{tabular}", ""]
    return "\n".join(rows)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cid")
    ap.add_argument("--root", type=Path, default=COLLECTIONS, help="directory holding the collection dirs, or an extracted release archive")
    ap.add_argument("--out", type=Path, default=PAPER, help="output base (data/ and tables/ are written below it)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--full", action="store_true")
    g.add_argument("--shacl-only", action="store_true")
    a = ap.parse_args(argv)
    res = run(collection_dir(a.root, a.cid), "full" if a.full else "shacl-only")
    data = merge(a.out / "data" / "semantic_quality.json", a.cid, res)
    tex = a.out / "tables" / "semantic_quality.tex"
    tex.parent.mkdir(parents=True, exist_ok=True)
    tex.write_text(table_tex(data))
    print(json.dumps({"collection": a.cid, "personas": res["personas_total"], "checks": res["checks"], "measurements": res.get("measurements")}, indent=1))


if __name__ == "__main__":
    main()
