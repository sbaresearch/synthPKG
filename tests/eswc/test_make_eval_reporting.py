"""EQ2 reporting: every row has n, metric, CI and config id; the table and the markdown are generated from the rows."""
from __future__ import annotations

import pytest

from scripts.make_eval_reporting import config_registry, eq2_rows, eq2_table, qa_rows, render_markdown

LLM = {"model": "M", "deployment": "M", "provider": "p", "endpoint": "e", "api": "a", "max_tokens": 1, "temperature": None,
       "temperature_note": "not sent", "attempts": 3, "backoff_s": 2.0, "seed": 0, "seed_use": "x",
       "prompt_head_sha256": "h" * 64, "context_cap": 20}


def _er(f_on, f_off, setting):
    def row(res, ctx, f, n):
        return {"resolver": res, "context": ctx, "rate": 0.0, "n_personas": n, "aa_pw_f": f, "aa_pw_f_ci": [f - .1, f + .1],
                "aa_pw_p": f, "aa_pw_r": f, "aa_bc_f": f}
    rows = lambda n: [row("exact_label", "on", f_on - .2, n), row("llm", "on", f_on, n), row("llm", "off", f_off, n)]
    return {"rows": rows(60), "rows_test": rows(12), "meta": {"llm_config": LLM, "setting": setting, "personas": 60, "n_personas_test": 12}}


def _qa():
    def run(persona, cond, f):
        return {"persona": persona, "condition": cond, "rate": 0.0,
                "results": [{"f1": f, "answerable_by_condition": True, "gold_empty": False}] * 3}
    per = [run(p, c, f) for p in ("p1", "p2", "p3") for c, f in (("none", .3), ("schema+fewshot", .8))]
    per += [run("ex1", c, 0.0) for c in ("none", "schema+fewshot")]  # example persona: must be excluded
    return {"per_persona": per,
            "meta": {"dev_personas": ["ex1"],
                     "sample": {"n": 1500, "split_counts": {"dev": 5, "test": 291}, "seed": 0, "population": 3674, "n_strata": 47,
                                "model_config": {"model": "M", "prompt_template_sha256": "q" * 64, "temperature": None,
                                                 "max_tokens": 4096, "spec": {}}}}}


def _privacy():
    cat = lambda k, n: {"facts": n, "explicit": {"k": k, "n": n}, "owl": {"k": 0, "n": n},
                        "other": {"cq6": {"all": {"k": 3, "n": 3}}, "cq6_precision": {"k": 3, "n": 4}}}
    split = lambda: {"n_personas": 1, "categories": {"condition": cat(2, 10), "b": cat(0, 5)}}
    return {"splits": {"all": split(), "test": split()},
            "llm_privacy_inference": {"all": {"schema": {"all": {"n": 7, "inferred": 0.0, "inferred_ci": [0.0, 0.0]}}},
                                      "test": {"schema": {"all": {"n": 3, "inferred": 0.0, "inferred_ci": [0.0, 0.0]}}}}}


@pytest.fixture
def rows():
    return eq2_rows(_er(.6, .5, "harder"), _er(.5, .5, "masked"), _qa(), _privacy())


def test_every_row_has_n_metric_ci_config(rows):
    assert rows
    for r in rows:
        assert r["n"] and r["metric"] and r["config"] and r["split"] in ("all", "test", "48 evaluation personas")
        assert len(r["ci"]) == 2 and r["ci"][0] <= r["value"] <= r["ci"][1] or r["value"] is None


def test_best_qa_and_er_resolver_chosen(rows):
    qa = [r for r in rows if r["task"].startswith("QA") and r["compact"]]
    assert len(qa) == 1 and "schema+fewshot" in qa[0]["task"] and qa[0]["value"] == pytest.approx(.8)
    er = [r for r in rows if r["task"].startswith("ER") and r["split"] == "test" and r["compact"]]
    assert {r["resolver"] for r in er} == {"llm"}


def test_qa_rows_exclude_example_personas(rows):
    qa = {r["task"]: r for r in rows if r["task"].startswith("QA")}
    assert set(qa) == {"QA none", "QA schema+fewshot"}
    assert all(r["n"] == 9 for r in qa.values())  # 3 evaluation personas x 3 questions; ex1 excluded
    assert qa["QA none"]["value"] == pytest.approx(.3)


def test_qa_rows_fail_fast_without_dev_personas():
    qa = _qa()
    del qa["meta"]["dev_personas"]
    with pytest.raises(SystemExit, match="dev_personas"):
        qa_rows(qa)


def test_privacy_counts(rows):
    p = {(r["task"], r["split"]): r for r in rows if r["task"].startswith("Privacy")}
    assert p[("Privacy: explicit prose mention", "all")]["n"] == 15 and p[("Privacy: explicit prose mention", "all")]["k"] == 2


def test_table_and_markdown(rows):
    t = eq2_table(rows)
    assert t.startswith("\\begin{tabular}") and "\\bottomrule" in t
    md = render_markdown(rows, config_registry(_er(.6, .5, "h"), _er(.5, .5, "m"), _qa()), {"git_commit": "c" * 40})
    assert "Scoring rule" in md and "95%" in md and "temperature" in md.lower()
