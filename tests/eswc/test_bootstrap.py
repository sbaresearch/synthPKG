"""Persona-cluster bootstrap and ER CIs."""
import json

import pytest

from experiments.eswc.lib import bootstrap as B


DATA = {"p1": [1.0, 0.0, 1.0], "p2": [0.0, 0.0], "p3": [1.0], "p4": [0.5, 0.5, 0.5, 1.0]}


def test_deterministic_and_order_independent():
    a = B.cluster_ci(DATA)
    assert a == B.cluster_ci(dict(reversed(list(DATA.items()))))
    wide = {f"p{i}": [(i * 7 % 11) / 10, (i * 3 % 5) / 4] for i in range(30)}
    assert B.cluster_ci(wide) != B.cluster_ci(wide, seed=1)


@pytest.mark.parametrize("stat", ["micro", "macro"])
def test_ci_contains_point_estimate(stat):
    lo, hi = B.cluster_ci(DATA, stat=stat)
    pooled = [x for v in DATA.values() for x in v]
    point = sum(pooled) / len(pooled) if stat == "micro" else sum(sum(v) / len(v) for v in DATA.values()) / len(DATA)
    assert lo <= point <= hi and lo < hi


def test_micro_and_macro_differ_with_unequal_clusters():
    d = {"a": [1.0] * 10, "b": [0.0], "c": [0.0]}
    assert B.cluster_ci(d, alpha=1.0, stat="micro") != B.cluster_ci(d, alpha=1.0, stat="macro")   # medians


def test_degenerate_inputs():
    assert B.cluster_ci({}) == (None, None)
    assert B.cluster_ci({"a": []}) == (None, None)
    assert B.cluster_ci({"a": [0.25, 0.75]}) == pytest.approx((0.5, 0.5))      # one persona: no spread
    assert B.cluster_ci({"a": [1.0], "b": [1.0]}) == (1.0, 1.0)
    with pytest.raises(ValueError):
        B.cluster_ci(DATA, stat="median")


def _p(persona, resolver, f, ctx="on", rate=0.0):
    return {"persona": persona, "resolver": resolver, "context": ctx, "rate": rate,
            "alias_anchored": {"pairwise": [f, f, f], "bcubed": [f, f, f]}}


def test_add_er_cis_rows_and_paired_margin():
    per = [_p(k, "exact_label", 0.5) for k in "abcd"] + [_p(k, "llm", 0.5 + d) for k, d in zip("abcd", (0.1, 0.2, 0.3, 0.4))]
    res = {"rows": [{"resolver": "exact_label", "context": "on", "rate": 0.0},
                    {"resolver": "llm", "context": "on", "rate": 0.0},
                    {"resolver": "llm", "context": "off", "rate": 0.5}], "per_persona": per, "meta": {}}
    out = B.add_er_cis(res)
    llm = out["rows"][1]
    lo, hi = llm["aa_pw_f_ci"]
    assert lo <= 0.75 <= hi and set(llm) >= {"aa_pw_p_ci", "aa_pw_r_ci", "aa_pw_f_ci", "aa_bc_f_ci"}
    assert out["rows"][2]["aa_pw_f_ci"] == [None, None]                    # no persona results for that row
    m = out["er_margins"]["llm_vs_exact_label_on_0"]
    assert m["mean"] == pytest.approx(0.25) and m["n_personas"] == 4
    assert m["ci"][0] <= 0.25 <= m["ci"][1] and m["ci"][0] > 0.09


def test_er_cli(tmp_path):
    per = [_p("a", "exact_label", 0.4), _p("a", "llm", 0.6)]
    src, out = tmp_path / "in.json", tmp_path / "out.json"
    src.write_text(json.dumps({"rows": [{"resolver": "llm", "context": "on", "rate": 0.0}], "per_persona": per, "meta": {}}))
    B.main(["--er", str(src), "--out", str(out)])
    assert json.loads(out.read_text())["rows"][0]["aa_pw_f_ci"] == pytest.approx([0.6, 0.6])
