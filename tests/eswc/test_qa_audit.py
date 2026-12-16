"""independent GPT audit of the QA templates (stubbed client, no network)."""
from __future__ import annotations

import json
from collections import Counter

from rdflib import Graph, Literal, URIRef

from privpkg.llm import Completion, model_spec
from scripts import qa_audit as A

SPEC = model_spec({"provider": "azure", "model": "gpt-x", "api": "responses", "deployment": "gpt-x",
                   "endpoint": "https://example.services.ai.azure.com/openai/v1", "api_key_env": "AZURE_API_KEY",
                   "json_mode": True, "reasoning_effort": "low"})
GOLD_SPARQL = "SELECT ?x WHERE { ?p <urn:x> ?x }"
ITEM = {"qid": "persona_001_qa_3", "template_id": "t03", "nl": "What is the health condition of Ana?",
        "answer_type": "string", "gold_query": GOLD_SPARQL, "gold_answer": [[["s", "asthma"]]]}
SUBGRAPH = "@prefix ex: <urn:> .\nex:ana ex:condition 'asthma' ."


def stub(texts, calls):
    def complete(spec, prompt, max_tokens, **kw):
        calls.append(prompt)
        return Completion(texts[min(len(calls) - 1, len(texts) - 1)], 10, 5, "gpt-x", "stop", {})
    return complete


def test_prompt_has_no_sparql():
    p = A.build_prompt(ITEM, SUBGRAPH)
    assert ITEM["nl"] in p and "asthma" in p
    for bad in ("SELECT", "ASK", "WHERE {", GOLD_SPARQL):
        assert bad not in p


def test_parse_error_counted(tmp_path):
    calls = []
    out = [A.audit_item(ITEM, SUBGRAPH, SPEC, tmp_path, complete=stub(["not json", '{"verdict": "maybe"}'], calls)),
           A.audit_item({**ITEM, "qid": "q2", "nl": "Other?"}, SUBGRAPH, SPEC, tmp_path,
                        complete=stub(['{"verdict": "agree", "reason": "ok"}'], calls))]
    assert [o["verdict"] for o in out] == ["parse_error", "agree"]
    assert Counter(o["verdict"] for o in out)["parse_error"] == 1
    assert len(calls) == 2  # no silent retry
    r = out[0]
    assert {"provider", "model", "deployment", "reasoning_effort", "max_tokens", "prompt_sha256",
            "timestamp"} <= set(r)
    assert r["model"] == "gpt-x" and r["reasoning_effort"] == "low"


def test_cache_hit_no_call(tmp_path):
    calls = []
    c = stub(['{"verdict": "agree", "reason": "ok"}'], calls)
    a = A.audit_item(ITEM, SUBGRAPH, SPEC, tmp_path, complete=c)
    b = A.audit_item(ITEM, SUBGRAPH, SPEC, tmp_path, complete=c)
    assert len(calls) == 1 and a["verdict"] == b["verdict"] == "agree" and b["cached"] is True


def _pool():
    items = []
    for t in range(47):
        for p in range(10):
            ans = (p % 3 != 0) if t >= 34 else [[["s", f"v{p}"]]]
            items.append({"qid": f"p{p}_qa_{t}", "template_id": f"t{t:02d}", "persona": f"P{p}",
                          "answer_type": "boolean" if t >= 34 else "string", "gold_answer": ans})
    return items


def test_select_three_per_template():
    sel = A.select_audit_items(_pool(), per_template=3, seed=0)
    assert len(sel) == 141
    assert all(n == 3 for n in Counter(i["template_id"] for i in sel).values())
    assert sel == A.select_audit_items(list(reversed(_pool())), per_template=3, seed=0)
    assert sel != A.select_audit_items(_pool(), per_template=3, seed=1)
    for t in range(34, 47):  # parameterised: both answers present
        got = {i["gold_answer"] for i in sel if i["template_id"] == f"t{t:02d}"}
        assert got == {True, False}


def test_subgraph_excludes_annotations_and_caps():
    g = Graph()
    ana, other = URIRef("urn:ana"), URIRef("urn:other")
    for i in range(500):
        g.add((ana, URIRef(f"urn:p{i}"), Literal(f"v{i}")))
    g.add((other, URIRef("urn:cond"), Literal("asthma")))
    ttl = A.subgraph_turtle(g, "urn:ana", [[["s", "asthma"]]], cap=200)
    assert "asthma" in ttl and len(ttl.splitlines()) <= 200


# ---- evidence excerpt (ASK-false, COUNT, temporal, background) ----
P = "https://w3id.org/synthpkg/data/X/persona_001"
PFX = ("PREFIX schema: <https://schema.org/> PREFIX ex: <urn:ex:> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "
       "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> ")


