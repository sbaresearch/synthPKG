#!/usr/bin/env python3
"""Provenance check of evaluation result files.

    python scripts/check_eval_provenance.py [--tag data-freeze-12] [--archive-sha256 HEX | --archive FILE]
        [--sidecar] FILE.json ...

A result passes when it carries ``git_commit``, ``git_dirty`` and ``data_sha256`` (top level, under ``meta`` or under
``provenance``) and: ``git_dirty`` is false, the tag is an ancestor of (or equal to) ``git_commit``, ``data_sha256``
equals the digest of the pinned release archive (default: ``PINNED_SHA256`` of scripts/download_core.py; the default run
also accepts ``PRE_REPACK_SHA256``, the first build of the same data). A missing
field fails. With ``--sidecar`` a file without a stamp of its own is checked against ``provenance.json`` next to it
(reported as such). Nothing is rewritten; exit status 1 when a file fails.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIELDS = ("git_commit", "git_dirty", "data_sha256")


def stamp_of(obj) -> dict:
    """The provenance stamp of a result object: top level, ``meta`` or ``provenance`` (first that has any field)."""
    if not isinstance(obj, dict):
        return {}
    for cand in (obj, obj.get("meta"), obj.get("provenance")):
        if isinstance(cand, dict) and any(f in cand for f in FIELDS):
            return {f: cand.get(f) for f in FIELDS}
    return {}


def _is_ancestor(repo: Path, tag: str, commit: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", tag, commit],
                          capture_output=True).returncode == 0


def check_stamp(stamp: dict, repo: Path, tag: str, sha: str, also: tuple[str, ...] = ()) -> list[str]:
    errs = [f"missing {f}" for f in FIELDS if stamp.get(f) is None]
    if stamp.get("git_dirty") is True:
        errs.append("git_dirty is true")
    if stamp.get("git_commit") and not _is_ancestor(repo, tag, stamp["git_commit"]):
        errs.append(f"{tag} is not an ancestor of git_commit {stamp['git_commit'][:7]}")
    if stamp.get("data_sha256") and stamp["data_sha256"] not in (sha, *also):
        errs.append(f"data_sha256 {stamp['data_sha256'][:12]} != pinned {sha[:12]}")
    return errs


def check_file(path: Path, repo: Path, tag: str, sha: str, sidecar: bool = False, also: tuple[str, ...] = ()) -> list[str]:
    stamp = stamp_of(json.loads(Path(path).read_text()))
    if not stamp and sidecar and (Path(path).parent / "provenance.json").is_file() and Path(path).name != "provenance.json":
        stamp = stamp_of(json.loads((Path(path).parent / "provenance.json").read_text()))
    return check_stamp(stamp, repo, tag, sha, also)


def pinned_sha() -> str:
    sys.path.insert(0, str(REPO / "scripts"))
    from download_core import PINNED_SHA256
    return PINNED_SHA256["synthpkg-60-v1.0.tar.gz"]


def prior_sha() -> str:
    sys.path.insert(0, str(REPO / "scripts"))
    from download_core import PRE_REPACK_SHA256
    return PRE_REPACK_SHA256


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--tag", default="data-freeze-12")
    ap.add_argument("--repo", type=Path, default=REPO)
    ap.add_argument("--archive-sha256", help="expected data digest (default: the one pinned in scripts/download_core.py)")
    ap.add_argument("--sidecar", action="store_true", help="fall back to provenance.json next to an unstamped file")
    a = ap.parse_args()
    sha = a.archive_sha256 or pinned_sha()
    also = () if a.archive_sha256 else (prior_sha(),)
    bad = 0
    for f in a.files:
        errs = check_file(f, a.repo, a.tag, sha, a.sidecar, also)
        own = bool(stamp_of(json.loads(f.read_text())))
        print(f"{'FAIL' if errs else 'ok  '} {f}{'' if own else ' [sidecar]' if not errs else ''}  {'; '.join(errs)}")
        bad += bool(errs)
    print(f"{len(a.files) - bad}/{len(a.files)} pass")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
