"""Few-shot answerer: example selection, dev-only pool, prompt layout (zero-shot prompts must not change)."""
from __future__ import annotations

import json

import pytest

from experiments.eswc import qa_benchmark as Q
from privpkg.generator.qa_benchmark import PARAM_OF, template_family, template_id
from tests.eswc.test_qa_benchmark import SPEC, _no_gold_gate, comp, persona  # noqa: F401  (fixtures)

NEG, BASE = next(iter(PARAM_OF.items()))
IRI = "https://w3id.org/synthpkg/data/milestone1/persona_001"


def _e(persona, qid, tid, nl, sparql="PREFIX a: <http://a/>\nASK { ?s a:p ?o }"):
    return {"persona": persona, "qid": qid, "template_id": tid, "nl": nl, "sparql": sparql}


POOL = [
    _e("G/me", "q1", "t01", "Which transactions are food?"),                       # same persona
    _e("G/o1", "q2", "t01", "Which transactions are food today?"),
    _e("G/o2", "q3", "t01", "Which transactions are food?"),                       # same family as q2, better score
    _e("G/o1", "q4", BASE, "Did I buy food at the market?"),
    _e("G/o2", "q5", NEG, "Did I not buy food at the market?"),                     # same family as q4
    _e("G/o1", "q6", "t02", "Who are my contacts?"),
    _e("G/o1", "q7", "t03", "What is the weather like in the city?"),
    _e("G/o1", "q8", "t04", "food food"),
]
QUESTION = {"qid": "persona_001_qa_01", "domain": "finance", "template_id": "t01", "nl": "Which transactions are food?"}


def test_family_of_negative_is_its_base():
    assert template_family(NEG) == BASE and template_family("t01") == "t01"


def test_select_excludes_same_persona_and_same_family():
    ex = Q.select_examples(QUESTION, "G/me", POOL, k=10)
    assert all(e["persona"] != "G/me" for e in ex)
    assert all(template_family(e["template_id"]) != "t01" for e in ex)          # the question's own family is out
    fams = [template_family(e["template_id"]) for e in ex]
    assert len(fams) == len(set(fams)) == len([f for f in set(template_family(p["template_id"]) for p in POOL) if f != "t01"])


def test_select_picks_k_distinct_families_most_similar_first_and_is_deterministic():
    q = {**QUESTION, "template_id": "t09", "nl": "Did I buy food at the market?"}
    ex = Q.select_examples(q, "G/me", POOL, k=3)
    assert len(ex) == 3 and len({template_family(e["template_id"]) for e in ex}) == 3
    assert ex[0]["qid"] in {"q2", "q3", "q4", "q5"}
    assert ex == Q.select_examples(q, "G/me", list(reversed(POOL)), k=3)       # order of the pool is irrelevant
    # base and negative count as one family: only one of q4/q5 may appear, the higher-scoring one (q4: identical wording)
    assert sum(e["qid"] in ("q4", "q5") for e in ex) == 1 and "q4" in {e["qid"] for e in ex}


def test_tie_break_is_family_persona_qid():
    pool = [_e("G/b", "q2", "t05", "alpha beta"), _e("G/a", "q9", "t05", "alpha beta"), _e("G/a", "q1", "t04", "alpha beta")]
    ex = Q.select_examples({"qid": "x_qa_01", "domain": "d", "template_id": "t01", "nl": "alpha beta"}, "G/me", pool, k=2)
    assert [e["qid"] for e in ex] == ["q1", "q9"]


def test_fewshot_pool_reads_given_personas_and_refuses_forbidden(tmp_path):
    for k, nl in (("G/a", "one"), ("G/b", "two")):
        d = tmp_path / k
        d.mkdir(parents=True)
        (d / "qa_questions.json").write_text(json.dumps([{"qid": f"{k}_qa_01", "template_id": "t01", "nl": nl, "gold_query": "ASK {}"}]))
    pool = Q.fewshot_pool(tmp_path, ["G/a", "G/b"])
    assert [(p["persona"], p["nl"], p["sparql"], p["template_id"]) for p in pool] == [
        ("G/a", "one", "ASK {}", "t01"), ("G/b", "two", "ASK {}", "t01")]
    with pytest.raises(ValueError, match="G/b"):
        Q.fewshot_pool(tmp_path, ["G/a", "G/b"], forbidden=["G/b", "G/z"])


