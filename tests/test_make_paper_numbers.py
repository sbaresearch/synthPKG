"""EQ1 macros and table of scripts/make_paper_numbers.py (fixture inputs; the real ones live in out/eval-r3)."""
from __future__ import annotations

import json
import re
import statistics
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from scripts import make_paper_numbers as mpn  # noqa: E402

TTL = """@prefix owl: <http://www.w3.org/2002/07/owl#> . @prefix s: <https://w3id.org/synthpkg/> .
s:A a owl:Class . s:B a owl:Class . s:o1 a owl:ObjectProperty . s:d1 a owl:DatatypeProperty .
s:d2 a owl:DatatypeProperty . <http://x.org/ext> a owl:Class ."""
CQS = [f"cq{i}" for i in range(1, 9)]


def _sq(n: int, nonempty: dict[str, int]) -> dict:
    checks = {k: {"passing": n, "total": n, "violations": 0} for k in
              ("shacl", "card", "disjoint_type_conflicts", "sameas_collapse")}
    personas = {f"p{i}": {"wall_s": 10.0 + i, "cq": {c: ("ok" if i < nonempty[c] else "persona-dependent") for c in CQS}}
                for i in range(n)}
    return {"checks": checks, "personas": personas, "personas_total": n,
            "measurements": {"inferred_private_triples": 0, "inferred_withheld_values": 0,
                             "asserted_private_triples": 0, "asserted_private_in_card": 7 * n, "personas": n}}


@pytest.fixture
def inputs(tmp_path):
    d, repo, chk = tmp_path / "results", tmp_path / "repo", tmp_path / "checks"
    for p in (d, chk, repo / "ontology", repo / "collections" / "synthpkg-60", repo / "collections" / "synthpkg-2"):
        p.mkdir(parents=True)
    (repo / "ontology" / "synthpkg.ttl").write_text(TTL)
    wj = lambda name, obj: (d / name).write_text(json.dumps(obj))
    wj("semantic_quality.json", {"synthpkg-60": _sq(4, {c: 4 for c in CQS} | {"cq7": 2}),
                                 "synthpkg-2": _sq(2, {c: 2 for c in CQS})})
    wj("timings.json", {"core_llm": {"wall_s": 600, "personas": 4}, "core_rebuild": {"wall_s": 400.0, "personas": 4},
                        "mini_rebuild": {"wall_s": 90.0, "personas": 2}})
    wj("core_manifest.json", {"model_id": "gpt-6.1-sol"})
    wj("qa_gate.json", {"asked": 100, "kept": 90}); wj("qa_gate_mini.json", {"asked": 20, "kept": 18})
    wj("blind_gold_t45_48.json", {"n_asked": 16, "n_kept": 16, "agreement": 1.0})
    (d / "reproduce.log").write_text("files compared: 36; identical: 36; changed: 0\nREPRODUCTION OK: all hashes\n")
    (chk / "summary.txt").write_text("synthpkg: HermiT consistent, no unsatisfiable classes\n"
                                     "synthpkg: OWL 2 DL profile OK (bundle)\n")
    for c, n in (("synthpkg-60", 4), ("synthpkg-2", 2)):
        (repo / "collections" / c / "usage.jsonl").write_text(json.dumps({"model": "gpt-image-2", "role": "image", "tokens_in": 0, "tokens_out": 0}) + "\n" + "".join(
            json.dumps({"model": "gpt-6.1-sol", "role": "story", "tokens_in": 1_000_000, "tokens_out": 100_000}) + "\n"
            for _ in range(n)))
    return d, repo, chk


