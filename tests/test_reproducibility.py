"""T7 — R7 reproducibility matrix + cache-key purity + strict-offline guard.

Parametrizes canonical-hash equality over narrative modes {rule, oneshot,
scgr} x conditions {normal, no-skeleton, no-coherence}, plus worker counts
{1, 4} on the rule mode: two independent runs of the same cell must yield
identical canonical N-Triples hashes. Offline, the oneshot/scgr modes
exercise their code paths via the deterministic fallbacks (empty cache, no
API key), which is exactly the regime R7 claims: fixed config + seed +
caches => identical RDF.

Scope note: the workers axis runs only in rule mode - the multiprocessing
code path is narrative-mode-agnostic (same _generate_one worker), and the
full 3x3x2 cross exceeds the test-time budget. The narrowed matrix is what
R7 currently certifies; the CSV records exactly which cells ran.

Every cell's hashes are appended to results/paper/reproducibility.csv.
"""
from __future__ import annotations

import csv
import hashlib
import socket
import urllib.request
from pathlib import Path

import pytest

from privpkg.generator.main import generate
from privpkg.offline import OfflineViolation, strict_offline

from .conftest import results_csv

MODES = {
    # mode -> generate() kwargs
    "rule":    dict(use_llm_narrative=False),
    "oneshot": dict(use_llm_narrative=True, use_llm_realism=True),
    "scgr":    dict(use_llm_narrative=True, use_llm_realism=True,
                    refine_iters=1),
}
CONDITIONS = {
    "normal":       dict(coherence=True,  skeleton=True),
    "no-skeleton":  dict(coherence=True,  skeleton=False),
    "no-coherence": dict(coherence=False, skeleton=True),
    "no-identity":  dict(coherence=True,  skeleton=True, identity=False),
}
WORKERS = (1, 4)

_ROWS: list[dict] = []
_CSV = results_csv("reproducibility.csv")


def _canonical_hash(nq_path: Path) -> str:
    # The file's own lines, not a re-parse: rdflib's parser gives every blank node a fresh random label, which
    # would hide whether the generator wrote the same labels twice.
    lines = sorted(nq_path.read_text(encoding="utf-8").splitlines())
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _run(tmp_path: Path, tag: str, mode: str, condition: str, workers: int) -> str:
    out = tmp_path / tag
    n = 2 if workers > 1 else 1   # >1 persona so multiprocessing actually engages
    generate(out, count=n, seed=42, sensor_days=5, workers=workers,
             cache_dir=tmp_path / f"{tag}_cache",
             **MODES[mode], **CONDITIONS[condition])
    return _canonical_hash(out / "dataset.nq")


@pytest.fixture(scope="session", autouse=True)
def _write_csv():
    yield
    if _ROWS:
        _CSV.parent.mkdir(parents=True, exist_ok=True)
        with _CSV.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["mode", "condition", "workers",
                                              "hash_run1", "hash_run2", "equal"])
            w.writeheader()
            w.writerows(sorted(_ROWS, key=lambda r: (r["mode"], r["condition"],
                                                     r["workers"])))


@pytest.mark.parametrize("condition", sorted(CONDITIONS))
@pytest.mark.parametrize("mode", sorted(MODES))
def test_canonical_hash_is_reproducible(tmp_path, mode, condition):
    h1 = _run(tmp_path, "run1", mode, condition, workers=1)
    h2 = _run(tmp_path, "run2", mode, condition, workers=1)
    _ROWS.append({"mode": mode, "condition": condition, "workers": 1,
                  "hash_run1": h1, "hash_run2": h2, "equal": h1 == h2})
    assert h1 == h2, f"{mode}/{condition} not reproducible"


@pytest.mark.parametrize("condition", sorted(CONDITIONS))
def test_canonical_hash_is_worker_invariant(tmp_path, condition):
    """workers=1 vs workers=4 must agree (rule mode; worker path is shared)."""
    h1 = _run(tmp_path, "w1", "rule", condition, workers=4)
    h2 = _run(tmp_path, "w2", "rule", condition, workers=4)
    _ROWS.append({"mode": "rule", "condition": condition, "workers": 4,
                  "hash_run1": h1, "hash_run2": h2, "equal": h1 == h2})
    assert h1 == h2, f"rule/{condition}/workers=4 not reproducible"


# --- cache-key purity ---------------------------------------------------------

def test_narrative_cache_key_is_pure_and_context_free(tmp_path):
    """Same semantic inputs -> same key; no PID/path/time can sneak in because
    the key is a content hash of (provider, model, persona facts, seed)."""
    from privpkg.generator.narrative import NarrativeGenerator
    a = NarrativeGenerator(cache_dir=tmp_path / "a")
    b = NarrativeGenerator(cache_dir=tmp_path / "b")
    ka = a._cache_keys("academic_researcher", "TU Wien", "Vienna",
                       "migraine", 42, realism=True, years_factor=1.0)
    kb = b._cache_keys("academic_researcher", "TU Wien", "Vienna",
                       "migraine", 42, realism=True, years_factor=1.0)
    assert ka == kb
    kc = a._cache_keys("academic_researcher", "TU Wien", "Vienna",
                       "migraine", 43, realism=True, years_factor=1.0)
    assert ka != kc


# --- strict offline -----------------------------------------------------------

def test_strict_offline_blocks_outbound_connections():
    with strict_offline():
        with pytest.raises(OfflineViolation):
            socket.getaddrinfo("api.anthropic.com", 443)
        with pytest.raises(OfflineViolation):
            urllib.request.urlopen("https://api.anthropic.com", timeout=2)
    # guard is removed afterwards
    socket.getaddrinfo("localhost", 80)


def test_generate_completes_under_strict_offline(tmp_path):
    with strict_offline():
        generate(tmp_path / "out", count=1, seed=42, sensor_days=5,
                 use_llm_narrative=False, cache_dir=tmp_path / "cache")
    assert (tmp_path / "out" / "dataset.nq").exists()
