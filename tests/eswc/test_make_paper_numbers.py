"""make_paper_numbers: QA/ER macros and tables on synthetic results (new CI/baseline macros, old macros kept)."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from experiments.eswc import qa_benchmark as Q
from experiments.eswc.lib.bootstrap import add_er_cis
from scripts import make_paper_numbers as M
from tests.eswc.test_qa_benchmark import _runs

CONDS = ("none", "schema", "schema+background")


def _qa():
    runs = []
    for cond in CONDS + Q.FEWSHOT_CONDITIONS:
        for rate in ((0.0, 0.25, 0.5) if cond in CONDS else (0.0,)):
            runs += _runs(cond, rate)
    for x in runs:
        for r in x["results"]:
            r["cross_domain"] = r["qid"] in ("C", "F")
    rows = Q.aggregate(runs, dev_personas=["d1"])
    return {"rows": rows, "tqa_rows": [{"rate": 0.0, "n_personas": 3, "f1": 0.5, "abstention_accuracy": 0.9, "parse_failures": 1},
                                       {"rate": 0.5, "n_personas": 3, "f1": 0.4, "abstention_accuracy": 0.8, "parse_failures": 2}],
            "meta": {"personas": ["d1", "t1", "t2"], "llm": {"llm_errors": 0, "usd": 1.0}, "tqa_llm": {"usd": 0.5},
                     "background_required_count": 4}}


def _er():
    rows, per = [], []
    for res in ("exact_label", "fuzzy_label", "tfidf", "llm"):
        for ctx in ("off", "on"):
            for rate in (0.0, 0.25, 0.5):
                f = 0.5 + (0.1 if res == "llm" else 0.0)
                rows.append({"resolver": res, "context": ctx, "rate": rate, "n_aliases": 10, "n_contacts": 5,
                             "aa_pw_p": f, "aa_pw_r": f, "aa_pw_f": f, "aa_bc_f": f})
                for i, pk in enumerate("abc"):
                    v = f + 0.01 * i
                    per.append({"persona": pk, "resolver": res, "context": ctx, "rate": rate, "n_aliases": 10, "n_labelled_aliases": 8,
                                "alias_anchored": {"pairwise": [v, v, v], "bcubed": [v, v, v]}})
    meta = {"personas": 3, "llm_model": "m", "fuzzy_threshold": 0.9, "tfidf_threshold": 0.8,
            "llm": {"calls": 1, "errors": 0, "retries": 0, "parse_failures": 0, "usd": 0.1},
            "hard": {"variant_aliases_mean": 2.0, "homonym_pairs_mean": 1.0}}
    return {"rows": rows, "per_persona": per, "meta": meta}


OLD_QA = ["QaPersonas", "QaNQuestions", "QaFOneNonEmptySchemaZero", "QaEmNonEmptyNoneHalf", "QaAbstSchemaBgQuarter",
          "QaDeltaNonEmptySchemaHalf", "QaNDeltaSchemaQuarter", "QaFOneSingleSchemaZero", "QaFOneCrossSchemaBgZero",
          "QaTqaFZero", "QaTqaN"]
def test_qa_macros_new_and_old():
    m = {}
    M.qa_macros(m, _qa())
    for k in OLD_QA:
        assert k in m, k
    for t in ("SchemaZero", "SchemaHalf", "SchemaFsZero", "SchemaBgFsZero", "NoneQuarter"):
        assert {f"QaFOneNonEmpty{t}", f"QaFOneNonEmpty{t}Lo", f"QaFOneNonEmpty{t}Hi"} <= set(m), t
    assert {"QaDeltaNonEmptySchemaHalfLo", "QaDeltaNonEmptySchemaHalfHi", "QaFOneSingleSchemaZeroLo", "QaFOneCrossSchemaZeroHi",
            "QaBoolAccSchemaZero", "QaBoolAccSchemaZeroLo", "QaBoolAccSchemaFsZeroHi"} <= set(m)
    assert m["QaBoolAccSchemaZero"] == "0.750"
    assert (m["QaBaseConstYesF"], m["QaBaseConstYesBoolAcc"], m["QaBaseConstNoBoolAcc"]) == ("0.286", "0.500", "0.500")
    assert m["QaBaseMajorityF"] == "0.714" and m["QaBaseMajorityBoolAcc"] == "1.000"
    assert {"QaBaseConstYesFLo", "QaBaseConstYesFHi", "QaBaseMajorityFLo", "QaBaseMajorityFHi"} <= set(m)
    assert not any(k.startswith("QaDelta") and "Zero" in k for k in m)       # no delta at rate 0


def test_negative_delta_uses_signed_minus():
    qa = _qa()
    row = next(r for r in qa["rows"] if r["condition"] == "schema" and r["rate"] == 0.5)
    row["delta_f1_vs_rate0_ne"], row["delta_f1_vs_rate0_ne_ci"] = -0.123, [-0.2, -0.05]
    m = {}
    M.qa_macros(m, qa)
    assert m["QaDeltaNonEmptySchemaHalf"] == "$-$0.123" and m["QaDeltaNonEmptySchemaHalfLo"] == "$-$0.200"


def test_qa_macros_and_tables_survive_old_format_rows():
    qa = _qa()
    for r in qa["rows"]:
        for k in [k for k in r if k.endswith("_ci") or k.startswith("base_") or k in ("bool_acc", "n_bool", "n_bool_yes", "bool_yes_share", "f1_nonbool_ne")]:
            del r[k]
    m = {}
    M.qa_macros(m, qa)
    assert m["QaFOneNonEmptySchemaZeroLo"] == "--" and m["QaBaseMajorityF"] == "--" and m["QaBoolAccSchemaZero"] == "--"
    tab = M.qa_table(qa)
    assert "--" in tab and "\\toprule" in tab and "\\midrule" in tab


def test_qa_table_layout():
    tab = M.qa_table(_qa())
    head = next(l for l in tab.splitlines() if l.startswith("Condition"))
    assert head.count("&") == 8 and "F1 [95\\% CI]" in head and "Acc. yes/no" in head and "$n$" in head
    lines = tab.splitlines()
    zero = [i for i, l in enumerate(lines) if l.startswith(("none &", "schema &", "schema+bg &"))]
    fs = [i for i, l in enumerate(lines) if ", 3-shot &" in l]
    base = {l.split(" &")[0]: i for i, l in enumerate(lines) if l.startswith(("constant yes", "majority (dev)"))}
    assert not any(l.startswith("TQA") for l in lines)          # TQA is reported in the text
    assert len(zero) == 6 and len(fs) == 2 and set(base) == {"constant yes", "majority (dev)"}   # rate-0.25 rows omitted
    assert not any(l.split(" & ")[1:2] == ["0.25"] for l in lines)
    assert max(zero) < min(fs) < min(base.values())
    assert "bootstrap" in tab and "balanced" in tab and "\\scriptsize" in tab
    assert all(l.count("&") == 8 for l in lines if l.endswith("\\\\") and "multicolumn" not in l and not l.startswith("Condition"))
    const = lines[base["constant yes"]]
    assert "0.29 [" in const and "0.50" in const


def test_er_hard_macros_with_cis_and_table():
    er = add_er_cis(_er())
    m = {}
    M.er_hard_macros(m, er)
    assert {"ErHardVariantsMean", "ErHardHomonymsMean", "ErPLlmOnZeroHard", "ErRExactOffHalfHard", "ErBLlmOnZeroHard"} <= set(m)
    for key in "PRF":
        assert f"Er{key}LlmOnZeroHardLo" in m and f"Er{key}ExactOffHalfHardHi" in m
    assert {"ErMarginLlmExactHardLo", "ErMarginLlmExactHardHi"} <= set(m)
    assert float(m["ErFLlmOnZeroHardLo"]) <= float(m["ErFLlmOnZeroHard"]) <= float(m["ErFLlmOnZeroHardHi"])
    assert m["ErMarginLlmExactHard"] == "0.100" and float(m["ErMarginLlmExactHardLo"]) == pytest.approx(0.1, abs=1e-9)
    tab = M.er_table(er)
    assert "0.600 [0.60, 0.62]" in tab or "0.600 [0.6" in tab


def test_er_old_format_prints_dashes():
    er = _er()
    m = {}
    M.er_hard_macros(m, er)
    assert m["ErFLlmOnZeroHardLo"] == "--" and m["ErMarginLlmExactHardHi"] == "--" and "ErFLlmOnZeroHard" in m
    assert "0.600 -- &" in M.er_table(copy.deepcopy(er))


def test_gate_macros_from_the_gate_summary():
    m = {}
    M.gate_macros(m, {"asked": 3981, "kept": 3709, "dropped": 272, "dropped_template": 252, "both_empty": 20,
                      "templates_total": 65, "templates_dropped": 5, "templates_kept": 60})
    assert m["QaNAsked"] == "3\\,981" and m["QaTplDropped"] == "five" and m["QaTplKept"] == 60


def test_gate_summary_counts_and_rejects_disagreements(tmp_path):
    import importlib.util
    import json
    spec = importlib.util.spec_from_file_location(
        "gs", Path(__file__).resolve().parents[2] / "scripts/eval_drivers/qa_gate_summary.py")
    gs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gs)
    p = tmp_path / "AT_x" / "persona_001"
    p.mkdir(parents=True)
    drops = [{"template_id": "t08", "result_kind": "dropped"}, {"template_id": "t13", "result_kind": "both_empty"}]
    (p / "qa_gate.json").write_text(json.dumps({"asked": 10, "kept": 8, "dropped": drops}))
    s = gs.summarize(tmp_path)
    assert (s["asked"], s["kept"], s["dropped_template"], s["both_empty"], s["templates_dropped"]) == (10, 8, 1, 1, 1)
    (p / "qa_gate.json").write_text(json.dumps({"asked": 1, "kept": 0, "dropped": [
        {"template_id": "t01", "result_kind": "single_row", "reason": "gold and alt answers differ"}]}))
    with pytest.raises(SystemExit):
        gs.summarize(tmp_path)


def test_word():
    assert (M.word(4), M.word(10), M.word(12)) == ("four", "ten", 12)