def test_eq1_macros_complete(inputs):
    d, repo, chk = inputs
    m: dict = {}
    mpn.eq1_macros(m, mpn.load_eq1_inputs(d, repo, chk))
    eq = {k: v for k, v in m.items() if k.startswith("EqOne")}
    assert len(eq) > 40
    for k, v in eq.items():
        assert str(v) != "" and "nan" not in str(v).lower(), k
    assert (eq["EqOneClassesScope"], eq["EqOnePropsScope"], eq["EqOneObjPropsScope"], eq["EqOneDataPropsScope"]) == (2, 3, 1, 2)
    assert (eq["EqOneShaclPassCore"], eq["EqOneShaclTotCore"], eq["EqOneShaclPctCore"]) == (4, 4, "100.0")
    assert eq["EqOneHermitSynth"] == "consistent"
    assert (eq["EqOneCqSevenApplCore"], eq["EqOneCqSevenNonEmptyCore"], eq["EqOneCqsAllCore"]) == (2, 2, 8)
    assert (eq["EqOneReproIdentical"], eq["EqOneReproCompared"]) == (36, 36)
    assert eq["EqOneInferredPrivateCore"] == 0 and eq["EqOneInferredWithheldMini"] == 0
    assert eq["EqOneLlmUsdCore"] == "12.00"                 # 4 calls x (1M x 2 + 0.1M x 10) USD
    assert eq["EqOneLlmUsdPerPersonaCore"] == "3.00"
    assert eq["EqOneCheckMedianCore"] == f"{statistics.median([10, 11, 12, 13]):.1f}"
    assert eq["EqOneBlindGoldKept"] == 16 and eq["EqOneImageCallsMini"] == 1


def test_eq1_table_uses_only_defined_macros(inputs):
    d, repo, chk = inputs
    m: dict = {}
    mpn.eq1_macros(m, mpn.load_eq1_inputs(d, repo, chk))
    tex = mpn.eq1_table()
    used = set(re.findall(r"\\num(EqOne\w+)", tex))
    assert used and used <= set(m), used - set(m)
    assert "textit" not in tex and "100.0" not in tex


@pytest.mark.parametrize("victim", ["semantic_quality.json", "timings.json", "qa_gate.json", "qa_gate_mini.json",
                                    "blind_gold_t45_48.json", "reproduce.log"])
def test_missing_input_fails_fast(inputs, victim):
    d, repo, chk = inputs
    (d / victim).unlink()
    with pytest.raises(FileNotFoundError, match=victim):
        mpn.load_eq1_inputs(d, repo, chk)


def test_missing_usage_log_and_hermit_fail_fast(inputs):
    d, repo, chk = inputs
    (chk / "summary.txt").write_text("synthpkg: HermiT INCONSISTENT\n")
    with pytest.raises(ValueError, match="HermiT"):
        mpn.load_eq1_inputs(d, repo, chk)
    (chk / "summary.txt").unlink()
    with pytest.raises(FileNotFoundError, match="summary.txt"):
        mpn.load_eq1_inputs(d, repo, chk)


def test_failed_reproduction_raises(inputs):
    d, repo, chk = inputs
    (d / "reproduce.log").write_text("files compared: 36; identical: 35; changed: 1\nREPRODUCTION FAILED\n")
    with pytest.raises(ValueError, match="reproduc"):
        mpn.load_eq1_inputs(d, repo, chk)


def test_table_labels_and_notes():
    tex = mpn.eq1_table()
    for needle in ("not an invoice", "SynthPKG-2 only", "CQs return results where their records exist", "unpriced", "{@{}lcc@{}}"):
        assert needle in tex, needle
    assert "textit" not in tex and "100.0" not in tex and "\\dagger" not in tex


def test_prepare_eq1_inputs_recreates_the_hand_made_files(tmp_path):
    repo, d = tmp_path / "repo", tmp_path / "res"
    gold = tmp_path / "gold.json"
    gold.write_text('{"n_asked": 1, "n_kept": 1}')
    for c in ("synthpkg-60", "synthpkg-2"):
        (repo / "collections" / c).mkdir(parents=True)
    mpn.prepare_eq1_inputs(d, repo, gold)
    assert {p.name for p in d.iterdir()} == {"qa_gate.json", "qa_gate_mini.json", "blind_gold_t45_48.json"}
    assert json.loads((d / "qa_gate.json").read_text())["asked"] == 0
    with pytest.raises(FileNotFoundError):
        mpn.prepare_eq1_inputs(d, repo, tmp_path / "absent.json")


# ---- EQ2: masked ER, privacy macros, collect step ----
def _er_json(f):
    row = lambda res, ctx, v: {"resolver": res, "context": ctx, "rate": 0.0, "aa_pw_p": v, "aa_pw_r": v, "aa_pw_f": v, "aa_bc_f": v,
                               "aa_pw_f_ci": [v - .1, v + .1], "aa_pw_p_ci": [v - .1, v + .1], "aa_pw_r_ci": [v - .1, v + .1]}
    rows = [row("exact_label", "on", f - .1), row("llm", "on", f), row("llm", "off", f - .05)]
    return {"rows": rows, "rows_test": rows, "meta": {}}


