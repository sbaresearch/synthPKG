"""Competency-query suite: executability and coverage-runner invariants.

Guards the released CQ suite (queries/competency/*.rq) against the released
sample dataset (examples/dataset.nq):

- every non-legacy .rq file parses and executes without error over the
  union of named graphs
- cq2_identifier_join.rq returns rows — the identifier (IRI) join between
  events and contacts must be non-vacuous on the sample
- the cq-check runner writes cq_coverage.csv with one row per query file
  and the required columns

Executing without error is a weaker claim than returning rows; only the
identifier-join query has a hard >0-rows requirement here (per-CQ row
counts are reported by `synthpkg cq-check`, not asserted, so a smaller
future sample doesn't break the suite).
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASET = REPO_ROOT / "examples" / "dataset.nq"
QUERIES_DIR = REPO_ROOT / "queries" / "competency"

pytestmark = pytest.mark.skipif(
    not DATASET.exists(),
    reason="examples/dataset.nq missing (released sample dataset)",
)


def _query_files() -> list[Path]:
    from privpkg.eval.cq_check import discover_queries
    return discover_queries(QUERIES_DIR)


@pytest.fixture(scope="module")
def graph():
    from privpkg.eval.cq_check import load_dataset
    return load_dataset(DATASET)


def test_suite_is_nonempty():
    files = _query_files()
    assert files, f"no .rq files found in {QUERIES_DIR}"
    stems = {p.stem for p in files}
    # the seven canonical CQs plus the identifier-join variant must exist
    for required in [f"cq{i}" for i in range(1, 8)] + ["cq2_identifier_join"]:
        assert required in stems, f"missing {required}.rq"


@pytest.mark.parametrize("qpath", _query_files(), ids=lambda p: p.stem)
def test_query_parses_and_executes(graph, qpath: Path):
    result = graph.query(qpath.read_text(encoding="utf-8"))
    # force full evaluation (rdflib results are lazy)
    if result.type == "ASK":
        assert result.askAnswer in (True, False)
    else:
        list(result)


def test_identifier_join_returns_rows(graph):
    qpath = QUERIES_DIR / "cq2_identifier_join.rq"
    rows = list(graph.query(qpath.read_text(encoding="utf-8")))
    assert len(rows) > 0, "IRI join (attendee/involvesEntity) is vacuous"


def test_runner_writes_coverage_csv(tmp_path):
    from privpkg.eval.cq_check import CSV_COLUMNS, run_cq_check

    results = run_cq_check(dataset=DATASET, queries_dir=QUERIES_DIR,
                           out_dir=tmp_path, log=lambda *a, **k: None)
    out_csv = tmp_path / "cq_coverage.csv"
    assert out_csv.exists()

    with out_csv.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    assert len(rows) == len(_query_files()) == len(results)
    assert set(rows[0].keys()) == set(CSV_COLUMNS)
    by_id = {r["cq_id"]: r for r in rows}
    # every query in the suite gets exactly one row, and all execute
    assert set(by_id) == {p.stem for p in _query_files()}
    assert all(r["executes"] == "true" for r in rows)
    # hardcoded join-type claims for the paper's coverage table
    assert by_id["cq2_identifier_join"]["join_type"] == "identifier"
    assert by_id["cq2"]["join_type"] == "name-resolution (label)"
    assert by_id["cq5"]["join_type"] == "before-after"
    # legacy provenance queries are never part of the coverage table
    assert not any("legacy_14" in r["query_path"] for r in rows)


def test_cq1_returns_persona_rows(graph):
    qpath = QUERIES_DIR / "cq1.rq"
    rows = list(graph.query(qpath.read_text(encoding="utf-8")))
    assert len(rows) >= 1, "cq1 returns no persona rows"
    for row in rows:
        assert str(row["name"]).strip()
        assert str(row["job"]).strip()
