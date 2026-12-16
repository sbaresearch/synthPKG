#!/usr/bin/env python3
"""Language tags of the literals of a collection (paper row "Language tags other than English").

Counts the literals of every persona (all named graphs) and of each group's background graph, by
language tag, and lists the personas that carry a tag other than ``en``.

Usage:
    python scripts/lang_tags_report.py DATA_ROOT [--collection synthpkg-60]

DATA_ROOT is a builder collections root (``collections/``) or an extracted release archive.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from rdflib import Graph, Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from experiments.eswc.lib.layout import collection_dir, load_persona_dataset, persona_dirs  # noqa: E402


def count_tags(graph) -> Counter:
    """Counter of language tag -> literals; untagged literals are counted under ``''``."""
    return Counter((o.language or "") for o in graph.objects() if isinstance(o, Literal))


def tag_counts(root: Path, collection: str = "synthpkg-60") -> tuple[Counter, int, list[str]]:
    """(language tag -> literals over all graphs and the background graphs, personas, personas with a tag
    other than en)."""
    total, personas, other, groups = Counter(), 0, [], set()
    for _variant, group, pdir in persona_dirs(collection_dir(root, collection)):
        ds = load_persona_dataset(pdir, background=False)
        tags = Counter()
        for g in ds.graphs():
            tags += count_tags(g)
        total += tags
        personas += 1
        if set(tags) - {"", "en"}:
            other.append(f"{group}/{pdir.name}")
        bg = pdir.parent / "background_kg.ttl"
        if bg.is_file() and bg not in groups:
            groups.add(bg)
            total += count_tags(Graph().parse(str(bg), format="turtle"))
    return total, personas, other


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path)
    ap.add_argument("--collection", default="synthpkg-60")
    args = ap.parse_args()

    total, personas, other = tag_counts(args.root, args.collection)
    print(f"personas: {personas}; literals: {sum(total.values())}")
    for tag, n in sorted(total.items(), key=lambda kv: -kv[1]):
        print(f"  {tag or '(untagged)'}: {n}")
    tagged = {t: n for t, n in total.items() if t}
    print(f"tagged literals: {sum(tagged.values())}; tags: {sorted(tagged)}")
    print(f"personas with a tag other than en: {len(other)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
