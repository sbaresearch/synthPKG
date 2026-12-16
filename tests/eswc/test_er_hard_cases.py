"""ER hard cases: name variants and homonyms in the alias view; IRIs and gold untouched, deterministic per seed."""
from __future__ import annotations

from rdflib import RDF, Graph, Literal, URIRef
from rdflib.compare import isomorphic

from experiments.eswc import er_resolvers as R
from experiments.eswc.er_benchmark import _views, build_instance
from experiments.eswc.er_hard_cases import FOAF_NAME, apply_hard_cases, variant_ops
from experiments.eswc.variants import record_subjects

D = "https://w3id.org/synthpkg/data/AT_student/"
FOAF = "http://xmlns.com/foaf/0.1/"
PRIV = "https://w3id.org/synthpkg/"
SCHEMA = "https://schema.org/"
NAMES = ["Anna Maier", "Georg Vogler", "Jannik Schüller", "Katharina Bauer", "Lena Hofer", "Matthias Gruber",
         "Sofia Schnabl", "Paul Wagner", "Dr. Milan Varga", "Thomas Huber"]


def toy_view() -> Graph:
    g = Graph()
    me = URIRef(D + "persona_001")
    g.add((me, RDF.type, URIRef("https://w3id.org/llm-persona#LLMPersona")))
    g.add((me, RDF.type, URIRef(FOAF + "Person")))
    for i, name in enumerate(NAMES):
        c = URIRef(D + f"persona_001_contact_{i}")
        g.add((c, RDF.type, URIRef(FOAF + "Person")))
        g.add((c, FOAF_NAME, Literal(name)))
        for suf in ("__comm", "__cal"):
            g.add((URIRef(str(c) + suf), RDF.type, URIRef(FOAF + "Person")))
        for k in range(2):
            call = URIRef(D + f"persona_001_call_{i}_{k}")
            g.add((call, RDF.type, URIRef(PRIV + "CallEvent")))
            g.add((call, URIRef(PRIV + "callWith"), URIRef(str(c) + "__comm")))
            g.add((call, URIRef(PRIV + "contactName"), Literal(name)))
        ev = URIRef(D + f"persona_001_event_{i}")
        g.add((ev, RDF.type, URIRef(SCHEMA + "Event")))
        g.add((ev, URIRef(SCHEMA + "attendee"), URIRef(str(c) + "__cal")))
        g.add((ev, URIRef(SCHEMA + "name"), Literal(f"Lunch with {name.split()[-2]}")))
    return g


def test_deterministic_per_seed():
    a, b = toy_view(), toy_view()
    ra, rb = apply_hard_cases(a, 7), apply_hard_cases(b, 7)
    assert ra == rb and isomorphic(a, b)
    c = toy_view()
    assert apply_hard_cases(c, 8) != ra


def test_iris_records_and_gold_unchanged():
    g = toy_view()
    before_nodes = {n for t in g for n in (t[0], t[2]) if isinstance(n, URIRef)}
    gold, recs = build_instance(g).gold, record_subjects(g)
    apply_hard_cases(g, 3)
    assert {n for t in g for n in (t[0], t[2]) if isinstance(n, URIRef)} == before_nodes
    assert build_instance(g).gold == gold and record_subjects(g) == recs


def test_homonyms_make_exact_label_merge_different_people():
    g = toy_view()
    rep = apply_hard_cases(g, 3)
    kinds = [h["kind"] for h in rep["homonyms"]]
    assert kinds.count("same_name") == 2 and kinds.count("similar_name") == 2
    same = next(h for h in rep["homonyms"] if h["kind"] == "same_name")
    y, x = URIRef(same["contact"]), URIRef(same["shares_with"])
    assert set(g.objects(y, FOAF_NAME)) == set(g.objects(x, FOAF_NAME))
    inst = build_instance(g)
    pred = R.exact_label(inst, use_context=False)
    assert pred[x] == pred[y] and inst.gold[x] != inst.gold[y]          # a false merge
    sim = next(h for h in rep["homonyms"] if h["kind"] == "similar_name")
    assert sim["renamed_to"] != sim["shares_with_name"]
    assert sim["renamed_to"].split()[0] == sim["shares_with_name"].split()[0]


def test_variants_make_exact_label_miss():
    g = toy_view()
    rep = apply_hard_cases(g, 3)
    assert rep["n_variant_aliases"] >= 1
    inst = build_instance(g)
    v = _views(R.exact_label(inst, use_context=False), inst)["alias_anchored"]["pairwise"]
    assert v[1] < 1.0                                                     # recall below 1: some aliases missed
    for var in rep["variants"]:
        assert inst.labels[URIRef(var["alias"])] == [var["to"]]


def test_variant_ops():
    ops = variant_ops("Dr. Milan Varga", ["Huber"])
    assert ops["initial"] == "Dr. M. Varga" and ops["surname_change"] == "Dr. Milan Huber"
    assert variant_ops("Jannik Schüller", [])["transliteration"] == "Jannik Schueller"
    assert variant_ops("Thomas Huber", [])["nickname"] == "Tom Huber"
    assert variant_ops("Katharina Bauer", [])["typo"] == "Katharina Baeur"
    assert variant_ops("Lena Hofer", [])["surname_first"] == "Hofer, Lena"