def test_er_mask_macros_use_mask_suffix():
    m: dict = {}
    mpn.er_mask_macros(m, _er_json(.5))
    assert m["ErFLlmOnZeroMask"] == "0.500" and m["ErFLlmOnZeroMaskTest"] == "0.500"
    assert m["ErFLlmOnZeroMaskLo"] == "0.400" and "ErFLlmOnZeroHard" not in m


PRIV = {"splits": {s: {"categories": {"condition": {"facts": 10, "explicit": {"k": 2, "n": 10}, "owl": {"k": 0, "n": 10},
                                                    "other": {"cq6": {"all": {"k": 3, "n": 3}}, "cq6_precision": {"k": 3, "n": 4}}},
                                      "home_address": {"facts": 5, "explicit": {"k": 1, "n": 5}, "owl": {"k": 0, "n": 5},
                                                       "other": {"home_distance": {"all": {"median_m": 35.4, "max_m": 52.6}}}}}}
                       for s in ("all", "test")}}


def test_privacy_macros_three_levels():
    m: dict = {}
    mpn.privacy_macros(m, PRIV)
    assert (m["PrivExplicitK"], m["PrivFacts"], m["PrivOwlK"]) == (3, 15, 0)
    assert m["PrivExplicitKTest"] == 3 and m["PrivCqSixRecallK"] == 3 and m["PrivCqSixPrecision"] == "0.750"


def test_pi_from_privacy_fills_the_pi_macros():
    pi = mpn.pi_from_privacy(PRIV)
    m: dict = {}
    mpn.pi_macros(m, pi, {})
    assert (m["PiCqSixP"], m["PiCqSixR"], m["PiCqSixTrue"], m["PiCqSixInferred"]) == ("0.750", "1.000", 3, 4)
    assert (m["PiHomeDistMedian"], m["PiHomeDistMax"]) == (35, 53)


def test_collect_eval_copies_result_files(tmp_path):
    ev, d = tmp_path / "ev", tmp_path / "data"
    ev.mkdir()
    d.mkdir()
    for n in mpn.EVAL_FILES:
        (ev / n).write_text("{}")
    assert mpn.collect_eval(ev, d) == sorted(mpn.EVAL_FILES)
    assert all((d / n).is_file() for n in mpn.EVAL_FILES)
    (ev / mpn.EVAL_FILES[0]).unlink()
    with pytest.raises(SystemExit):
        mpn.collect_eval(ev, d)


def test_qa_size_macros_full_benchmark_and_sample():
    m: dict = {}
    mpn.qa_size_macros(m, {"sample": {"population": 3674}}, {"n": 1500})
    assert (m["QaNQuestions"], m["QaNSample"]) == ("3\\,674", "1\\,500")
    m = {}
    mpn.qa_size_macros(m, {}, {"n": 1500})          # full run without a sample record
    assert m["QaNQuestions"] == m["QaNSample"] == "1\\,500"


def _view(conforms, viol, applied, active, focus):
    return {"conforms": conforms, "violations": viol, "shapes_applied": applied, "active_shapes": active,
            "focus_nodes_total": focus}


def test_shacl_input_view_macros():
    sv = {"synthpkg-60": {"input_view": _view(True, 0, 24, 22, 222031), "full_dataset": _view(False, 3, 40, 38, 278036)},
          "synthpkg-2": {"input_view": _view(True, 0, 24, 22, 8337), "full_dataset": _view(True, 0, 40, 33, 10591)}}
    m: dict = {}
    mpn.shacl_view_macros(m, sv)
    assert (m["ShaclInputViewConformSynth"], m["ShaclInputViewConformMini"]) == ("yes", "yes")
    assert (m["ShaclInputViewViolationsSynth"], m["ShaclInputViewViolationsMini"]) == (0, 0)
    assert m["ShaclFullConformSynth"] == "no" and m["ShaclFullViolationsSynth"] == 3
    assert m["ShaclInputViewShapesSynth"] == 22 and m["ShaclInputViewShapesAppliedSynth"] == 24
    assert m["ShaclInputViewFocusSynth"] == fmt_(222031)


def fmt_(n):
    return mpn.fmt(n)
