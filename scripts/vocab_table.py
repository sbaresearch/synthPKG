#!/usr/bin/env python3
"""Vocabulary table of the paper: distinct classes and properties used per vocabulary.

Over the ``observed_pkg`` graphs of all personas of a collection, counts per namespace the distinct
classes (objects of rdf:type) and the distinct properties (predicates). Namespaces are assigned with
``scripts/vocab_report.py``; ``synthpkg:`` and ``pkgc:`` are reported separately.

Usage:
    python scripts/vocab_table.py DATA_ROOT [--collection synthpkg-60]

DATA_ROOT is a builder collections root (``collections/``) or an extracted release archive.
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

from rdflib import URIRef
from rdflib.namespace import RDF

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiments.eswc.lib.layout import collection_dir, load_persona_dataset, persona_dirs  # noqa: E402
from privpkg.namespaces import BIO, LLMP, NAMED_GRAPHS, REL  # noqa: E402
import vocab_report as VR  # noqa: E402

PREFIXES = {ns: p for p, ns, _ in VR.PAPER_NAMESPACES} | VR.KNOWN_EXTRA_PREFIXES | {
    str(LLMP): "llmp", str(BIO): "bio", str(REL): "rel"}


def used_terms(root: Path, collection: str = "synthpkg-60") -> tuple[int, dict[str, set], dict[str, set]]:
    """(personas, namespace -> distinct classes, namespace -> distinct properties) of the observed graphs."""
    classes, props = defaultdict(set), defaultdict(set)
    personas = 0
    for _variant, _group, pdir in persona_dirs(collection_dir(root, collection)):
        g = load_persona_dataset(pdir, background=False).graph(NAMED_GRAPHS["observed_pkg"])
        personas += 1
        for s, p, o in g:
            props[VR.assign_namespace(str(p))].add(str(p))
            if p == RDF.type and isinstance(o, URIRef):
                classes[VR.assign_namespace(str(o))].add(str(o))
    return personas, classes, props


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path)
    ap.add_argument("--collection", default="synthpkg-60")
    args = ap.parse_args()

    personas, classes, props = used_terms(args.root, args.collection)
    print(f"observed graphs of {personas} personas")
    print(f"{'vocabulary':<10} {'classes':>8} {'properties':>11}  namespace")
    for ns in sorted(set(classes) | set(props), key=lambda n: (PREFIXES.get(n, "~" + n))):
        print(f"{PREFIXES.get(ns, '?'):<10} {len(classes[ns]):>8} {len(props[ns]):>11}  {ns}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