def test_dev_pool_uses_dev_split_and_fails_if_it_overlaps_test(tmp_path, monkeypatch):
    for k in ("G/a", "G/b"):
        d = tmp_path / "qa" / k
        d.mkdir(parents=True)
        (d / "qa_questions.json").write_text(json.dumps([{"qid": f"{k}_qa_01", "template_id": "t01", "nl": "n", "gold_query": "ASK {}"}]))
    split = {"dev": ["G/a"], "test": ["G/b"]}
    monkeypatch.setattr(Q, "select_persona_dirs", lambda coll, cid, which: [tmp_path / "x" / k for k in split[which]])
    monkeypatch.setattr(Q, "persona_key_of", lambda d: "/".join(d.parts[-2:]))
    assert [p["persona"] for p in Q.dev_fewshot_pool(tmp_path, tmp_path / "qa")] == ["G/a"]
    split["test"] = ["G/a", "G/b"]
    with pytest.raises(ValueError, match="G/a"):
        Q.dev_fewshot_pool(tmp_path, tmp_path / "qa")


def _old_build_prompt(condition, persona_iri, question, summary):
    """Frozen copy of the pre-few-shot prompt builder (cache keys depend on these exact bytes)."""
    from experiments.eswc.schema_summary import PREFIXES
    pl = "\n".join(f"  {p}: <{ns}>" for p, ns in PREFIXES.items())
    parts = [f"You are given an RDF personal knowledge graph. Prefixes:\n{pl}", f"The person of interest is the IRI <{persona_iri}>."]
    if summary is not None:
        parts.append("Schema of the graph (the classes and properties in use, with labels, domain and range):\n" + summary)
    parts.append("Write a single SPARQL query that answers the question. Use the prefixes above and the IRI "
                 "of the person. Return ONLY the SPARQL query inside a ```sparql code block, no explanation.\n\n"
                 f"Question: {question}")
    return "\n\n".join(parts)


@pytest.mark.parametrize("summary", [None, "SUMMARY LINE"])
def test_zero_shot_prompt_is_byte_identical(summary):
    assert Q.build_prompt("schema", IRI, "How many?", summary) == _old_build_prompt("schema", IRI, "How many?", summary)
    assert Q.build_prompt("schema", IRI, "How many?", summary, examples=None) == _old_build_prompt("schema", IRI, "How many?", summary)


def test_fewshot_prompt_block_strips_prefixes_and_precedes_question():
    ex = [_e("G/o1", "q1", "t02", "Who is X?", "PREFIX a: <http://a/>\nPREFIX b: <http://b/>\nSELECT ?x WHERE { ?x a:p ?y }")]
    p = Q.build_prompt("schema+fewshot", IRI, "Who is Y?", "S", examples=ex)
    block = "Examples (questions about other persons, each with a correct SPARQL query):\n\nQuestion: Who is X?\n```sparql\nSELECT ?x WHERE { ?x a:p ?y }\n```"
    assert block in p and "PREFIX a:" not in p.split("Examples")[1]
    assert p.index("Schema of the graph") < p.index(block) < p.rindex("Question: Who is Y?")
    assert p.endswith("Question: Who is Y?")


def test_run_condition_fewshot_needs_pool_and_uses_it(persona, monkeypatch):
    var, src = persona
    prompts = []
    monkeypatch.setattr(Q, "complete", lambda spec, prompt, mt: prompts.append(prompt) or comp("```sparql\nSELECT ?t WHERE { ?t synthpkg:transactionCategory 'food' }\n```"))
    with pytest.raises(ValueError, match="pool"):
        Q.run_condition(var, "schema+fewshot", 0.0, SPEC, source_dir=src)
    pool = [_e("G/other", "o1", "t07", "Which payments are rent?", "PREFIX synthpkg: <x:>\nSELECT ?t WHERE { ?t synthpkg:cat 'rent' }")]
    rs = Q.run_condition(var, "schema+fewshot", 0.0, SPEC, source_dir=src, fewshot_pool=pool)
    assert rs[0].f1 == 1.0 and rs[0].template_id == "t00"
    assert "Which payments are rent?" in prompts[0] and "Schema of the graph" in prompts[0]
    prompts.clear()
    Q.run_condition(var, "schema", 0.0, SPEC, source_dir=src, fewshot_pool=pool)           # zero-shot ignores the pool
    assert "Examples (" not in prompts[0]


def test_fewshot_conditions_constants():
    assert Q.FEWSHOT_CONDITIONS == ("schema+fewshot", "schema+background+fewshot") and Q.K_SHOT == 3
