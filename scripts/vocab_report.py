#!/usr/bin/env python3
"""Vocabulary usage reporter for the released N-Quads dataset (paper Section 4.3).

The paper claims nine vocabularies. For each of them, per named graph and
dataset-wide, this script counts the distinct classes actually used (distinct
IRI objects of rdf:type that start with the namespace) and the distinct
properties actually used (distinct predicates that start with the namespace).
Rows are emitted explicitly even when both counts are zero, so the paper's
claims can be checked honestly (PROV-O, OWL-Time, and the PKG Vocabulary may
well be zero in the released sample).

Any namespace that occurs in the data but is not in the nine (e.g. sioc, rdf,
rdfs, xsd, owl) is appended as an extra row marked in_paper_list=false.
Namespaces of such IRIs are derived by splitting at the last '#' or '/'.

Outputs:
  <out-dir>/vocabulary_usage.csv   per-namespace x per-graph (+ ALL) counts
  <out-dir>/vocabulary_terms.txt   dataset-wide distinct class/property IRIs

Usage:
    .venv/bin/python scripts/vocab_report.py \
        [--dataset examples/dataset.nq] [--out-dir results/paper]
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

from rdflib import ConjunctiveGraph, URIRef
from rdflib.namespace import RDF

# The vocabularies claimed in Section 4.3, in paper order, with the exact
# namespace IRI and the version of the specification the data targets.
# DPV: the data uses the base (unversioned) DPV IRI with '#', exactly as
# declared in privpkg/namespaces.py; the terms used are DPV 2.0 terms.
# PKG Vocabulary v0.1.0 defines statement-level access rights with
# rdfs:domain rdf:Statement (reification), which does not map onto
# SynthPKG's named-graph-level observable/withheld split - reported 0/0 by
# decision (see docs/vocabulary_rationale.md), kept for the explicit zero.
# sioc is emitted by the data (sioc:Thread) and is part of the reported set.
PAPER_NAMESPACES: list[tuple[str, str, str]] = [
    ("fhir",    "http://hl7.org/fhir/",             "FHIR R4 (RDF), HL7 2019"),
    ("schema",  "https://schema.org/",              "schema.org (unversioned https form)"),
    ("sosa",    "http://www.w3.org/ns/sosa/",       "SOSA/SSN, W3C REC 2017-10-19"),
    ("time",    "http://www.w3.org/2006/time#",     "OWL-Time, W3C REC 2017-10-19"),
    ("prov",    "http://www.w3.org/ns/prov#",       "PROV-O, W3C REC 2013-04-30"),
    ("foaf",    "http://xmlns.com/foaf/0.1/",       "FOAF 0.99, 2014-01-14"),
    ("dpv",     "https://w3id.org/dpv#",            "DPV 2.0 (W3C DPVCG 2024), unversioned IRI"),
    ("sioc",    "http://rdfs.org/sioc/ns#",         "SIOC Core, 2018-02-26 (ns 1.36)"),
    ("pkg",     "http://w3id.org/pkg/",             "PKG Vocabulary 0.1.0 (not adopted, see rationale)"),
    ("synthpkg", "https://w3id.org/synthpkg/",  "synthpkg 0.1.0 (this repository)"),
    ("pkgc",    "https://w3id.org/synthpkg/config/",
     "synthpkg instantiation vocabulary (this repository)"),
]

# Friendly prefixes for common namespaces that may appear outside the nine.
KNOWN_EXTRA_PREFIXES = {
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#": "rdf",
    "http://www.w3.org/2000/01/rdf-schema#":       "rdfs",
    "http://www.w3.org/2001/XMLSchema#":           "xsd",
    "http://www.w3.org/2002/07/owl#":              "owl",
    "http://rdfs.org/sioc/ns#":                    "sioc",
    "http://rdfs.org/sioc/types#":                 "sioct",
    "http://www.w3.org/2004/02/skos/core#":        "skos",
    "http://purl.org/dc/terms/":                   "dcterms",
}

GRAPH_BASE = "https://w3id.org/synthpkg/graph/"


def derive_namespace(iri: str) -> str:
    """Namespace of an IRI: everything up to and including the last '#' or '/'."""
    for sep in ("#", "/"):
        idx = iri.rfind(sep)
        if idx != -1:
            return iri[: idx + 1]
    return iri


def assign_namespace(iri: str) -> str:
    """Paper namespace the IRI belongs to, else the derived one.

    Longest prefix wins. The instantiation vocabulary lives *under* the core
    namespace (`…/synthpkg/config/`), so a plain first-match scan
    counted every pkgc: term as a core synthpkg: term and overstated the
    custom core vocabulary by the whole config module.
    """
    best = ""
    for _, ns, _v in PAPER_NAMESPACES:
        if iri.startswith(ns) and len(ns) > len(best):
            best = ns
    return best or derive_namespace(iri)


def graph_label(graph_iri: str) -> str:
    """Short label for a named graph (local name under the benchmark base)."""
    if graph_iri.startswith(GRAPH_BASE):
        return graph_iri[len(GRAPH_BASE):]
    return graph_iri


def collect_usage(cg: ConjunctiveGraph):
    """Per-graph and dataset-wide term usage keyed by namespace IRI.

    Returns (graph_labels, per_graph, overall) where per_graph maps
    graph_label -> ns -> {"classes": set[str], "properties": set[str]}
    and overall has the same inner shape, dataset-wide.
    """
    def bucket():
        return defaultdict(lambda: {"classes": set(), "properties": set()})

    per_graph: dict[str, dict] = {}
    overall = bucket()

    contexts = sorted(
        (ctx for ctx in cg.contexts()),
        key=lambda ctx: str(ctx.identifier),
    )
    for ctx in contexts:
        label = graph_label(str(ctx.identifier))
        usage = bucket()
        for _s, p, o in ctx:
            if isinstance(p, URIRef):
                pi = str(p)
                ns = assign_namespace(pi)
                usage[ns]["properties"].add(pi)
                overall[ns]["properties"].add(pi)
            if p == RDF.type and isinstance(o, URIRef):
                ci = str(o)
                ns = assign_namespace(ci)
                usage[ns]["classes"].add(ci)
                overall[ns]["classes"].add(ci)
        per_graph[label] = usage

    return sorted(per_graph), per_graph, overall


def run(dataset: Path, out_dir: Path) -> int:
    if not dataset.exists():
        print(f"error: {dataset} not found", file=sys.stderr)
        return 1

    cg = ConjunctiveGraph()
    cg.parse(str(dataset), format="nquads")
    graph_labels, per_graph, overall = collect_usage(cg)

    paper_iris = [ns for _, ns, _v in PAPER_NAMESPACES]
    version_of = {ns: v for _, ns, v in PAPER_NAMESPACES}
    extra_iris = sorted(ns for ns in overall if ns not in paper_iris)

    def prefix_for(ns: str) -> str:
        for pfx, iri, _v in PAPER_NAMESPACES:
            if iri == ns:
                return pfx
        return KNOWN_EXTRA_PREFIXES.get(ns, "?")

    # ── CSV: namespace x (each graph + ALL), zeros explicit ──────────────
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "vocabulary_usage.csv"
    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["namespace_prefix", "namespace_iri", "version",
                    "in_paper_list", "graph", "n_classes", "n_properties"])
        for ns, in_paper in ([(n, True) for n in paper_iris]
                             + [(n, False) for n in extra_iris]):
            pfx = prefix_for(ns)
            for g in graph_labels:
                u = per_graph[g].get(ns, {"classes": set(), "properties": set()})
                w.writerow([pfx, ns, version_of.get(ns, "n/a"),
                            str(in_paper).lower(), g,
                            len(u["classes"]), len(u["properties"])])
            u = overall.get(ns, {"classes": set(), "properties": set()})
            w.writerow([pfx, ns, version_of.get(ns, "n/a"),
                        str(in_paper).lower(), "ALL",
                        len(u["classes"]), len(u["properties"])])

    # ── Terms: dataset-wide distinct class/property IRIs per namespace ───
    terms_path = out_dir / "vocabulary_terms.txt"
    lines = [f"Vocabulary terms used in {dataset} (dataset-wide, distinct IRIs)",
             ""]
    for ns, in_paper in ([(n, True) for n in paper_iris]
                         + [(n, False) for n in extra_iris]):
        u = overall.get(ns, {"classes": set(), "properties": set()})
        tag = "paper" if in_paper else "NOT in paper list"
        lines.append("=" * 72)
        lines.append(f"{prefix_for(ns)}: {ns}  [{tag}]")
        lines.append(f"-- classes ({len(u['classes'])}) --")
        lines.extend(f"  {c}" for c in sorted(u["classes"]))
        lines.append(f"-- properties ({len(u['properties'])}) --")
        lines.extend(f"  {p}" for p in sorted(u["properties"]))
        lines.append("")
    terms_path.write_text("\n".join(lines))

    # ── Compact stdout summary (dataset-wide) ────────────────────────────
    print(f"Dataset: {dataset} — graphs: {', '.join(graph_labels)}")
    print(f"{'prefix':<9} {'in_paper':<9} {'classes':>8} {'properties':>11}  namespace")
    for ns, in_paper in ([(n, True) for n in paper_iris]
                         + [(n, False) for n in extra_iris]):
        u = overall.get(ns, {"classes": set(), "properties": set()})
        print(f"{prefix_for(ns):<9} {str(in_paper).lower():<9} "
              f"{len(u['classes']):>8} {len(u['properties']):>11}  {ns}")
    print(f"\nWrote {csv_path} and {terms_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", type=Path, default=Path("examples/dataset.nq"))
    ap.add_argument("--out-dir", type=Path, default=Path("results/paper"))
    args = ap.parse_args(argv)
    return run(args.dataset, args.out_dir)


if __name__ == "__main__":
    raise SystemExit(main())
