"""Stratified QA sample (scripts/qa_sample.py) and the QA_SAMPLE filter of qa_one.py."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import qa_sample as S  # noqa: E402


def _items():
    items = []
    for p in range(10):
        for t, atype, k in (("t00", "string", 60), ("t01", "boolean", 25), ("t02", "number", 10), ("t45", "string", 1)):
            for i in range(k):
                items.append({"persona": f"AT_x/persona_{p:03d}", "qid": f"q_{t}_{i}", "template_id": t, "answer_type": atype})
    items.append({"persona": "AT_x/persona_000", "qid": "rare", "template_id": "t99", "answer_type": "date"})
    return items


def test_sample_size_1500():
    items = [{"persona": f"G/p{i % 60}", "qid": f"q{i}", "template_id": f"t{i % 47:02d}", "answer_type": "string" if i % 3 else "number"}
             for i in range(3674)]
    assert len(S.stratified_sample(items, 1500, 0)) == 1500


def test_every_template_type_stratum_present():
    items = _items()
    ids = set(S.stratified_sample(items, 200, 0))
    by_id = {S.item_id(i): S.stratum_of(i) for i in items}
    assert {by_id[k] for k in ids} == set(by_id.values())
    assert len(ids) == 200


def test_deterministic_seed0():
    items = _items()
    assert S.stratified_sample(items, 200, 0) == S.stratified_sample(list(reversed(items)), 200, 0)
    assert S.stratified_sample(items, 200, 0) != S.stratified_sample(items, 200, 1)


def test_size_below_strata_fails_fast():
    with pytest.raises(ValueError):
        S.stratified_sample(_items(), 3, 0)


def test_qa_one_filter_respected(tmp_path):
    """qa_one.py restricts a persona to the sampled qids (unset = all)."""
    src = (REPO / "scripts" / "eval_drivers" / "qa_one.py").read_text()
    assert "QA_SAMPLE" in src
    sample = tmp_path / "s.json"
    sample.write_text(json.dumps({"by_persona": {"G/p": ["a", "c"]}}))
    sys.path.insert(0, str(REPO / "scripts" / "eval_drivers"))
    from sample_filter import sampled_qids  # noqa: E402
    assert sampled_qids(None, "G/p") is None
    assert sampled_qids(str(sample), "G/p") == {"a", "c"}
    assert sampled_qids(str(sample), "G/other") == set()


def test_qa_extra_prints_only_present_keys():
    sys.path.insert(0, str(REPO / "scripts" / "eval_drivers"))
    from sample_filter import present_keys
    assert present_keys({"schema|0.0": 1, "balance": 2}, ("none|0.0", "schema|0.0", "schema|0.5")) == ["schema|0.0"]
    src = (REPO / "scripts" / "eval_drivers" / "qa_extra.py").read_text()
    assert "present_keys(out," in src and "for k in (\"none" not in src
