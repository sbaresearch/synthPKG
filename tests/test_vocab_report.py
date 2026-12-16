"""Tests for scripts/vocab_report.py against the released sample dataset."""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DATASET = REPO / "examples" / "dataset.nq"

sys.path.insert(0, str(REPO / "scripts"))
import vocab_report  # noqa: E402

pytestmark = pytest.mark.skipif(
    not DATASET.exists(), reason="examples/dataset.nq missing"
)


@pytest.fixture(scope="module")
def csv_rows(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("vocab_report")
    rc = vocab_report.main(["--dataset", str(DATASET), "--out-dir", str(out_dir)])
    assert rc == 0
    csv_path = out_dir / "vocabulary_usage.csv"
    assert csv_path.exists()
    assert (out_dir / "vocabulary_terms.txt").exists()
    with open(csv_path, newline="") as f:
        return list(csv.DictReader(f))


def test_all_nine_paper_namespaces_have_all_row(csv_rows):
    all_rows = {r["namespace_iri"]: r for r in csv_rows
                if r["graph"] == "ALL" and r["in_paper_list"] == "true"}
    expected = {iri for _, iri, _v in vocab_report.PAPER_NAMESPACES}
    assert set(all_rows) == expected
    # nine paper vocabularies + sioc (T18) + the instantiation vocabulary,
    # which is reported separately because it lives under the core namespace
    # and was otherwise counted as core (fixed 2026-09-20).
    assert len(expected) == 11
    # Zero-count namespaces must still be present as explicit rows.
    for r in all_rows.values():
        assert r["n_classes"].isdigit() and r["n_properties"].isdigit()


def test_paper_namespaces_have_per_graph_rows_including_zeros(csv_rows):
    graphs = {r["graph"] for r in csv_rows} - {"ALL"}
    assert graphs, "no named graphs found in CSV"
    for _, iri, _v in vocab_report.PAPER_NAMESPACES:
        rows = [r for r in csv_rows if r["namespace_iri"] == iri]
        assert {r["graph"] for r in rows} == graphs | {"ALL"}


def test_schema_and_privpkg_used_dataset_wide(csv_rows):
    for iri in ("https://schema.org/", "https://w3id.org/synthpkg/"):
        row = next(r for r in csv_rows
                   if r["namespace_iri"] == iri and r["graph"] == "ALL")
        assert int(row["n_classes"]) > 0, iri
        assert int(row["n_properties"]) > 0, iri


def test_extra_namespaces_marked_not_in_paper_list(csv_rows):
    paper = {iri for _, iri, _v in vocab_report.PAPER_NAMESPACES}
    for r in csv_rows:
        assert (r["namespace_iri"] in paper) == (r["in_paper_list"] == "true")
