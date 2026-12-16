#!/usr/bin/env python3
"""Count triples per semantic domain in an observed_pkg Turtle file.

Used to produce the domain breakdown table for paper Section 5.1.

Usage:
    .venv/bin/python scripts/count_domain_triples.py PATH_TO_OBSERVED_PKG.ttl [--per-persona N]

Examples:
    # Single-persona file (from per-persona dirs)
    .venv/bin/python scripts/count_domain_triples.py datasets/sample_10/persona_001/observed_pkg.ttl

    # Combined file — divide by N personas
    .venv/bin/python scripts/count_domain_triples.py datasets/sample_10/observed_pkg.ttl --per-persona 10
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from privpkg.provenance import ALL_LABELS, SIDECAR_NAME, Provenance  # noqa: E402


def count_domains(ttl_path: Path) -> dict[str, int]:
    from rdflib import Graph
    g = Graph()
    g.parse(str(ttl_path), format="turtle")
    sidecar = ttl_path.parent / SIDECAR_NAME
    prov = Provenance.load(sidecar)
    if not prov.available:
        sys.exit(f"Error: {sidecar} not found; regenerate with synthpkg 0.4.1 or later.")
    counts: dict[str, int] = defaultdict(int)
    for s, p, o in g:
        domain = prov.attribute(s, p)
        counts[domain] += 1
    return dict(counts)


def print_table(counts: dict[str, int], per_persona: int = 1) -> None:
    total = sum(counts.values())
    per_p_total = total // per_persona

    print(f"\n{'Domain':<20} {'Triples':>8}  {'Per persona':>12}  {'%':>6}")
    print("-" * 55)
    for d in ALL_LABELS:
        n = counts.get(d, 0)
        per_p = n // per_persona
        pct   = n / total * 100 if total else 0
        print(f"{d:<20} {n:>8,}  {per_p:>12,}  {pct:>5.1f}%")
    print("-" * 55)
    print(f"{'TOTAL':<20} {total:>8,}  {per_p_total:>12,}  100.0%")
    print()
    print("Paste into paper Section 5.1:")
    print()
    print("| Domain | Triples (1 persona) |")
    print("|---|---|")
    for d in ALL_LABELS:
        n = counts.get(d, 0)
        per_p = n // per_persona
        if per_p > 0:
            print(f"| {d} | ~{per_p:,} |")
    print(f"| **Total** | **~{per_p_total:,}** |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ttl_file", type=Path,
                        help="Path to observed_pkg.ttl (single persona or combined)")
    parser.add_argument("--per-persona", type=int, default=1, metavar="N",
                        help="Divide counts by N to get per-persona numbers (default: 1)")
    args = parser.parse_args()

    if not args.ttl_file.exists():
        print(f"Error: {args.ttl_file} not found", file=sys.stderr)
        sys.exit(1)

    print(f"Parsing {args.ttl_file} ...")
    counts = count_domains(args.ttl_file)
    print_table(counts, per_persona=args.per_persona)


if __name__ == "__main__":
    main()
