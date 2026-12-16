"""Toy graphs: each query is empty without reasoning and answers with the right closure."""
from __future__ import annotations

from rdflib import RDF, RDFS, Dataset, Graph, Literal, Namespace, URIRef
from rdflib.namespace import XSD

from experiments.eswc.downstream import QUERIES, QUERY_DIR, answer_counts, load_query, table_tex
from privpkg.namespaces import NAMED_GRAPHS

EX = Namespace("http://example.org/")
SCHEMA = Namespace("https://schema.org/")
PRIV = Namespace("https://w3id.org/synthpkg/")
TIME = Namespace("http://www.w3.org/2006/time#")


def _ds(graph_name: str, triples) -> Dataset:
    ds = Dataset()
    g = ds.graph(NAMED_GRAPHS[graph_name])
    for t in triples:
        g.add(t)
    return ds


def _d(s: str) -> Literal:
    return Literal(s, datatype=XSD.date)


def test_downstream_queries_avoid_private_predicates():
    """No downstream query (reasoned or direct) may mention a private-only predicate, by IRI or prefixed name."""
    files = sorted(QUERY_DIR.glob("*.rq"))
    assert files
    for f in files:
        bad = _private_hits(f.read_text(encoding="utf-8"))
        assert not bad, f"{f.name} mentions private-only predicates {bad}"
    for spec in QUERIES.values():
        assert "private_truth" not in spec.graphs and spec.layer == "observed"


def _private_hits(text: str) -> set:
    import re
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES
    prefixes = dict(re.findall(r"PREFIX\s+(\w*):\s*<([^>]+)>", text))
    used = {prefixes[p] + loc for p, loc in re.findall(r"(?<![\w<])(\w+):([A-Za-z_]\w*)", text) if p in prefixes}
    used |= set(re.findall(r"<([^>]+)>", text))
    return {str(p) for p in PRIVATE_ONLY_PREDICATES} & used


def test_private_guard_negative_control():
    """The guard must flag prefixed and full-IRI mentions of a private-only predicate."""
    assert _private_hits("PREFIX llmp: <https://w3id.org/llm-persona#>\nSELECT * WHERE { ?p llmp:hasCommunity ?e }")
    assert _private_hits("SELECT * WHERE { ?p <https://w3id.org/llm-persona#hasCommunity> ?e }")
    assert not _private_hits("PREFIX schema: <https://schema.org/>\nSELECT * WHERE { ?e schema:location ?x }")


def test_hierarchy_cost_one_term_vs_enumerated():
    from experiments.eswc.downstream import enumerated_terms, hierarchy_cost
    cost = hierarchy_cost(Graph())
    assert set(cost) == {k for k, s in QUERIES.items() if s.direct}
    assert cost["b"]["reasoned_terms"] == 1 and cost["b"]["enumerated_terms"] == 4
    assert all(c["enumerated_terms"] > c["reasoned_terms"] for c in cost.values())
    assert enumerated_terms("VALUES ?c { a:A a:B } ?x (a:p|a:q|a:r) ?y") == 5


def test_property_hierarchy_needs_subproperty_reasoning():
    onto = Graph()
    onto.add((PRIV.callWith, RDFS.subPropertyOf, SCHEMA.participant))
    onto.add((PRIV.visitedPlace, RDFS.subPropertyOf, SCHEMA.location))
    ds = _ds("observed_pkg", [(EX.c, PRIV.callWith, EX.you), (EX.v, PRIV.visitedPlace, EX.cafe)])
    q = load_query(QUERIES["a"].file)
    assert answer_counts(ds, q, "none", ontologies=onto) == 0
    assert answer_counts(ds, q, "rdfs", ontologies=onto) == 2
    assert answer_counts(ds, q, "owlrl", ontologies=onto) == 2
    assert answer_counts(ds, load_query(QUERIES["a"].direct), "none", ontologies=onto) == 2


def test_repo_ontology_declares_property_hierarchy():
    ds = _ds("observed_pkg", [(EX.c, PRIV.callWith, EX.you)])
    q = load_query(QUERIES["a"].file)
    assert answer_counts(ds, q, "none") == 0
    assert answer_counts(ds, q, "rdfs") == 1


def test_class_hierarchy_counts_subclass_instances():
    onto = Graph()
    onto.add((PRIV.CallEvent, RDFS.subClassOf, SCHEMA.Event))
    ds = _ds("observed_pkg", [(EX.e1, RDF.type, SCHEMA.Event), (EX.e2, RDF.type, PRIV.CallEvent)])
    q = load_query(QUERIES["b"].file)
    assert answer_counts(ds, q, "none", ontologies=onto) == 1
    assert answer_counts(ds, q, "rdfs", ontologies=onto) == 2


