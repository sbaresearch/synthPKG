import re
import json
import pytest

from rdflib import RDF, Dataset, Literal, URIRef
from rdflib.namespace import XSD

from experiments.eswc import gold_check as gc
from privpkg.namespaces import NAMED_GRAPHS

PRIV = "https://w3id.org/synthpkg/"
SCH = "https://schema.org/"
D = "https://w3id.org/synthpkg/data/AT_student/"
DOMAINS = [("health", "string"), ("health", "integer"), ("finance", "decimal"),
           ("calendar", "boolean"), ("contacts", "integer")]
STORED = "SELECT ?v WHERE { <%spersona_001> <%sprice> ?v }" % (D, SCH)


def _make(tmp_path):
    coll = tmp_path / "coll"
    key = "AT_x/persona_001"
    pdir = coll / "synthpkg-60" / key
    pdir.mkdir(parents=True)
    ds = Dataset()
    obs = ds.graph(NAMED_GRAPHS["observed_pkg"])
    obs.add((URIRef(D + "persona_001"), URIRef(SCH + "price"), Literal("10.0000001", datatype=XSD.decimal)))
    ann = ds.graph(NAMED_GRAPHS["benchmark_annotations"])
    for i, (dom, at) in enumerate(DOMAINS * 3):
        q = URIRef(f"{D}persona_001_qa_{i}")
        ann.add((q, RDF.type, URIRef(PRIV + "BenchmarkQuestion")))
        ann.add((q, URIRef(PRIV + "nlQuestion"), Literal(f"Question {i}?")))
        ann.add((q, URIRef(PRIV + "sparqlQuery"), Literal(STORED + f" # SECRET{i}")))
        ann.add((q, URIRef(PRIV + "domain"), Literal(dom)))
        ann.add((q, URIRef(PRIV + "answerType"), Literal(at)))
    ds.serialize(pdir / "persona.nq", format="nquads")
    return coll


def test_sample_stratified_covers_every_domain(tmp_path):
    coll = _make(tmp_path)
    items = gc.sample_questions(coll, "all", n=6, seed=1)
    assert len(items) == 6
    assert {i["domain"] for i in items} == {d for d, _ in DOMAINS}
    assert gc.sample_questions(coll, "all", n=6, seed=1) == items
    assert len(gc.sample_questions(coll, "all", n=100)) == 15
    with pytest.raises(ValueError):
        gc.sample_questions(coll, "validation", n=5)  # "train" is a valid persona set since the train+dev majority fit


def test_packets_never_contain_stored_sparql(tmp_path):
    coll = _make(tmp_path)
    items = gc.sample_questions(coll, "all", n=5)
    paths = gc.write_task_packet(items, tmp_path / "packets")
    assert len(paths) == 5
    for p in paths:
        t = p.read_text()
        assert "SECRET" not in t and STORED not in t and "persona_001>" not in t
        assert "<PERSON>" in t and "synthpkg:" in t
    assert any(i["nlQuestion"] in paths[0].read_text() for i in items)


def test_compare_agreement_tolerance_and_disagreement(tmp_path):
    coll = _make(tmp_path)
    items = gc.sample_questions(coll, "all", n=4)
    ind = tmp_path / "ind"
    ind.mkdir()
    q = "SELECT ?x WHERE { <PERSON> <https://schema.org/price> ?x }"
    (ind / f"{items[0]['qid']}.rq").write_text(q)                        # agree
    (ind / f"{items[1]['qid']}.rq").write_text(                           # within 1e-6
        "SELECT (xsd:decimal(10.0) AS ?x) WHERE { }")
    (ind / f"{items[2]['qid']}.rq").write_text(                           # differs
        "SELECT (xsd:decimal(11) AS ?x) WHERE { }")
    (ind / f"{items[3]['qid']}.rq").write_text("NOT SPARQL")             # error
    res = gc.compare(items, ind, coll)
    assert res["n_agree"] == 2 and res["n_compared"] == 4
    bad = {d["qid"]: d for d in res["disagreements"]}
    assert set(bad) == {items[2]["qid"], items[3]["qid"]}
    assert bad[items[2]["qid"]]["classification"] == "unclassified"
    assert bad[items[2]["qid"]]["stored_result"] == [[10.0000001]]
    assert bad[items[3]["qid"]]["independent_error"]


