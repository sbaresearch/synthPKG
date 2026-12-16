"""FHIR R5 coding of conditions (SNOMED CT) and medications (RxNorm): writer, reader, data, shapes, background."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest
from rdflib import BNode, Graph, Literal, Namespace, OWL, RDF, RDFS, URIRef, XSD
from rdflib.collection import Collection

from privpkg.namespaces import BACKGROUND, FHIR, PRIVPKG
from tests.grounding_helpers import persona_with, state_for

REPO = Path(__file__).resolve().parent.parent
SNOMED = "http://snomed.info/sct"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
SKOS = Namespace("http://www.w3.org/2004/02/skos/core#")
SH = Namespace("http://www.w3.org/ns/shacl#")
RX_CSV = {r["slug"]: r for r in csv.DictReader((REPO / "ontology/data/rxnorm_codes.csv").open())}


def _health_graph(seed=3):
    from privpkg.projections import PROJECTIONS
    p = persona_with(seed)
    state, kb = state_for(p)
    out = Graph()
    for name in ("health", "finance"):
        res = PROJECTIONS[name](state, kb)
        for part in (res.observed, res.private):
            for t in part:
                out.add(t)
    return out


def _coding(g, node):
    cc = g.value(node, FHIR["code"])
    assert isinstance(cc, BNode), f"{node}: fhir:code must be a CodeableConcept node"
    lst = g.value(cc, FHIR["coding"])
    codings = list(Collection(g, lst))
    assert len(codings) == 1
    c = codings[0]
    return (str(g.value(g.value(c, FHIR["system"]), FHIR["v"])),
            str(g.value(g.value(c, FHIR["code"]), FHIR["v"])), c)


def test_fhir_coding_writer_and_reader_round_trip():
    from privpkg.generator.health import coding_code, fhir_coding
    g = Graph()
    node = URIRef("http://example.org/n")
    cc = fhir_coding(g, node, SNOMED, "38341003", "Hypertension")
    assert isinstance(cc, BNode) and g.value(node, FHIR["code"]) == cc
    sys_, code, c = _coding(g, node)
    assert (sys_, code) == (SNOMED, "38341003")
    assert g.value(g.value(c, FHIR["system"]), FHIR["v"]) == Literal(SNOMED, datatype=XSD.anyURI)
    assert g.value(g.value(c, FHIR["display"]), FHIR["v"]) == Literal("Hypertension")
    assert coding_code(g, node) == "38341003"
    assert coding_code(g, URIRef("http://example.org/none")) is None


def test_fhir_coding_without_display_omits_it():
    from privpkg.generator.health import fhir_coding
    g = Graph()
    fhir_coding(g, URIRef("http://example.org/n"), RXNORM, "1", None)
    assert not list(g.subject_objects(FHIR["display"]))


def test_condition_coding_snomed():
    from privpkg.generator.health import coding_code
    g = _health_graph()
    conds = list(g.subjects(RDF.type, FHIR["Condition"]))
    assert conds
    for c in conds:
        system, code, _ = _coding(g, c)
        assert system == SNOMED and code.isdigit()
        assert coding_code(g, c) == code
        assert BACKGROUND[f"condition_{code}"]  # the background concept it maps to exists by IRI scheme
    bg = Graph().parse(REPO / "ontology/background_kg.ttl", format="turtle")
    for c in conds:
        assert (BACKGROUND[f"condition_{coding_code(g, c)}"], RDF.type, SKOS.Concept) in bg


def test_medication_coding_rxnorm():
    g = _health_graph()
    meds = list(g.subjects(RDF.type, FHIR["Medication"]))
    assert meds
    rxcuis = {r["rxcui"] for r in RX_CSV.values()}
    for m in meds:
        system, code, _ = _coding(g, m)
        assert system == RXNORM and code in rxcuis
        concept = g.value(m, PRIVPKG["medicationConcept"])
        assert code == RX_CSV[str(concept).rsplit("/", 1)[-1]]["rxcui"]
    for _, _, o in g:
        assert not (isinstance(o, Literal) and str(o).startswith("rx_")), "slug literal left in the graph"


def test_background_medications_carry_the_rxnorm_coding_and_no_slug():
    from privpkg.generator.health import coding_code
    bg = Graph().parse(REPO / "ontology/background_kg.ttl", format="turtle")
    meds = list(bg.subjects(RDF.type, FHIR["MedicationKnowledge"]))
    assert len(meds) == len(RX_CSV) == 9
    for rx in meds:
        assert coding_code(bg, rx) == RX_CSV[str(rx).rsplit("/", 1)[-1]]["rxcui"]
        system, _, c = _coding(bg, rx)
        assert system == RXNORM
        # display comes from RxNav; the label feeding rx_label is unchanged
        assert str(bg.value(bg.value(c, FHIR["display"]), FHIR["v"])) == RX_CSV[str(rx).rsplit("/", 1)[-1]]["name"]
    for _, _, o in bg:
        assert not (isinstance(o, Literal) and str(o).startswith("rx_"))


def test_background_condition_is_skos_concept():
    from privpkg.generator.health import coding_code
    bg = Graph().parse(REPO / "ontology/background_kg.ttl", format="turtle")
    conds = {s for s in bg.subjects(RDF.type, SKOS.Concept) if str(s).startswith(str(BACKGROUND) + "condition_")}
    assert len(conds) == 6
    assert not list(bg.subjects(RDF.type, FHIR["Condition"]))
    for c in conds:
        code = str(c).rsplit("condition_", 1)[1]
        assert (c, SKOS.exactMatch, URIRef(f"http://snomed.info/id/{code}")) in bg
        assert coding_code(bg, c) == code
    onto = Graph().parse(REPO / "ontology/synthpkg.ttl", format="turtle")
    for p in ("indicatesCondition", "associatedConditionCategory"):
        assert (PRIVPKG[p], RDFS.range, SKOS.Concept) in onto, p


def test_fhir_terms_are_vendored_not_declared_in_synthpkg():
    onto = Graph().parse(REPO / "ontology/synthpkg.ttl", format="turtle")
    ext = Graph().parse(REPO / "ontology/external/fhir-r5-terms.ttl", format="turtle")
    declared_in_onto = {s for s in onto.subjects(RDF.type, None) if str(s).startswith(str(FHIR))}
    # fhir: terms are described once (fhir-r5-terms.ttl). synthpkg.ttl may only carry a bare owl:Class
    # declaration for each fhir: IRI its own axioms reference: OWL API tools parse an undeclared
    # range/domain IRI as a datatype and then reject the object property (OWL 2 DL punning).
    from rdflib.collection import Collection

    def members(node):
        if isinstance(node, BNode):
            for link in (OWL.unionOf, OWL.intersectionOf):
                head = onto.value(node, link)
                if head is not None:
                    return [m for x in Collection(onto, head) for m in members(x)]
            return []
        return [node]

    referenced = {m for pred in (RDFS.domain, RDFS.range, RDFS.subClassOf)
                  for _s, o in onto.subject_objects(pred) for m in members(o)
                  if isinstance(m, URIRef) and str(m).startswith(str(FHIR))}
    assert declared_in_onto == referenced and referenced
    for s in declared_in_onto:
        assert set(onto.predicate_objects(s)) == {(RDF.type, OWL.Class)}, s
    for t in ("Condition", "Medication", "MedicationKnowledge", "CodeableConcept", "Coding"):
        assert (FHIR[t], RDF.type, None) in ext
    for t in ("code", "coding", "system", "display", "text", "v"):
        assert (FHIR[t], RDF.type, None) in ext
    assert (FHIR["MedicationStatement"], RDF.type, None) not in ext
    assert (FHIR["effective"], RDF.type, None) not in ext
    assert (PRIVPKG["medicationNote"], RDFS.domain, FHIR["Medication"]) in onto


def test_shape_rejects_bare_literal_fhir_code():
    pyshacl = pytest.importorskip("pyshacl")
    shapes = Graph().parse(REPO / "ontology/shapes.ttl", format="turtle")
    ex = Namespace("http://example.org/")
    bad = Graph()
    bad.add((ex.m, RDF.type, FHIR["Medication"]))
    bad.add((ex.m, RDFS.label, Literal("x", lang="en")))
    bad.add((ex.m, FHIR["code"], Literal("rx_x", datatype=XSD.string)))
    conforms, _, _ = pyshacl.validate(bad, shacl_graph=shapes, advanced=True)
    assert not conforms
    from privpkg.generator.health import fhir_coding
    good = Graph()
    good.add((ex.m, RDF.type, FHIR["Medication"]))
    good.add((ex.m, RDFS.label, Literal("x", lang="en")))
    fhir_coding(good, ex.m, RXNORM, "17767", "amlodipine")
    conforms, _, text = pyshacl.validate(good, shacl_graph=shapes, advanced=True)
    assert conforms, text


def test_shape_rejects_bare_literal_condition_code():
    pyshacl = pytest.importorskip("pyshacl")
    shapes = Graph().parse(REPO / "ontology/shapes.ttl", format="turtle")
    ex = Namespace("http://example.org/")
    bad = Graph()
    bad.add((ex.p, PRIVPKG["hasCondition"], ex.c))
    bad.add((ex.c, RDFS.label, Literal("x", lang="en")))
    bad.add((ex.c, FHIR["code"], Literal("38341003", datatype=XSD.string)))
    conforms, _, _ = pyshacl.validate(bad, shacl_graph=shapes, advanced=True)
    assert not conforms


def test_shape_rejects_literal_alongside_codeable_concept():
    pyshacl = pytest.importorskip("pyshacl")
    from privpkg.generator.health import fhir_coding
    shapes = Graph().parse(REPO / "ontology/shapes.ttl", format="turtle")
    ex = Namespace("http://example.org/")
    g = Graph()
    g.add((ex.m, RDF.type, FHIR["Medication"]))
    g.add((ex.m, RDFS.label, Literal("x", lang="en")))
    fhir_coding(g, ex.m, RXNORM, "17767", "amlodipine")
    g.add((ex.m, FHIR["code"], Literal("rx_x", datatype=XSD.string)))
    conforms, _, _ = pyshacl.validate(g, shacl_graph=shapes, advanced=True)
    assert not conforms


def test_coding_code_system_filter():
    from privpkg.generator.health import coding_code, fhir_coding
    g = Graph()
    n = URIRef("http://example.org/n")
    fhir_coding(g, n, SNOMED, "38341003")
    assert coding_code(g, n, SNOMED) == "38341003"
    assert coding_code(g, n, RXNORM) is None


def test_fhir_terms_have_no_domain_on_shared_names():
    ext = Graph().parse(REPO / "ontology/external/fhir-r5-terms.ttl", format="turtle")
    for t in ("system", "display", "text"):
        assert not list(ext.objects(FHIR[t], RDFS.domain)), t


def test_repeat_call_is_idempotent_and_a_different_display_fails_fast():
    from privpkg.fhir_coding import fhir_coding
    g, node = Graph(), URIRef("https://example.org/n")
    cc = fhir_coding(g, node, SNOMED, "1", "Asthma")
    n = len(g)
    assert fhir_coding(g, node, SNOMED, "1", "Asthma") == cc and len(g) == n
    with pytest.raises(ValueError, match="already has display"):
        fhir_coding(g, node, SNOMED, "1", "Something else")


def test_merge_keeps_blank_node_labels(tmp_path):
    """The generator merges per-persona N-Quads files by parsing them; the parse must not relabel blank nodes,
    or dataset.nq differs between same-seed runs (rdflib otherwise assigns fresh random labels)."""
    from rdflib import Dataset
    from privpkg.fhir_coding import fhir_coding
    from privpkg.generator.main import _KeepBNodeLabels
    ds = Dataset()
    fhir_coding(ds.graph(URIRef("https://example.org/g")), URIRef("https://example.org/n"), SNOMED, "1", "Asthma")
    path = tmp_path / "p.nq"
    path.write_text(ds.serialize(format="nquads"), encoding="utf-8")
    labels = lambda text: sorted(l.split()[0] for l in text.splitlines() if l.startswith("_:"))
    merged = Dataset()
    merged.parse(str(path), format="nquads", bnode_context=_KeepBNodeLabels())
    assert labels(merged.serialize(format="nquads")) == labels(path.read_text()) != []
    relabelled = Dataset()
    relabelled.parse(str(path), format="nquads")
    assert labels(relabelled.serialize(format="nquads")) != labels(path.read_text())   # the default does relabel


def test_background_graph_blank_nodes_are_the_same_on_every_load():
    """background_kg.ttl has anonymous blank nodes; each parse labels them at random unless they are rewritten."""
    from privpkg.generator.background import add_background_knowledge
    a, b = Graph(), Graph()
    add_background_knowledge(a)
    add_background_knowledge(b)
    assert any(isinstance(s, BNode) for s in a.subjects())
    assert set(a) == set(b)
