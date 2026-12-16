#!/usr/bin/env python3
"""Turn ontology/calibration.ttl into the table a reviewer asks for.

One row per parameter group: where it lives in the configuration, what fixes
its values, and which sources. The summary line is the number the paper should
state -- how much of the configuration is calibrated against a cited source,
how much is a design choice, and how much is neither.

Usage:
    .venv/bin/python scripts/calibration_report.py [--out-dir results/paper]
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

from rdflib import Graph, Namespace, RDF
from rdflib.namespace import DCTERMS, RDFS

REPO = Path(__file__).resolve().parent.parent
PKGC = Namespace("https://w3id.org/synthpkg/config/")
REGISTER = REPO / "ontology" / "calibration.ttl"

STATUS_ORDER = ["calibrated", "derived", "design-choice", "unverified"]


def rows(g: Graph) -> list[dict]:
    out = []
    for group in g.subjects(RDF.type, PKGC.ParameterGroup):
        status = next((str(s) for s in g.objects(group, PKGC.calibrationStatus)), "")
        sources = sorted(str(next(g.objects(s, RDFS.label), s))
                         for s in g.objects(group, PKGC.calibratedBy))
        out.append({
            "parameter_path": ", ".join(sorted(str(p) for p in
                                               g.objects(group, PKGC.parameterPath))),
            "label": str(next(g.objects(group, RDFS.label), "")),
            "status": status,
            "n_sources": len(sources),
            "sources": "; ".join(sources),
            "note": str(next(g.objects(group, RDFS.comment), "")),
        })
    return sorted(out, key=lambda r: (STATUS_ORDER.index(r["status"])
                                      if r["status"] in STATUS_ORDER else 9,
                                      r["parameter_path"]))


def sources_rows(g: Graph) -> list[dict]:
    out = []
    for src in g.subjects(RDF.type, PKGC.CalibrationSource):
        used_by = sum(1 for _ in g.subjects(PKGC.calibratedBy, src))
        out.append({
            "source": str(src).rsplit("/", 1)[-1],
            "label": str(next(g.objects(src, RDFS.label), "")),
            "citation": str(next(g.objects(src, DCTERMS.bibliographicCitation), "")),
            "identifier": str(next(g.objects(src, RDFS.seeAlso), "")),
            "issued": str(next(g.objects(src, DCTERMS.issued), "")),
            "groups_using_it": used_by,
        })
    return sorted(out, key=lambda r: r["source"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    g = Graph()
    g.parse(str(REGISTER), format="turtle")
    group_rows = rows(g)
    src_rows = sources_rows(g)
    counts = Counter(r["status"] for r in group_rows)

    total = len(group_rows)
    print(f"{total} parameter groups, {len(src_rows)} sources")
    for status in STATUS_ORDER:
        n = counts.get(status, 0)
        print(f"  {status:14s} {n:3d}  ({n / total:.0%})")
    unverified = [r["parameter_path"] for r in group_rows if r["status"] == "unverified"]
    if unverified:
        print("\nno source recorded (state this in the limitations section):")
        for path in unverified:
            print(f"  {path}")
    unused = [r["source"] for r in src_rows if r["groups_using_it"] == 0]
    if unused:
        print(f"\nsources cited by no group: {unused}")

    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        with open(args.out_dir / "calibration_register.csv", "w", newline="",
                  encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(group_rows[0]))
            w.writeheader()
            w.writerows(group_rows)
        with open(args.out_dir / "calibration_sources.csv", "w", newline="",
                  encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(src_rows[0]))
            w.writeheader()
            w.writerows(src_rows)
        print(f"\nWrote {args.out_dir}/calibration_register.csv and "
              f"{args.out_dir}/calibration_sources.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
