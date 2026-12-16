#!/usr/bin/env python3
"""Copy the evaluation outputs of a run into the tracked ``results/eval-r3/``.

    python scripts/ship_eval_results.py [--eval out/eval-r3] [--audit docs/qa-audit-2026-12.md] [--out results/eval-r3]

Ships ``<eval>/{er,er_hard,er_hard_mask}_results.json``, ``qa_results.json``, ``qa_extra.json``, ``qa_sample.json`` and
``<eval>/results/*.json|*.csv`` (``privacy.pre-qa.json``, the superseded pre-QA privacy copy, is skipped) plus the QA
audit report. A file over 10 MB is written gzipped (``.gz``). Prints the shipped names.

JSON files are shipped with local absolute paths made relative (``<eval>/data/`` removed, then the repository root),
and shipping fails if a ``/home/`` path is left.
"""
from __future__ import annotations

import argparse
import gzip
import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOP = ("er_results.json", "er_hard_results.json", "er_hard_mask_results.json", "qa_results.json", "qa_extra.json", "qa_sample.json")
SKIP = {"privacy.pre-qa.json"}   # TOP files may also sit in results/ (copied there by make_paper_numbers --collect-eval)
LIMIT = 10 * 1024 * 1024


def scrub(text: str, eval_dir: Path, repo: Path = REPO) -> str:
    """Make local absolute paths relative: ``<eval>/data/`` -> '' (data-relative), ``<repo>/`` -> '' (repo-relative)."""
    for prefix in (f"{Path(eval_dir).resolve()}/data/", f"{Path(repo).resolve()}/"):
        text = text.replace(prefix, "")
    if "/home/" in text:
        raise SystemExit("a local absolute path (/home/...) is left after scrubbing")
    return text


def _put(src: Path, dst: Path, limit: int, eval_dir: Path | None = None) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes()
    if src.suffix == ".json" and eval_dir is not None:
        data = scrub(data.decode(), eval_dir).encode()
    if len(data) > limit:
        dst = dst.with_name(dst.name + ".gz")
        with gzip.open(dst, "wb") as g:
            g.write(data)
    else:
        dst.write_bytes(data)
        shutil.copystat(src, dst)
    return dst


def ship(eval_dir: Path, audit: Path, out: Path, limit: int = LIMIT) -> list[str]:
    srcs = [(eval_dir / n, out / n) for n in TOP]
    srcs += [(f, out / "results" / f.name) for f in sorted((eval_dir / "results").iterdir())
             if f.suffix in (".json", ".csv") and f.name not in SKIP | set(TOP)]
    srcs.append((audit, out / "qa-audit-2026-12.md"))
    names = []
    for src, dst in srcs:
        names.append(_put(src, dst, limit, eval_dir).relative_to(out).as_posix())
    return names


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--eval", type=Path, default=REPO / "out" / "eval-r3")
    ap.add_argument("--audit", type=Path, default=REPO / "docs" / "qa-audit-2026-12.md")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "eval-r3")
    a = ap.parse_args()
    print("\n".join(ship(a.eval, a.audit, a.out)))
