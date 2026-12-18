"""The release branch must not track journal-study material or junk."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXCLUDED_PREFIXES = (
    "eval/",
    "results/", "queries/manuscript/", "notes/", "scratch/", "out",
    "cache/", ".osm_cache", "collections/",
    "experiments/qa_cache", "experiments/scgr_", "experiments/critic_capability_cache",
    "docs/handoff-", "docs/reports/", "docs/preregistrations/",
    "docs/experiment-v3/", "docs/plan-", "docs/superpowers/", "docs/PUBLICATION_CHECKLIST",
    "scripts/upload_to_huggingface.py", "queries/competency/legacy_14/",
)
ALLOWED = ("collections/synthpkg-2/",   # the tutorial dataset is the only tracked collection
           "results/eval-r3/",         # shipped evaluation outputs (scripts/ship_eval_results.py)
           "results/cq-review/")       # shipped competency-question review (commit 4b0e236)


def _tracked():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    return out.splitlines()


def test_no_excluded_paths_tracked():
    bad = [p for p in _tracked()
           if p.startswith(EXCLUDED_PREFIXES) and not p.startswith(ALLOWED)]
    assert not bad, f"{len(bad)} excluded paths tracked, e.g. {bad[:5]}"


def test_private_only_predicates_single_source():
    from privpkg.eval import post_refine
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES
    assert post_refine.PRIVATE_ONLY_PREDICATES is PRIVATE_ONLY_PREDICATES


def test_notice_in_release_archive_listing():
    from experiments.eswc.release import INCLUDE, LEGAL
    assert "NOTICE" in LEGAL and "NOTICE" in INCLUDE
    assert all((ROOT / name).is_file() for name in LEGAL)
    notice = (ROOT / "NOTICE").read_text()
    for source in ("OpenStreetMap", "SNOMED", "LOINC", "RxNorm", "LLMP"):
        assert source in notice, source
