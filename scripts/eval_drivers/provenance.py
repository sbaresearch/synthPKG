"""Provenance stamp shared by every eval driver that writes a results JSON (DRY).

``stamp(d)`` adds ``git_commit``, ``git_dirty`` and ``data_sha256`` to ``d`` and returns it. A dirty tracked tree
exits non-zero (fail fast): commit before each run. ``data_sha256`` is the sha256 of the tarball ``SYNTHPKG_DATA``
was extracted from (``<dir>.tar.gz`` next to the extracted directory, or ``SYNTHPKG_DATA_TARBALL``, which also applies when the
drivers read the builder collections root); ``None`` for a builder root without it. An extracted archive without its tarball is an error.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from experiments.eswc.lib.layout import is_archive  # noqa: E402


def _git(*args: str, repo: Path = REPO) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def git_state(repo: Path = REPO) -> tuple[str, bool]:
    """(HEAD commit, True when a tracked file differs from HEAD; untracked files do not count)."""
    return _git("rev-parse", "HEAD", repo=repo), bool(_git("status", "--porcelain", "--untracked-files=no", repo=repo))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def data_sha256(data: str | None = None) -> str | None:
    data = data if data is not None else os.environ.get("SYNTHPKG_DATA")
    explicit = os.environ.get("SYNTHPKG_DATA_TARBALL")
    if not explicit and (not data or not is_archive(Path(data))):
        return None
    tar = Path(explicit or str(Path(data).resolve()) + ".tar.gz")
    if not tar.is_file():
        sys.exit(f"provenance: tarball for {data} not found at {tar} (set SYNTHPKG_DATA_TARBALL)")
    return sha256_file(tar)


def stamp(d: dict, repo: Path = REPO) -> dict:
    commit, dirty = git_state(repo)
    if dirty:
        sys.exit("provenance: tracked files differ from HEAD; commit before running a driver that writes results")
    d.update(git_commit=commit, git_dirty=dirty, data_sha256=data_sha256())
    return d
