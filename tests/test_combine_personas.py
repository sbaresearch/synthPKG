"""The README's 'Combining personas' recipe keeps two personas' graphs apart."""
from __future__ import annotations

import sys
from pathlib import Path

from rdflib import Dataset

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import combine_personas as cp  # noqa: E402

FILES = [REPO / "collections" / "synthpkg-2" / n / "dataset.nq" for n in ("AT_student", "AT_frequent_traveler")]


def _count(path: Path) -> dict[str, int]:
    ds = Dataset()
    ds.parse(str(path), format="nquads")
    out: dict[str, int] = {}
    for _s, _p, _o, g in ds.quads((None, None, None, None)):
        out[str(getattr(g, "identifier", g))] = out.get(str(getattr(g, "identifier", g)), 0) + 1
    return out


def test_graphs_stay_separate_per_persona():
    files = FILES
    assert len(files) == 2
    combined = cp.combine(files)
    counts: dict[str, int] = {}
    for _s, _p, _o, g in combined.quads((None, None, None, None)):
        counts[str(getattr(g, "identifier", g))] = counts.get(str(getattr(g, "identifier", g)), 0) + 1
    assert len(counts) == 8
    for f in files:
        for gid, n in _count(f).items():
            assert counts[f"{gid}/{f.parent.name}"] == n