def test_event_overlapping_trip():
    onto = Graph()
    onto.add((PRIV.Trip, RDFS.subClassOf, SCHEMA.Trip))
    triples = [(EX.t, RDF.type, PRIV.Trip), (EX.t, SCHEMA.startDate, _d("2024-05-01")), (EX.t, SCHEMA.endDate, _d("2024-05-05")),
               (EX.in_, RDF.type, SCHEMA.Event), (EX.in_, SCHEMA.startDate, _d("2024-05-03")),
               (EX.out, RDF.type, SCHEMA.Event), (EX.out, SCHEMA.startDate, _d("2024-06-03"))]
    ds = _ds("observed_pkg", triples)
    q = load_query(QUERIES["c"].file)
    assert answer_counts(ds, q, "none", ontologies=onto) == 0
    assert answer_counts(ds, q, "rdfs", ontologies=onto) == 1


def test_refill_within_trip():
    onto = Graph()
    onto.add((PRIV.Trip, RDFS.subClassOf, SCHEMA.Trip))
    obs = [(EX.t, RDF.type, PRIV.Trip), (EX.t, SCHEMA.startDate, _d("2024-05-01")), (EX.t, SCHEMA.endDate, _d("2024-05-05")),
           (EX.me, PRIV.hasMedicationRefill, EX.r1), (EX.r1, PRIV.refillDate, _d("2024-05-03")),
           (EX.me, PRIV.hasMedicationRefill, EX.r2), (EX.r2, PRIV.refillDate, _d("2024-07-03"))]
    ds = _ds("observed_pkg", obs)
    q = load_query(QUERIES["d"].file)
    assert answer_counts(ds, q, "none", ontologies=onto) == 0
    assert answer_counts(ds, q, "rdfs", ontologies=onto) == 1
    assert QUERIES["d"].layer == "observed" and "private_truth" not in QUERIES["d"].graphs


def test_direct_baselines_match_reasoning_on_toy_data():
    """Naming the asserted subclass without reasoning gives the same answers as reasoning from the superclass."""
    onto = Graph()
    onto.add((PRIV.Trip, RDFS.subClassOf, SCHEMA.Trip))
    onto.add((PRIV.CallEvent, RDFS.subClassOf, SCHEMA.Event))
    onto.add((PRIV.CommuteRoute, RDFS.subClassOf, SCHEMA.Trip))
    triples = [(EX.cr, RDF.type, PRIV.CommuteRoute), (EX.cr, SCHEMA.startDate, _d("2024-05-02")), (EX.cr, SCHEMA.endDate, _d("2024-05-04")),
               (EX.t, RDF.type, PRIV.Trip), (EX.t, SCHEMA.startDate, _d("2024-05-01")), (EX.t, SCHEMA.endDate, _d("2024-05-05")),
               (EX.e1, RDF.type, PRIV.CallEvent), (EX.e1, SCHEMA.startDate, _d("2024-05-03")),
               (EX.me, PRIV.hasMedicationRefill, EX.r1), (EX.r1, PRIV.refillDate, _d("2024-05-03")),
               (EX.e1, PRIV.callWith, EX.you)]
    onto.add((PRIV.callWith, RDFS.subPropertyOf, SCHEMA.participant))
    ds = _ds("observed_pkg", triples)
    for key in ("a", "b", "c", "d"):
        spec = QUERIES[key]
        assert answer_counts(ds, load_query(spec.direct), "none", ontologies=onto) == \
            answer_counts(ds, load_query(spec.file), "rdfs", ontologies=onto) > 0


def test_table_has_row_per_query():
    data = {"C1": {"queries": {k: {"graphs": list(s.graphs), "graph_layer": s.layer,
                                "direct_class_baseline": {"mean": 1.5, "nonempty": 3, "total": 4},
                                "reasoning": {m: {"mean": 1.5, "nonempty": 3, "total": 4}
                                                                          for m in ("none", "rdfs", "owlrl")}}
                               for k, s in QUERIES.items()}}}
    tex = table_tex(data)
    assert tex.startswith(r"\begin{tabular}") and tex.count(r"\\") >= len(QUERIES) + 2


def test_constraint_check_metadata_and_marker():
    assert QUERIES["d"].kind == "constraint_check" and QUERIES["d"].expected == 0
    assert all(q.kind == "demo" for k, q in QUERIES.items() if k != "d")
    data = {"C1": {"queries": {k: {"graph_layer": s.layer, "reasoning": {m: {"mean": 0.0, "nonempty": 0, "total": 1}
                                                                       for m in ("none", "rdfs", "owlrl")}}
                               for k, s in QUERIES.items()}}}
    assert "constraint, expected 0" in table_tex(data)


def test_notes_have_no_hand_typed_collection_figures_and_violations_are_computed():
    from experiments.eswc.downstream import NOTES, summarize
    assert "27/60" not in NOTES and "sample of 4" not in NOTES and "2018-2022" not in NOTES
    counts = {m: {k: 0 for k in ("a", "b", "c", "d", "a_direct", "b_direct", "c_direct", "d_direct")} for m in ("none", "rdfs", "owlrl")}
    bad = {"counts": {m: dict(c) for m, c in counts.items()}, "seconds": {m: 0 for m in counts}, "subclasses": {}}
    bad["counts"]["none"]["d"] = 2
    s = summarize({"x": {"counts": counts, "seconds": bad["seconds"], "subclasses": {}}, "y": bad})
    assert s["queries"]["d"]["personas_violating"] == 1