def test_compare_missing_and_ask(tmp_path):
    coll = _make(tmp_path)
    items = gc.sample_questions(coll, "all", n=2)
    items[0]["sparqlQuery"] = "ASK { <%spersona_001> <%sprice> ?v }" % (D, SCH)
    ind = tmp_path / "ind"
    ind.mkdir()
    (ind / f"{items[0]['qid']}.rq").write_text("ASK { <PERSON> ?p ?o }")
    res = gc.compare(items, ind, coll)
    assert res["n_agree"] == 1 and res["n_missing"] == 1


def _cmp(tmp_path, stored, indep):
    coll = _make(tmp_path)
    items = gc.sample_questions(coll, "all", n=1)
    items[0]["sparqlQuery"] = stored
    ind = tmp_path / "ind"
    ind.mkdir()
    (ind / f"{items[0]['qid']}.rq").write_text(indep)
    return gc.compare(items, ind, coll)


S2 = 'SELECT ?a ?b WHERE { VALUES (?a ?b) { ("x" 1) ("y" 2) } }'


def test_permuted_columns_agree_but_not_strict(tmp_path):
    r = _cmp(tmp_path, S2, 'SELECT ?b ?a WHERE { VALUES (?a ?b) { ("x" 1) ("y" 2) } }')
    assert r["n_agree"] == 1 and r["n_strict_agree"] == 0 and r["strict_agreement"] == 0.0


def test_extra_label_column_agrees(tmp_path):
    r = _cmp(tmp_path, S2, 'SELECT ?lab ?b ?a WHERE { VALUES (?a ?b ?lab) { ("x" 1 "L1") ("y" 2 "L2") } }')
    assert r["n_agree"] == 1


def test_different_values_disagree(tmp_path):
    r = _cmp(tmp_path, S2, 'SELECT ?b ?a WHERE { VALUES (?a ?b) { ("x" 1) ("y" 3) } }')
    assert r["n_agree"] == 0 and len(r["disagreements"]) == 1


def test_numeric_string_equals_number_within_tolerance(tmp_path):
    r = _cmp(tmp_path, "SELECT (10 AS ?v) WHERE {}", 'SELECT (STR(10.0000001) AS ?v) WHERE {}')
    assert r["n_agree"] == 1


def test_opaque_ids_hide_persona_and_original_qid(tmp_path):
    coll = _make(tmp_path)
    items = gc.sample_questions(coll, "all", n=5)
    assert all(re.fullmatch(r"g\d{3}", i["qid"]) for i in items)
    assert all(i["orig_qid"] and i["persona"] for i in items)
    for p in gc.write_task_packet(items, tmp_path / "packets"):
        blob = p.name + p.read_text()
        for i in items:
            assert i["persona"] not in blob and "persona_001" not in blob
            assert i["orig_qid"] not in blob and "AT_x" not in blob


def test_result_kind_classifies_trivial_agreements():
    one, two = [(("s", "a"),)], [(("s", "a"),), (("s", "b"),)]
    assert gc.result_kind(True, False) == "boolean"
    assert gc.result_kind([], []) == "both_empty"
    assert gc.result_kind(one + one, one) == "single_row"      # duplicates collapse
    assert gc.result_kind(two, two) == "multi_row"
    assert gc.result_kind(None, one) == "error"


def test_compare_reports_nontrivial_agreement(tmp_path):
    res = _cmp(tmp_path, S2, S2)
    assert res["n_nontrivial"] == 1 and res["agree_nontrivial"] == 1.0 and res["per_item"][0]["kind"] == "multi_row"
    res = _cmp(tmp_path / "b", "ASK { ?s ?p ?o }", "ASK { ?s ?p ?o }")
    assert res["n_boolean"] == 1 and res["n_nontrivial"] == 0 and res["agree_nontrivial"] is None
