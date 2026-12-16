#!/usr/bin/env python3
"""Load several persona datasets into one store with persona-specific graph IRIs.

Every persona uses the same four graph IRIs (https://w3id.org/synthpkg/graph/...), so loading
two N-Quads files into one store would merge their graphs. This renames each graph to
``<graph IRI>/<persona>`` first. Per-persona graph IRIs are planned for v1.1.

Usage: python scripts/combine_personas.py OUT.nq collections/synthpkg-2/AT_student/dataset.nq ...
(the persona name is the parent directory name).
"""
from __future__ import annotations

import sys
from pathlib import Path

from rdflib import Dataset, URIRef

GRAPH_BASE = "https://w3id.org/synthpkg/graph/"


def combine(nquads_files: list[Path]) -> Dataset:
    combined = Dataset()
    for path in nquads_files:
        persona = path.parent.name
        src = Dataset()
        src.parse(str(path), format="nquads")
        for s, p, o, g in src.quads((None, None, None, None)):
            gid = str(g.identifier) if hasattr(g, "identifier") else str(g)
            if not gid.startswith(GRAPH_BASE):
                raise ValueError(f"{path}: unexpected graph {gid}")
            combined.add((s, p, o, URIRef(f"{gid}/{persona}")))
    return combined


if __name__ == "__main__":
    out, *files = sys.argv[1:] or [""]
    if out in ("-h", "--help") or not files:
        print(__doc__)
        sys.exit(0 if out in ("-h", "--help") else 1)
    combine([Path(f) for f in files]).serialize(out, format="nquads")
