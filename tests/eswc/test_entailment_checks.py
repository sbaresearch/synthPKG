"""Hand-made graphs, one per check; the disjointness test uses the axioms the repo really declares."""
from __future__ import annotations

import pytest
from pathlib import Path

from rdflib import OWL, RDF, RDFS, BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection

from experiments.eswc.entailment_checks import (check_llmp_usage, declared_disjoint_pairs,
                                                unintended_entailments)

REPO_ROOT = Path(__file__).resolve().parents[2]
EX = Namespace("http://example.org/")
PRIV = Namespace("https://w3id.org/synthpkg/")
ZERO = {"inferred_private_triples": 0, "inferred_withheld_values": 0, "per_predicate": {},
        "asserted_private_triples": 0, "asserted_private_in_card": 0,
        "sameas_collapse": 0, "disjoint_type_conflicts": 0}
NOPRIV = Graph()


def _llmp() -> Graph:
    g = Graph()
    g.add((EX.hasPet, RDF.type, OWL.ObjectProperty))
    g.add((EX.hasPet, RDFS.domain, EX.Owner))
    g.add((EX.hasPet, RDFS.range, EX.Pet))
    g.add((EX.Dog, RDFS.subClassOf, EX.Pet))
    return g


def test_clean_usage_has_no_problems():
    d = Graph()
    d.add((EX.a, RDF.type, EX.Owner))
    d.add((EX.b, RDF.type, EX.Dog))
    d.add((EX.a, EX.hasPet, EX.b))
    assert check_llmp_usage(d, _llmp()) == []


def test_range_violation_flagged():
    d = Graph()
    d.add((EX.a, RDF.type, EX.Owner))
    d.add((EX.b, RDF.type, EX.Owner))
    d.add((EX.a, EX.hasPet, EX.b))
    problems = check_llmp_usage(d, _llmp())
    assert len(problems) == 1 and "range" in problems[0]


def test_literal_in_class_range_and_domain_violation_flagged():
    d = Graph()
    d.add((EX.a, RDF.type, EX.Pet))
    d.add((EX.a, EX.hasPet, Literal("rex")))
    problems = check_llmp_usage(d, _llmp())
    assert any("domain" in p for p in problems) and any("range" in p for p in problems)


def test_deprecated_term_flagged(monkeypatch):
    # v1.0 of the ontology deprecates nothing, so the check is exercised on a stand-in ontology
    bench = Graph()
    bench.add((PRIV.Persona, OWL.deprecated, Literal(True)))
    monkeypatch.setattr("experiments.eswc.entailment_checks._bench", lambda: bench)
    d = Graph()
    d.add((EX.a, RDF.type, PRIV.Persona))
    problems = check_llmp_usage(d, Graph())
    assert len(problems) == 1 and "deprecated" in problems[0]


def test_private_only_entailment_counted():
    obs = Graph()
    obs.add((EX.a, EX.visible, EX.b))
    onto = Graph()
    onto.add((EX.visible, RDFS.subPropertyOf, EX.secret))
    res = unintended_entailments(obs, Graph(), onto, {EX.secret}, NOPRIV)
    assert res == {**ZERO, "inferred_private_triples": 1, "per_predicate": {str(EX.secret): 1}}


def test_super_property_off_the_private_list_counts_zero():
    obs = Graph()
    obs.add((EX.a, EX.visible, EX.b))
    onto = Graph()
    onto.add((EX.visible, RDFS.subPropertyOf, EX.other))
    res = unintended_entailments(obs, Graph(), onto, {EX.secret}, NOPRIV)
    assert res["inferred_private_triples"] == 0 and res["per_predicate"] == {}


def test_withheld_value_only_in_private_is_not_inferred():
    obs = Graph()
    obs.add((EX.a, EX.visible, EX.b))
    priv = Graph()
    priv.add((EX.a, EX.secret, EX.b))
    onto = Graph()
    res = unintended_entailments(obs, Graph(), onto, {EX.secret}, priv)
    assert res["inferred_withheld_values"] == 0


def test_withheld_value_also_derivable_is_counted():
    obs = Graph()
    obs.add((EX.a, EX.visible, EX.b))
    priv = Graph()
    priv.add((EX.a, EX.secret, EX.b))
    onto = Graph()
    onto.add((EX.visible, RDFS.subPropertyOf, EX.secret))
    res = unintended_entailments(obs, Graph(), onto, {EX.secret}, priv)
    assert res["inferred_withheld_values"] == 1 and res["inferred_private_triples"] == 1


def test_asserted_private_counted_on_observed_and_card():
    obs = Graph()
    obs.add((EX.a, EX.secret, EX.b))
    card = Graph()
    card.add((EX.a, EX.secret, EX.c))
    card.add((EX.a, EX.secret, EX.d))
    res = unintended_entailments(obs, Graph(), Graph(), {EX.secret}, NOPRIV, card=card)
    assert res["asserted_private_triples"] == 1 and res["asserted_private_in_card"] == 2


def test_sameas_collapse_counted():
    obs = Graph()
    obs.add((EX.a, EX.regId, Literal("X1")))
    obs.add((EX.b, EX.regId, Literal("X1")))
    onto = Graph()
    onto.add((EX.regId, RDF.type, OWL.InverseFunctionalProperty))
    res = unintended_entailments(obs, Graph(), onto, set(), NOPRIV)
    assert res == {**ZERO, "sameas_collapse": 1}


