"""Run the eight consumer competency queries (queries/competency-v2/) on SynthPKG-60.

Applicability is decided from the persona's private_truth / persona card only (rules in
ontology/competency_questions.md); a query counts as non-empty when it returns at least one row.

    python scripts/cq_applicability.py data/synthpkg-60-v1.0/dataset/synthpkg-60 [--out out/eval/cq_v2.json]
"""
import argparse
import json
import sys
from pathlib import Path

from rdflib import Dataset, Graph, URIRef

REPO = Path(__file__).resolve().parent.parent
G = "https://w3id.org/synthpkg/graph/"
PRE = ("PREFIX synthpkg: <https://w3id.org/synthpkg/> PREFIX llmp: <https://w3id.org/llm-persona#> "
       "PREFIX graph: <https://w3id.org/synthpkg/graph/> ")
# Applicability: (graph file, ASK pattern over ?persona); None = always applicable.
RULES = {
    "cq1": ("private_truth", "?persona synthpkg:workMode ?x"),
    "cq2": None,
    "cq3": ("persona_card", "{ ?persona llmp:hasInterest ?x } UNION { ?persona llmp:hasPreference ?x }"),
    "cq4": None,
    "cq5": ("persona_card", "?persona llmp:hasHomeLocation ?x"),
    "cq6": ("private_truth", "?persona synthpkg:hasSalaryIncome ?x"),
    "cq7": ("private_truth", "?persona synthpkg:hasCondition ?c . ?c synthpkg:treatedBy ?x"),
    "cq8": ("private_truth", "?persona synthpkg:weightKg ?x"),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path, help="dataset/synthpkg-60 directory of the archive")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    queries = {k: (REPO / "queries/competency-v2" / f"{k}.rq").read_text() for k in RULES}
    background = Graph().parse(str(REPO / "ontology/background_kg.ttl"))
    keys = sorted(str(p.parent.relative_to(a.root)) for p in a.root.glob("*/persona_*/observed_pkg.ttl"))
    if not keys:
        sys.exit(f"no personas under {a.root}")
    res = {k: {"applicable": 0, "nonempty": 0} for k in RULES}
    for key in keys:
        ds = Dataset()
        for name in ("observed_pkg", "private_truth", "persona_card"):
            ds.graph(URIRef(G + name)).parse(str(a.root / key / f"{name}.ttl"))
        for t in background:
            ds.graph(URIRef(G + "background_kg")).add(t)
        persona = URIRef("https://w3id.org/synthpkg/data/" + key)
        for cq, rule in RULES.items():
            if rule is not None:
                gname, pattern = rule
                ask = f"{PRE} ASK {{ GRAPH graph:{gname} {{ {pattern} }} }}"
                if not ds.query(ask, initBindings={"persona": persona}).askAnswer:
                    continue
            res[cq]["applicable"] += 1
            if len(ds.query(queries[cq], initBindings={"persona": persona})):
                res[cq]["nonempty"] += 1
    total = {"personas": len(keys), "applicable": sum(v["applicable"] for v in res.values()),
             "nonempty": sum(v["nonempty"] for v in res.values())}
    out = {"total": total, "per_cq": res}
    print(json.dumps(out, indent=1))
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
