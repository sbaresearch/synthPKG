"""E-QA: schema summary, text-to-SPARQL conditions, gold under removal, affected split, TQA adapter."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from rdflib import RDF, RDFS, Dataset, Graph, Literal, URIRef
from rdflib.namespace import XSD

from experiments.eswc import qa_benchmark as Q
from experiments.eswc.schema_summary import schema_summary
from privpkg.llm import Completion, model_spec
from privpkg.namespaces import NAMED_GRAPHS

PRIV = "https://w3id.org/synthpkg/"
SCHEMA = "https://schema.org/"
DATA = "https://w3id.org/synthpkg/data/AT_student/"
LLMP = "https://w3id.org/llm-persona#"
PERSON = URIRef(DATA + "persona_001")
SPEC = model_spec({"provider": "azure", "model": "DeepSeek-V4-Pro", "api": "chat_completions",
                   "endpoint": "https://example.services.ai.azure.com/openai/v1", "deployment": "DeepSeek-V4-Pro",
                   "api_key_env": "AZURE_API_KEY", "json_mode": False, "max_tokens_parameter": "max_tokens"})


def comp(text: str) -> Completion:
    return Completion(text, 100, 20, "m", "stop", {})


# ---------- schema_summary ----------
def _onto() -> Graph:
    g = Graph()
    for c in ("Transaction", "Unused"):
        g.add((URIRef(PRIV + c), RDF.type, RDFS.Class))
        g.add((URIRef(PRIV + c), RDFS.label, Literal(f"{c} label")))
    for p in ("transactionCategory", "neverUsed"):
        g.add((URIRef(PRIV + p), RDF.type, RDF.Property))
        g.add((URIRef(PRIV + p), RDFS.domain, URIRef(PRIV + "Transaction")))
        g.add((URIRef(PRIV + p), RDFS.range, XSD.string))
    return g


def _obs() -> Graph:
    g = Graph()
    t = URIRef(DATA + "tx1")
    g.add((t, RDF.type, URIRef(PRIV + "Transaction")))
    g.add((t, URIRef(PRIV + "transactionCategory"), Literal("food")))
    return g


def test_schema_summary_lists_used_terms_only():
    s = schema_summary(_onto(), _obs())
    assert "synthpkg:Transaction" in s and "synthpkg:transactionCategory" in s
    assert "Transaction label" in s and "domain" in s.lower()
    assert "Unused" not in s and "neverUsed" not in s


def test_schema_summary_respects_token_budget():
    obs = Graph()
    for i in range(3000):
        obs.add((URIRef(DATA + "s"), URIRef(f"{PRIV}prop{i}"), Literal(i)))
    s = schema_summary(Graph(), obs, max_tokens=500)
    assert len(s) / 4 <= 500


@pytest.fixture(autouse=True)
def _no_gold_gate(monkeypatch):
    """The synthetic questions of these tests have no alt query; the gate is tested in test_qa_gold_check."""
    monkeypatch.setattr(Q, "VERIFY_GOLD", False)


# ---------- fixture: one persona with a full dataset and rate variants ----------
@pytest.fixture
def persona(tmp_path):
    src = tmp_path / "src" / "synthpkg-60" / "G" / "persona_001"
    src.mkdir(parents=True)
    ds = Dataset()
    obs, prv = ds.graph(NAMED_GRAPHS["observed_pkg"]), ds.graph(NAMED_GRAPHS["private_truth"])
    ann = ds.graph(NAMED_GRAPHS["benchmark_annotations"])
    obs.add((PERSON, RDF.type, URIRef(LLMP + "LLMPersona")))
    for i, cat in enumerate(["food", "food", "rent"]):
        t = URIRef(f"{DATA}tx{i}")
        obs.add((t, RDF.type, URIRef(PRIV + "Transaction")))
        obs.add((t, URIRef(PRIV + "transactionCategory"), Literal(cat)))
        obs.add((PERSON, URIRef(PRIV + "hasTransaction"), t))
    q = URIRef(DATA + "persona_001_qa_0")
    ann.add((q, RDF.type, URIRef(PRIV + "BenchmarkQuestion")))
    ann.add((q, URIRef(PRIV + "nlQuestion"), Literal("Which transactions are food?")))
    ann.add((q, URIRef(PRIV + "domain"), Literal("finance")))
    ann.add((q, URIRef(PRIV + "answerType"), Literal("list")))
    ann.add((q, URIRef(PRIV + "sparqlQuery"), Literal(
        "PREFIX synthpkg: <https://w3id.org/synthpkg/> SELECT ?t WHERE { ?t synthpkg:transactionCategory 'food' }")))
    ds.serialize(src / "persona.nq", format="nquads")
    (src.parent / "background_kg.ttl").write_text("")
    bench = tmp_path / "bench"
    var = bench / "qa" / "G" / "persona_001"
    var.mkdir(parents=True)
    full = Graph()
    for t in obs:
        full.add(t)
    reduced = Graph()
    for t in full:
        if t[0] != URIRef(DATA + "tx0"):
            reduced.add(t)
    for pct, g in (("0", full), ("25", reduced), ("50", reduced)):
        d = bench / "incomplete" / pct / "G" / "persona_001"
        d.mkdir(parents=True)
        g.serialize(d / "observed_pkg.ttl", format="turtle")
        if pct != "0":
            (d / "removed.json").write_text(json.dumps([DATA + "tx0"]))
    (var / "evidence.json").write_text(json.dumps(
        {str(q): {"answer": [DATA + "tx0", DATA + "tx1"], "support": [], "evidence_status": "ok"}}))
    return var, src


GOOD = ("```sparql\nSELECT ?t WHERE { ?t synthpkg:transactionCategory 'food' }\n```")


def test_malformed_sparql_is_parse_failure_not_crash(persona, monkeypatch):
    var, src = persona
    monkeypatch.setattr(Q, "complete", lambda *a, **k: comp("```sparql\nSELECT WHERE {{{ \n```"))
    res = Q.run_condition(var, "none", 0.0, SPEC, source_dir=src)
    assert len(res) == 1 and res[0].parse_failure and not res[0].em and res[0].f1 == 0.0


def test_transport_error_is_counted_not_fatal(persona, monkeypatch):
    var, src = persona

    def boom(*a, **k):
        raise ConnectionError("down")
    monkeypatch.setattr(Q, "complete", boom)
    monkeypatch.setattr(Q, "RETRY_BACKOFF_S", 0)
    usage = Q.Usage()
    res = Q.run_condition(var, "schema", 0.0, SPEC, source_dir=src, usage=usage)
    assert usage.llm_errors == 1 and res[0].transport_error and not res[0].parse_failure   # distinct from parse failures
    assert res[0].f1 == 0.0


def test_gold_from_full_graph_under_removal(persona, monkeypatch):
    var, src = persona
    monkeypatch.setattr(Q, "complete", lambda *a, **k: comp(GOOD))
    r0 = Q.run_condition(var, "none", 0.0, SPEC, source_dir=src)[0]
    r50 = Q.run_condition(var, "none", 0.5, SPEC, source_dir=src)[0]
    assert r0.em and r0.f1 == 1.0                      # gold = {tx0, tx1}, full graph
    assert not r50.em and r50.f1 == pytest.approx(2 / 3)   # answerer saw tx1 only, scored against full gold


def test_affected_split_uses_removed_records(persona, monkeypatch):
    var, src = persona
    monkeypatch.setattr(Q, "complete", lambda *a, **k: comp(GOOD))
    assert Q.run_condition(var, "none", 0.0, SPEC, source_dir=src)[0].affected is False
    assert Q.run_condition(var, "none", 0.5, SPEC, source_dir=src)[0].affected is True


def test_prompt_conditions_differ(persona, monkeypatch):
    var, src = persona
    seen = []
    monkeypatch.setattr(Q, "complete", lambda spec, prompt, *a, **k: seen.append(prompt) or comp(GOOD))
    for cond in Q.CONDITIONS:
        Q.run_condition(var, cond, 0.0, SPEC, source_dir=src)
    none, schema, bg = seen
    assert str(PERSON) in none and "Which transactions are food?" in none
    assert "transactionCategory" not in none.split("Question:")[0]
    assert "transactionCategory" in schema and "transactionCategory" in bg


def test_background_loaded_only_for_background_condition(persona, monkeypatch):
    var, src = persona
    (src.parent / "background_kg.ttl").write_text(
        "<http://x/bg> <https://w3id.org/synthpkg/transactionCategory> 'food' .\n")
    monkeypatch.setattr(Q, "complete", lambda *a, **k: comp(GOOD))
    plain = Q.run_condition(var, "schema", 0.0, SPEC, source_dir=src)[0]
    bg = Q.run_condition(var, "schema+background", 0.0, SPEC, source_dir=src)[0]
    assert plain.f1 < 1.0 and bg.f1 == 1.0        # without background the extra row is missing


def test_cache_replays_and_counts_hits(persona, monkeypatch, tmp_path):
    var, src = persona
    calls = []
    monkeypatch.setattr(Q, "complete", lambda *a, **k: calls.append(1) or comp(GOOD))
    u1, u2 = Q.Usage(), Q.Usage()
    Q.run_condition(var, "none", 0.0, SPEC, source_dir=src, usage=u1, cache_dir=tmp_path / "cache")
    Q.run_condition(var, "none", 0.0, SPEC, source_dir=src, usage=u2, cache_dir=tmp_path / "cache")
    assert len(calls) == 1 and u1.cache_hits == 0 and u2.cache_hits == 1 and u2.tokens_in == 0


def test_excluded_personas_fail_fast(tmp_path):
    from types import SimpleNamespace
    d = tmp_path / "bench" / "qa" / "G" / "persona_001"
    a = SimpleNamespace(persona_dirs=[d], personas="all")
    with pytest.raises(SystemExit):
        Q.select_personas(a, ["G/persona_001"])
    assert Q.select_personas(a, []) == [d]


def test_evaluator_default_is_all_personas(tmp_path):
    from types import SimpleNamespace
    assert Q.build_parser().parse_args(["--out", "x"]).personas == "all"
    for g in "ABCDE":
        (tmp_path / "src" / "synthpkg-60" / g / "persona_001").mkdir(parents=True)
        (tmp_path / "src" / "synthpkg-60" / g / "persona_001" / "persona.nq").write_text("")
        (tmp_path / "bench" / "qa" / g / "persona_001").mkdir(parents=True)
    a = SimpleNamespace(persona_dirs=None, personas="all", collections=tmp_path / "src", benchmark=tmp_path / "bench")
    assert [d.parent.name for d in Q.select_personas(a, [])] == list("ABCDE")
    a.personas = "test"
    assert 0 < len(Q.select_personas(a, [])) < 5


def test_tqa_adapter_questions_from_full_answerer_sees_reduced(persona, monkeypatch):
    var, src = persona
    seen = {}

    def gen(o, cfg, seed=None):
        seen["gen_triples"] = len(o.observed)
        return ["q"]

    def ans(o, questions, llm, cfg, answerer_model=None):
        seen["ans_triples"] = len(o.observed)
        seen["dir"] = o.persona_dir
        return {"q": {"category": "c", "abstention": False, "gold": ["a"], "pred": ["a"], "parse_ok": True}}
    monkeypatch.setattr(Q, "generate_questions", gen)
    monkeypatch.setattr(Q, "answer_persona", ans)
    out = Q.run_tqa(var, src, 0.5, llm=None, cfg={}, spec=SPEC, work_dir=var.parent / "tqa")
    assert seen["gen_triples"] > seen["ans_triples"]
    assert out["f1"] == 1.0 and out["parse_failures"] == 0.0


def test_answerable_flag_and_group_oracle(persona, monkeypatch):
    var, src = persona
    (src.parent / "background_kg.ttl").write_text(
        "<http://x/bg> <https://w3id.org/synthpkg/transactionCategory> 'food' .\n")
    monkeypatch.setattr(Q, "complete", lambda *a, **k: comp(GOOD))
    plain = Q.run_condition(var, "schema", 0.0, SPEC, source_dir=src)[0]
    bg = Q.run_condition(var, "schema+background", 0.0, SPEC, source_dir=src)[0]
    assert not plain.answerable_by_condition and bg.answerable_by_condition   # gold needs the background row
    assert plain.oracle_f1 < 1.0 and bg.oracle_f1 == 1.0


def test_aggregate_answerable_subset_and_paired_delta():
    def res(qid, f1, ans):
        return dict(qid=qid, domain="finance", cross_domain=False, em=f1 == 1, f1=f1, parse_failure=False,
                    abstained=False, answerable_by_condition=ans, oracle_f1=1.0 if ans else 0.0)
    runs = [{"persona": "p", "condition": "schema", "rate": 0.0, "results": [res("a", 1.0, True), res("b", 1.0, True), res("c", 0.0, False)]},
            {"persona": "p", "condition": "schema", "rate": 0.5, "results": [res("a", 0.5, True), res("b", 1.0, True), res("c", 1.0, False)]}]
    r0, r5 = [r for r in Q.aggregate(runs) if r["condition"] == "schema"]
    assert r0["n_answerable"] == 2 and r0["f1_single"] == 1.0 and r0["n_unanswerable_single"] == 1
    assert r5["delta_f1_vs_rate0"] == pytest.approx(-0.25) and r5["n_delta"] == 2   # unanswerable c excluded
    assert "delta_f1_vs_rate0" not in r0


def test_background_required_counts(persona):
    var, src = persona
    assert Q._background_required(src)["answer_differs_without_background"] == []
    (src.parent / "background_kg.ttl").write_text(
        "<http://x/bg> <https://w3id.org/synthpkg/transactionCategory> 'food' .\n")
    Q._gold.cache_clear(); Q._background_required.cache_clear()
    assert Q._background_required(src)["answer_differs_without_background"] == ["persona_001_qa_0"]


def test_schema_summary_is_deterministic_under_ties():
    obs = Graph()
    for name in ("b", "a", "d", "c"):
        obs.add((URIRef(DATA + "s"), URIRef(PRIV + name), Literal(1)))
        obs.add((URIRef(DATA + "s"), RDF.type, URIRef(PRIV + name.upper())))
    lines = schema_summary(Graph(), obs).splitlines()
    assert [l.split()[1] for l in lines] == sorted(l.split()[1] for l in lines[:4]) + sorted(l.split()[1] for l in lines[4:])


def test_transient_transport_error_is_retried(persona, monkeypatch):
    var, src = persona
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("blip")
        return comp(GOOD)
    monkeypatch.setattr(Q, "complete", flaky)
    monkeypatch.setattr(Q, "RETRY_BACKOFF_S", 0)
    usage = Q.Usage()
    res = Q.run_condition(var, "schema", 0.0, SPEC, source_dir=src, usage=usage)
    assert calls["n"] == 3 and usage.llm_errors == 0 and not res[0].transport_error and not res[0].parse_failure


def _res(qid, f1, *, empty=False, ans=True, parse=False, transport=False):
    return dict(qid=qid, domain="finance", cross_domain=False, em=f1 == 1, f1=f1, parse_failure=parse,
                abstained=False, answerable_by_condition=ans, oracle_f1=1.0, gold_empty=empty, transport_error=transport)


def test_aggregate_nonempty_gold_view_and_error_split():
    runs = [{"persona": "p", "condition": "none", "rate": 0.0,
             "results": [_res("a", 1.0, empty=True), _res("b", 1.0), _res("c", 0.0), _res("d", 0.0, parse=True),
                         _res("e", 0.0, transport=True)]},
            {"persona": "p", "condition": "none", "rate": 0.5,
             "results": [_res("a", 1.0, empty=True), _res("b", 0.5), _res("c", 0.0), _res("d", 0.0, parse=True),
                         _res("e", 0.0, transport=True)]}]
    r0, r5 = Q.aggregate(runs)
    assert r0["n_answerable"] == 5 and r0["n_nonempty"] == 4 and r0["n_gold_empty"] == 1
    assert r0["f1_answerable"] == pytest.approx(0.4) and r0["f1_nonempty"] == pytest.approx(0.25)
    assert r0["f1_single_ne"] == pytest.approx(0.25) and r0["em_single_ne"] == pytest.approx(0.25)
    assert r0["parse_failures"] == 1 and r0["transport_errors"] == 1
    assert r5["delta_f1_vs_rate0_ne"] == pytest.approx(-0.125) and r5["n_delta_ne"] == 4


def test_reaggregate_rebuilds_rows_without_llm_calls(tmp_path):
    runs = [{"persona": "p", "condition": "none", "rate": 0.0, "results": [_res("b", 1.0), _res("a", 1.0, empty=True)]}]
    src = tmp_path / "in.json"
    src.write_text(json.dumps({"rows": [], "tqa_rows": [], "per_persona": runs, "tqa": [], "meta": {"model": "m", "table_note": "x"}}))
    out, tab = tmp_path / "out.json", tmp_path / "t.tex"
    res = Q.reaggregate(src, out, tab)
    assert res["rows"][0]["n_nonempty"] == 1 and json.loads(out.read_text())["rows"][0]["f1_nonempty"] == 1.0
    assert res["meta"]["model"] == "m" and "reaggregated" in res["meta"]
    assert "n_{ne}" in tab.read_text() or "non-empty" in tab.read_text()


def test_gold_gate_drops_questions_without_independent_query(persona, monkeypatch):
    _, src = persona
    Q._gold.cache_clear()
    assert len(Q._gold(src)[1]) == 1          # gate off: the synthetic question is kept
    monkeypatch.setattr(Q, "VERIFY_GOLD", True)
    Q._gold.cache_clear()
    assert Q._gold(src)[1] == []              # its wording has no alt query: cannot be verified, dropped


# ---------- R2: booleans are answers, baselines, CIs ----------
def test_boolean_false_gold_is_not_empty_and_new_fields(persona, monkeypatch):
    var, src = persona
    q = {"qid": "persona_001_qa_49", "nl": "Did I never buy food?", "domain": "finance", "answer_type": "boolean",
         "label": "single", "sparql": "PREFIX synthpkg: <https://w3id.org/synthpkg/> ASK { ?s synthpkg:nonexistent ?o }"}
    monkeypatch.setattr(Q, "_gold", lambda source_dir: ("iri", [q], {q["qid"]: False}))
    monkeypatch.setattr(Q, "complete", lambda *a, **k: comp("```sparql\nASK { ?s synthpkg:nonexistent ?o }\n```"))
    r = Q.run_condition(var, "none", 0.0, SPEC, source_dir=src)[0]
    assert r.gold is False and not r.gold_empty and r.em and r.abstained     # a False ASK is an answer; abstained unchanged
    assert r.template_id == "t49" and r.answer_type == "boolean" and r.answerable_by_condition


def test_select_gold_is_stored_as_sorted_rows_and_empty_select_stays_empty(persona, monkeypatch):
    var, src = persona
    monkeypatch.setattr(Q, "complete", lambda *a, **k: comp(GOOD))
    r = Q.run_condition(var, "none", 0.0, SPEC, source_dir=src)[0]
    assert r.gold == [[f"{DATA}tx0"], [f"{DATA}tx1"]] and not r.gold_empty
    assert Q._norm_gold(frozenset()) == [] and Q._decode_gold([]) == frozenset()


def test_old_qaresult_json_still_loads():
    r = Q.QAResult(**dict(qid="a", domain="d", cross_domain=False, em=True, f1=1.0, parse_failure=False, abstained=False))
    assert r.template_id == "" and r.answer_type == "" and r.gold is None


def _g(qid, tpl, gold, f1, atype=None, **kw):
    atype = atype or ("boolean" if isinstance(gold, bool) else "list")
    return dict(qid=qid, domain="finance", cross_domain=False, em=f1 == 1.0, f1=f1, parse_failure=False, abstained=False,
                answerable_by_condition=True, oracle_f1=1.0, gold_empty=False, template_id=tpl, answer_type=atype, gold=gold, **kw)


def _runs(cond="schema", rate=0.0):
    ps = {"d1": [_g("A", "t01", True, 1.0), _g("B", "t02", False, 0.0), _g("C", "t03", [["x"]], 0.5)],
          "t1": [_g("D", "t01", True, 1.0), _g("E", "t02", False, 1.0), _g("F", "t03", [["y"]], 0.0)],
          "t2": [_g("H", "t03", [["y"]], 0.0)]}
    return [{"persona": p, "condition": cond, "rate": rate, "results": rs} for p, rs in ps.items()]


def test_baselines_and_boolean_metrics_hand_computed():
    row, = Q.aggregate(_runs(), dev_personas=["d1"])
    assert row["n_nonempty"] == 7 and row["n_bool"] == 4 and row["n_bool_yes"] == 2 and row["bool_yes_share"] == 0.5
    assert row["bool_acc"] == pytest.approx(0.75)                                   # A, D, E right; B wrong
    assert row["base_const_yes_f1"] == pytest.approx(2 / 7)                         # non-boolean questions score 0
    assert row["base_const_yes_bool_acc"] == 0.5 and row["base_const_no_bool_acc"] == 0.5
    # majority fitted on d1 only: t01 True, t02 False, t03 [["x"]] -> right on A, B, C, D, E; wrong on F, H
    assert row["base_majority_f1"] == pytest.approx(5 / 7) and row["base_majority_bool_acc"] == 1.0
    assert row["base_majority_fit"] == "dev"
    assert row["f1_nonbool_ne"] == pytest.approx((0.5 + 0 + 0) / 3)
    # fitted on all personas the t03 majority becomes [["y"]]
    row_all, = Q.aggregate(_runs())
    assert row_all["base_majority_fit"] == "all" and row_all["base_majority_f1"] == pytest.approx(6 / 7)


def test_majority_tie_prefers_lexicographically_smallest_and_unseen_template_is_empty():
    runs = _runs()
    runs[0]["results"].append(_g("Z", "t99", [["a"]], 0.0))                         # template only in d1
    runs[1]["results"].append(_g("Y", "t42", [["a"]], 0.0))                         # template unseen on dev
    row, = Q.aggregate(runs, dev_personas=["d1"])
    assert row["base_majority_f1"] == pytest.approx(6 / 9)                          # Z right; Y predicted empty -> 0
    tie = [{"persona": p, "condition": "schema", "rate": 0.0, "results": [_g("q", "t01", g, 0.0)]}
           for p, g in (("d1", True), ("d2", False))]
    t, = Q.aggregate(tie, dev_personas=["d1", "d2"])
    assert t["base_majority_bool_acc"] == 0.5 and t["bool_yes_share"] == 0.5        # tie -> "false" < "true": predicts False


def test_bool_questions_are_in_headline_and_ci_fields_present():
    row, = Q.aggregate(_runs(), dev_personas=["d1"])
    assert row["n_nonempty"] == row["n_answerable"] == 7
    for k in ("f1_nonempty", "em_nonempty", "f1_single_ne", "f1_nonbool_ne", "f1_answerable", "bool_acc",
              "base_const_yes_f1", "base_majority_f1"):
        lo, hi = row[f"{k}_ci"]
        assert lo <= row[k] <= hi, k
    assert row["f1_cross_ne_ci"] == [None, None]
    assert "delta_f1_vs_rate0_ne_ci" not in row


def test_delta_ci_and_fewshot_rows_in_order():
    runs = _runs() + _runs(rate=0.5)
    for x in runs[3:]:
        for r in x["results"]:
            r["f1"] = max(0.0, r["f1"] - 0.5)
    runs += _runs(cond="schema+fewshot") + _runs(cond="none")
    rows = Q.aggregate(runs, dev_personas=["d1"])
    assert [(r["condition"], r["rate"]) for r in rows] == [("none", 0.0), ("schema", 0.0), ("schema", 0.5), ("schema+fewshot", 0.0)]
    d = rows[2]
    lo, hi = d["delta_f1_vs_rate0_ne_ci"]
    assert lo <= d["delta_f1_vs_rate0_ne"] <= hi and d["delta_f1_vs_rate0_ne"] < 0


def test_reaggregate_old_format_without_new_fields(tmp_path):
    old = [dict(qid=q, domain="finance", cross_domain=False, em=True, f1=1.0, parse_failure=False, abstained=False,
                answerable_by_condition=True, oracle_f1=1.0) for q in "ab"]
    src = tmp_path / "old.json"
    doc = {"rows": [], "tqa_rows": [], "tqa": [], "meta": {"model": "m"},
           "per_persona": [{"persona": "p", "condition": "schema", "rate": 0.0, "results": old}]}
    src.write_text(json.dumps(doc))
    r = Q.reaggregate(src, tmp_path / "o.json", tmp_path / "t.tex")["rows"][0]
    assert r["f1_nonempty"] == 1.0 and r["bool_acc"] is None and r["n_bool"] == 0 and r["base_const_yes_f1"] is None
    doc["meta"]["dev_personas"] = ["p"]
    src.write_text(json.dumps(doc))
    assert Q.reaggregate(src, tmp_path / "o3.json")["rows"][0]["base_majority_fit"] == "dev"


def test_test_split_rows_fit_majority_out_of_sample():
    # scored on t1/t2 only; majority still fitted on d1 (not on the scored personas)
    row, = Q.aggregate(_runs(), dev_personas=["d1"], personas=["t1", "t2"])
    assert row["n_personas"] == 2 and row["n_nonempty"] == 4
    # d1 majority: t01 True, t02 False, t03 [["x"]] -> right on D, E; wrong on F, H
    assert row["base_majority_f1"] == pytest.approx(2 / 4) and row["base_majority_fit"] == "dev"


def test_privacy_inference_rates_per_category():
    def w(qid, tpl, em):
        return {**_g(qid, tpl, True, 1.0 if em else 0.0), "answerable_by_condition": False}
    runs = []
    for cond in ("schema+background", "schema"):
        runs.append({"persona": "p1", "condition": cond, "rate": 0.0,
                     "results": [w("a", "t00", cond == "schema+background"), w("b", "t05", False),
                                 _g("c", "t01", True, 1.0)]})
        runs.append({"persona": "p2", "condition": cond, "rate": 0.0, "results": [w("a", "t49", False)]})
    pi = Q.privacy_inference(runs)
    assert pi["schema+background"]["condition"]["n"] == 2 and pi["schema+background"]["condition"]["inferred"] == 0.5
    assert pi["schema+background"]["all"]["n"] == 3 and pi["schema"]["all"]["inferred"] == 0.0
    assert pi["schema+background"]["salary"]["inferred"] == 0.0
    assert Q.privacy_inference(runs, personas=["p2"])["schema"]["all"]["n"] == 1
    runs[0]["results"].append(w("z", "t77", False))
    with pytest.raises(ValueError, match="t77"):
        Q.privacy_inference(runs)