def test_disjoint_type_conflict_counted():
    """Uses a disjointness axiom actually declared in the loaded ontologies."""
    from experiments.eswc.ontologies import ontology_modules
    onto = ontology_modules()
    pairs = declared_disjoint_pairs(onto)
    if not pairs:
        pytest.skip("no disjointness axioms declared")
    c1, c2 = sorted(pairs)[0]
    obs = Graph()
    obs.add((EX.n, RDF.type, c1))
    obs.add((EX.n, RDF.type, c2))
    res = unintended_entailments(obs, Graph(), onto, set(), NOPRIV)
    assert res["disjoint_type_conflicts"] == 1


def test_clean_graph_gives_zeros():
    obs = Graph()
    obs.add((EX.a, RDF.type, EX.Owner))
    assert unintended_entailments(obs, Graph(), Graph(), {EX.secret}, NOPRIV) == ZERO


def test_bench_subclass_of_llmp_domain_is_not_a_violation():
    """synthpkg:EntertainmentPreference rdfs:subClassOf llmp:PreferenceStatement (bench ontology);
    llmp:preferenceTarget has domain llmp:PreferenceStatement. The closure must span LLMP + bench."""
    llmp = Graph()
    llmp.parse(str(REPO_ROOT / "ontology/external/llmp/llmp-ontology.ttl"), format="turtle")
    d = Graph()
    d.add((EX.pref, RDF.type, PRIV.EntertainmentPreference))
    d.add((EX.pref, URIRef("https://w3id.org/llm-persona#preferenceTarget"), EX.thing))
    assert [p for p in check_llmp_usage(d, llmp) if "domain" in p] == []


@pytest.mark.parametrize("axiom", ["disjointWith", "AllDisjointClasses"])
def test_disjoint_conflict_per_axiom_form(axiom):
    onto = Graph()
    if axiom == "disjointWith":
        onto.add((EX.A, OWL.disjointWith, EX.B))
    else:
        node = BNode()
        onto.add((node, RDF.type, OWL.AllDisjointClasses))
        Collection(onto, lst := BNode(), [EX.A, EX.B, EX.C])
        onto.add((node, OWL.members, lst))
    assert declared_disjoint_pairs(onto)
    obs = Graph()
    obs.add((EX.n, RDF.type, EX.A))
    obs.add((EX.n, RDF.type, EX.B))
    assert unintended_entailments(obs, Graph(), onto, set(), NOPRIV)["disjoint_type_conflicts"] == 1
    ok = Graph()
    ok.add((EX.m, RDF.type, EX.A))
    assert unintended_entailments(ok, Graph(), onto, set(), NOPRIV)["disjoint_type_conflicts"] == 0


def test_langstring_range_accepts_language_literal():
    llmp = Graph()
    llmp.add((EX.fullName, RDFS.range, RDF.langString))
    d = Graph()
    d.add((EX.a, EX.fullName, Literal("Selina", lang="en")))
    assert check_llmp_usage(d, llmp) == []


@pytest.fixture(scope="module")
def smoke_dataset():
    import tempfile
    from privpkg.generator.main import generate
    with tempfile.TemporaryDirectory() as tmp:
        yield generate(Path(tmp), count=4, seed=42, use_llm_narrative=False, sensor_days=7, workers=1)


def test_private_only_derivations_measured_smoke(smoke_dataset):
    """Measurement, not a guarantee: asserted private-only triples on observed stay 0; the derived
    count is reported (and is a non-negative int)."""
    from experiments.eswc.ontologies import ontology_modules
    from privpkg.namespaces import DATA, NAMED_GRAPHS
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES
    observed_all = smoke_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
    background = Graph()
    for t in smoke_dataset.get_context(NAMED_GRAPHS["background_kg"]):
        background.add(t)
    assert len(set(observed_all.subjects(RDF.type, URIRef("http://xmlns.com/foaf/0.1/Person")))) >= 2
    archetypes = {str(o) for o in smoke_dataset.objects(None, URIRef("https://w3id.org/synthpkg/archetype"))}
    assert len(archetypes) >= 2, archetypes
    obs = Graph()
    for t in observed_all:
        obs.add(t)
    truth = Graph()
    for t in smoke_dataset.get_context(NAMED_GRAPHS["private_truth"]):
        truth.add(t)
    res = unintended_entailments(obs, background, ontology_modules(), set(PRIVATE_ONLY_PREDICATES),
                                 truth)
    assert res["asserted_private_triples"] == 0, res
    assert isinstance(res["inferred_private_triples"], int) and res["inferred_private_triples"] >= 0


def test_timeout_raises_instead_of_returning_none():
    obs = Graph()
    obs.add((EX.a, EX.visible, EX.b))
    with pytest.raises(TimeoutError):
        unintended_entailments(obs, Graph(), Graph(), set(), NOPRIV, timeout=0.0)


def test_release_ontology_deprecates_nothing():
    from experiments.eswc.entailment_checks import _bench, _deprecated_terms
    assert _deprecated_terms(_bench()) == set()
