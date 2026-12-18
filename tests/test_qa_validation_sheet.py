"""The QA validation sheet has 3 questions for each of the nine templates."""
import csv
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("qa_validation_sheet", ROOT / "scripts" / "qa_validation_sheet.py")
sheet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sheet)
DATA = Path(os.environ.get("SYNTHPKG_DATA", ROOT / "data" / "synthpkg-60-v1.0"))


def test_sample_is_27_rows_over_nine_templates():
    rows = json.loads((sheet.QA / "question-results.json").read_text())
    picked = sheet.sample(rows)
    assert len(picked) == 27 and len({(r["persona"], r["qid"]) for r in picked}) == 27
    assert {r["template_id"] for r in picked} == set(json.loads((sheet.QA / "templates.json").read_text()))
    assert all(sum(r["template_id"] == t for r in picked) == 3 for t in {r["template_id"] for r in picked})
    assert len({r["persona"] for r in picked}) >= 20  # prefers distinct personas
    assert picked == sheet.sample(rows)  # fixed seed


@pytest.mark.skipif(not (DATA / "benchmark" / "qa").exists(), reason="needs the extracted synthpkg-60-v1.0 archive")
def test_sheet_files(tmp_path):
    pytest.importorskip("openpyxl")
    rows = sheet.build(DATA)
    sheet.write(rows, tmp_path)
    got = list(csv.DictReader((tmp_path / "qa-validation-sheet.csv").open(encoding="utf-8")))
    assert len(got) == 27 and len({r["template"] for r in got}) == 9
    assert list(got[0]) == sheet.COLUMNS and (tmp_path / "qa-validation-sheet.xlsx").exists()
    assert all(r["evidence"] and r["gold SPARQL"] and r["gold answer"] for r in got)
