"""run_qa_eval's per-persona question indexing must survive varying behaviour-question counts."""
from __future__ import annotations

from rdflib import RDF, Graph, Literal, XSD

from experiments.lib.qa import extract_qa, index_questions
from privpkg.namespaces import DATA, PRIVPKG

TEMPLATE_SPARQL = "SELECT ?x WHERE { ?x a <urn:t> }"


def _ann(pid: str, name: str, behaviour_nl: list[str]) -> Graph:
    g = Graph()

    def add(qid, nl, domain):
        q = DATA[qid]
        g.add((q, RDF.type, PRIVPKG["BenchmarkQuestion"]))
        g.add((q, PRIVPKG["nlQuestion"], Literal(nl, lang="en")))
        g.add((q, PRIVPKG["sparqlQuery"], Literal(TEMPLATE_SPARQL, datatype=XSD.string)))
        g.add((q, PRIVPKG["domain"], Literal(domain, datatype=XSD.string)))
        g.add((q, PRIVPKG["answerType"], Literal("string", datatype=XSD.string)))

    add(f"{pid}_qa_0", f"What is {name}'s age?", "identity")
    for n, nl in enumerate(behaviour_nl):
        add(f"{pid}_qa_behaviour_{n}", nl, "behaviour")
    return g


def test_behaviour_questions_labelled_and_keyed_per_persona():
    a = extract_qa(_ann("persona_001", "Ann", [
        "Why does Ann go to Park?", 'Which activities of Ann are explained by "x"?',
        "Which of Ann's rules rules out jazz concerts?"]))
    b = extract_qa(_ann("persona_002", "Bob", ["Why does Bob go to Cafe?"]))
    assert {q["label"] for q in a if q["domain"] == "behaviour"} == {"behaviour"}
    meta: dict = {}
    ca = index_questions(a, "Ann", meta)
    cb = index_questions(b, "Bob", meta)          # fewer behaviour questions: no KeyError
    assert "0" in ca and "0" in cb                # template question shared by index
    assert sum(k.startswith("behaviour_") for k in ca) == 3
    assert sum(k.startswith("behaviour_") for k in cb) == 1
    assert not set(k for k in ca if k.startswith("behaviour_")) & set(cb)
    assert {meta[k]["label"] for k in ca if k.startswith("behaviour_")} == {"behaviour"}
    assert any(k.startswith("behaviour_never_") for k in ca)