def _evidence_graph():
    g = Graph()
    me = URIRef(P)
    for i in range(300):   # noise that would flood an alphabetical excerpt
        g.add((me, URIRef(f"urn:ex:a{i:03d}"), Literal(f"noise{i}")))
    g.add((me, URIRef("urn:ex:hasCondition"), URIRef("urn:ex:cond1")))
    g.add((URIRef("urn:ex:cond1"), URIRef("urn:ex:label"), Literal("Asthma")))
    for i in range(4):
        e = URIRef(f"urn:ex:ev{i}")
        g.add((e, URIRef("https://schema.org/attendee"), me))
    ev = URIRef("urn:ex:visit")
    g.add((me, URIRef("urn:ex:hadVisit"), ev))
    g.add((ev, URIRef("https://schema.org/startDate"), Literal("2025-03-14", datatype=URIRef("http://www.w3.org/2001/XMLSchema#date"))))
    g.add((URIRef("urn:ex:asthma"), URIRef("urn:ex:indicatesCondition"), Literal("Asthma")))   # background KG
    g.add((me, URIRef("urn:ex:takes"), URIRef("urn:ex:salbutamol")))
    g.add((URIRef("urn:ex:salbutamol"), URIRef("urn:ex:indicatesCondition"), Literal("Asthma")))
    return g


def _ttl(g, query, answer, nl="", tid=None):
    return A.subgraph_turtle(g, P, answer, gold_query=query, nl=nl, template_id=tid)


def test_evidence_ask_false_includes_pattern_and_named_entity():
    q = f'{PFX} ASK {{ <{P}> ex:hasCondition ?c . ?c ex:label "Migraine" }}'
    ttl = _ttl(_evidence_graph(), q, False)
    assert "hasCondition" in ttl and "Asthma" in ttl      # what the persona has instead
    assert len(ttl.splitlines()) <= 200


def test_evidence_count_has_counted_triples():
    q = f"{PFX} SELECT (COUNT(?e) AS ?n) WHERE {{ ?e schema:attendee <{P}> }}"
    ttl = _ttl(_evidence_graph(), q, [[["n", 4.0]]])
    assert all(f"ev{i}" in ttl for i in range(4))


def test_evidence_temporal_has_date_triple():
    q = f'{PFX} SELECT ?d WHERE {{ <{P}> ex:hadVisit ?v . ?v schema:startDate ?d . FILTER(?d > "2025-01-01"^^xsd:date) }}'
    ttl = _ttl(_evidence_graph(), q, [[["n", 20161.0]]])
    assert "2025-03-14" in ttl


def test_evidence_background_concept_triple_present():
    q = (f"{PFX} ASK {{ <{P}> ex:takes ?m . ?m ex:indicatesCondition ?x }}")
    ttl = _ttl(_evidence_graph(), q, True)
    assert "indicatesCondition" in ttl and "salbutamol" in ttl


def test_evidence_prompt_has_no_sparql():
    q = f'{PFX} ASK {{ <{P}> ex:hasCondition ?c }}'
    ttl = _ttl(_evidence_graph(), q, True)
    p = A.build_prompt({**ITEM, "gold_answer": True}, ttl)
    for bad in ("SELECT", "ASK", "WHERE {", "PREFIX"):
        assert bad not in p


def test_cached_parse_error_is_retried(tmp_path):
    calls = []
    c = stub(["junk", '{"verdict": "agree", "reason": "ok"}'], calls)
    assert A.audit_item(ITEM, SUBGRAPH, SPEC, tmp_path, complete=c)["verdict"] == "parse_error"
    assert A.audit_item(ITEM, SUBGRAPH, SPEC, tmp_path, complete=c)["verdict"] == "agree"
    assert len(calls) == 2


def test_cache_key_depends_on_spec(tmp_path):
    calls = []
    c = stub(['{"verdict": "agree", "reason": "ok"}'], calls)
    A.audit_item(ITEM, SUBGRAPH, SPEC, tmp_path, complete=c)
    other = model_spec({**SPEC.safe_dict(), "reasoning_effort": "high"})
    A.audit_item(ITEM, SUBGRAPH, other, tmp_path, complete=c)
    assert len(calls) == 2


def test_gold_error_items_skipped_and_balance_logged(caplog):
    items = [{"qid": f"q{i}", "template_id": "t49", "persona": f"P{i}", "gold_answer": True} for i in range(5)]
    items.append({"qid": "bad", "template_id": "t49", "persona": "Z", "gold_answer": None, "gold_error": "boom"})
    with caplog.at_level("WARNING", logger="qa_audit"):
        sel = A.select_audit_items(items)
    assert len(sel) == 3 and all(i["qid"] != "bad" for i in sel)
    assert "t49" in caplog.text
