"""Liveness (F4): every quality check must fire on a known-bad input in the *current* data shapes.

A check that reports zero on the real data proves nothing unless the same check reports
something on data that is wrong. Each test here feeds a small hand-written fixture
(FHIR CodeableConcept/Coding lists, SOSA madeBySensor/hasFeatureOfInterest, LLMP event properties,
synthpkg:hasPrivateLifeEvent, synthpkg:hasDietaryPreference) with one known violation or positive and
asserts the check reports at least one. Fixtures live in ``tests/fixtures/liveness/``.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from rdflib import Dataset, Graph, Literal, Namespace, RDF, RDFS, URIRef
from rdflib.namespace import XSD

REPO = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures" / "liveness"
SH = Namespace("http://www.w3.org/ns/shacl#")
PRIV = Namespace("https://w3id.org/synthpkg/")
LLMP = Namespace("https://w3id.org/llm-persona#")
SOSA = Namespace("http://www.w3.org/ns/sosa/")
FHIR = Namespace("http://hl7.org/fhir/")
SCHEMA = Namespace("https://schema.org/")
PROV = Namespace("http://www.w3.org/ns/prov#")
EX = Namespace("http://example.org/")

PREFIXES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix foaf: <http://xmlns.com/foaf/0.1/> .
@prefix fhir: <http://hl7.org/fhir/> .
@prefix sosa: <http://www.w3.org/ns/sosa/> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix schema: <https://schema.org/> .
@prefix llmp: <https://w3id.org/llm-persona#> .
@prefix synthpkg: <https://w3id.org/synthpkg/> .
@prefix ex: <http://example.org/> .
"""


# -- coherence_audit / consistency_audit -------------------------------------------------------

def _persona_facts():
    from experiments.eswc import coherence_audit as ca

    return ca, ca.extract(FIX / "persona" / "AT_student" / "persona_001")


def test_coherence_audit_flags_housing_city_mismatch_in_llmp_residence_events():
    ca, p = _persona_facts()
    assert p["housing_cities"] == ["Vienna"] and p["home_city"] == "Graz"
    checks = {v["check"] for v in ca.check_persona(p, {"AT": {"Graz", "Vienna"}})}
    assert "structure.housing" in checks


def test_coherence_audit_is_quiet_when_residence_matches_home():
    ca, p = _persona_facts()
    p = {**p, "housing_cities": ["Graz"]}
    checks = {v["check"] for v in ca.check_persona(p, {"AT": {"Graz", "Vienna"}})}
    assert "structure.housing" not in checks


def test_consistency_audit_flags_sosa_score_outside_the_phase_band():
    """The score is read through sosa:hasFeatureOfInterest; 20 in a remission phase is out of band."""
    from experiments.eswc import consistency_audit as co

    _, p = _persona_facts()
    assert p["consistency"]["scores"], "extract_consistency no longer reads SOSA observations"
    found = []
    co.check_scores(p, lambda kind, detail: found.append(kind))
    assert found == ["health.score_phase"]


def test_consistency_audit_is_quiet_for_an_in_band_score():
    from experiments.eswc import consistency_audit as co

    _, p = _persona_facts()
    p["consistency"]["scores"][0]["value"] = 4.0
    found = []
    co.check_scores(p, lambda kind, detail: found.append(kind))
    assert found == []


# -- privacy_inference_report, withheld_evidence_report ----------------------------------------

def test_privacy_inference_report_counts_cq6_hit_new_coding():
    """RxNorm Coding on the observed medication joins the background drug to the SNOMED-coded condition."""
    from scripts import privacy_inference_report as pir

    res = pir.report(FIX / "privacy")
    assert res["cq6"]["tp"] >= 1 and res["cq6"]["true"] == 1 and res["cq6"]["inferred"] >= 1
    assert res["per_persona"][0]["conditions_inferred"] == ["73583000"]


def test_privacy_inference_report_misses_when_the_rxnorm_code_differs(tmp_path):
    from scripts import privacy_inference_report as pir

    root = tmp_path / "privacy"
    shutil.copytree(FIX / "privacy", root)
    obs = root / "G1" / "persona_001" / "observed_pkg.ttl"
    obs.write_text(obs.read_text().replace('"37418"', '"99999"'))
    res = pir.report(root)
    assert res["cq6"]["tp"] == 0 and res["per_persona"][0]["conditions_inferred"] == []


def _graphs():
    base = FIX / "privacy" / "G1"
    return (Graph().parse(base / "persona_001" / "private_truth.ttl"),
            Graph().parse(base / "persona_001" / "observed_pkg.ttl"),
            Graph().parse(base / "background_kg.ttl"))


def test_withheld_evidence_report_finds_condition_life_event_and_diet_in_observed_text():
    from scripts.withheld_evidence_report import measure_persona

    priv, obs, bg = _graphs()
    res = measure_persona(priv, obs, bg)
    assert res["condition"]["facts"] == 1 and res["condition"]["facts_verbatim"] >= 1
    assert res["life_event"]["facts_verbatim"] >= 1
    assert res["dietary_preference"]["facts_verbatim"] >= 1
    assert res["condition"]["facts_indirect_any"] >= 1      # the medication leaks it through the background KG


def test_withheld_evidence_report_counts_nothing_when_the_text_is_clean():
    from scripts.withheld_evidence_report import measure_persona

    priv, obs, bg = _graphs()
    for s, o in list(obs.subject_objects(PRIV.emailBody)):
        obs.set((s, PRIV.emailBody, Literal("Nothing to see here.")))
    obs.remove((None, SCHEMA.name, Literal("Sumatriptan 100mg")))
    res = measure_persona(priv, obs, bg)
    assert res["condition"]["facts_verbatim"] == 0 and res["life_event"]["facts_verbatim"] == 0


# -- cq_coverage --------------------------------------------------------------------------------

def test_cq_coverage_flags_a_sosa_observation_the_query_cannot_read():
    """cq4 precondition is sosa:hasFeatureOfInterest; this observation lacks observedProperty and resultTime."""
    from privpkg.eval.cq_check import DEFECT, run_persona_coverage

    rows = run_persona_coverage(FIX / "persona" / "AT_student" / "persona_001" / "persona.nq",
                                REPO / "queries" / "competency")
    assert {r.cq_id: r.status for r in rows}["cq4"] == DEFECT


def test_cq_coverage_reports_non_empty_for_a_complete_sosa_observation(tmp_path):
    from privpkg.eval.cq_check import NON_EMPTY, run_persona_coverage

    ds = Dataset()
    obs = ds.graph(URIRef("https://w3id.org/synthpkg/graph/observed_pkg"))
    p, o = EX.p, EX.o
    for t in ((o, RDF.type, SOSA.Observation), (o, SOSA.hasFeatureOfInterest, p),
              (o, SOSA.observedProperty, PRIV.steps), (o, SOSA.hasSimpleResult, Literal("5000", datatype=XSD.integer)),
              (o, SOSA.resultTime, Literal("2024-03-01T08:00:00", datatype=XSD.dateTime))):
        obs.add(t)
    ds.serialize(tmp_path / "persona.nq", format="nquads")
    rows = run_persona_coverage(tmp_path / "persona.nq", REPO / "queries" / "competency")
    assert {r.cq_id: r.status for r in rows}["cq4"] == NON_EMPTY


# -- entailment_checks.unintended_entailments --------------------------------------------------

def test_unintended_entailments_counts_private_only_assertions_and_inferences():
    """hasPrivateLifeEvent is private-only. Asserting it in observed, or letting a public sub-property
    entail it, must both be counted."""
    from experiments.eswc.entailment_checks import unintended_entailments
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES

    obs = Graph()
    obs.add((EX.p, PRIV.hasPrivateLifeEvent, EX.e1))          # asserted private-only
    obs.add((EX.p, EX.publicEvent, EX.e2))                    # becomes private-only through the axiom
    onto = Graph()
    onto.add((EX.publicEvent, RDFS.subPropertyOf, PRIV.hasPrivateLifeEvent))
    res = unintended_entailments(obs, Graph(), onto, set(PRIVATE_ONLY_PREDICATES), Graph())
    assert res["asserted_private_triples"] >= 1
    assert res["inferred_private_triples"] >= 1


def test_unintended_entailments_flags_a_record_that_is_two_disjoint_kinds():
    from experiments.eswc.entailment_checks import unintended_entailments
    from experiments.eswc.ontologies import ontology_modules

    obs = Graph()
    obs.add((EX.x, RDF.type, PRIV.Transaction))
    obs.add((EX.x, RDF.type, PRIV.CallEvent))
    res = unintended_entailments(obs, Graph(), ontology_modules(), set(), Graph())
    assert res["disjoint_type_conflicts"] >= 1


# -- vocab_closure.check -----------------------------------------------------------------------

def test_vocab_closure_flags_an_undeclared_fhir_term_and_accepts_a_declared_sosa_term(tmp_path):
    import sys

    sys.path.insert(0, str(REPO / "scripts"))
    import vocab_closure

    shutil.copytree(FIX / "vocab_repo", tmp_path / "repo")
    repo = tmp_path / "repo"
    (repo / "ontology" / "external").mkdir(parents=True)
    for name in ("fhir-r5-terms.ttl", "sosa-terms.ttl"):
        shutil.copy(REPO / "ontology" / "external" / name, repo / "ontology" / "external" / name)
    errors, _ = vocab_closure.check(repo)
    assert any("fhir/notATerm" in e for e in errors), errors
    assert not any("madeBySensor" in e for e in errors), errors
    assert any("synthpkg:neverUsed" in e and "never exercised" in e for e in errors), errors


# -- pyshacl: shapes.ttl and shapes-llmp-card.ttl ----------------------------------------------

def _validate(data_ttl: str, shapes_file: str = "shapes.ttl"):
    """(node shape name, result path) per violation; property shapes are resolved to the node shape holding them."""
    pyshacl = pytest.importorskip("pyshacl")
    data = Graph().parse(data=PREFIXES + data_ttl, format="turtle")
    shapes = Graph().parse(str(REPO / "ontology" / shapes_file), format="turtle")
    _, report, _ = pyshacl.validate(data, shacl_graph=shapes, inference="none", advanced=True)

    def owner(node):
        while not isinstance(node, URIRef):
            parent = shapes.value(None, SH.property, node)
            if parent is None:
                return str(node)
            node = parent
        return str(node).rsplit("#", 1)[-1].rsplit("/", 1)[-1]

    out = []
    for r in report.subjects(RDF.type, SH.ValidationResult):
        path = report.value(r, SH.resultPath)
        out.append((owner(report.value(r, SH.sourceShape)),
                    str(path or "").rsplit("/", 1)[-1].rsplit("#", 1)[-1]))
    return out


GOOD_OBSERVATION = """
ex:p a foaf:Person .
ex:s a sosa:Sensor ; sosa:isHostedBy ex:plat . ex:plat a sosa:Platform .
ex:o a sosa:Observation ; sosa:observedProperty synthpkg:steps ; sosa:hasSimpleResult 5000 ;
    sosa:resultTime "2024-03-01T08:00:00"^^xsd:dateTime ; sosa:madeBySensor ex:s ; sosa:hasFeatureOfInterest ex:p .
"""


def test_shapes_accept_a_complete_sosa_observation():
    assert _validate(GOOD_OBSERVATION) == []


def test_shapes_flag_an_observation_without_sensor_feature_of_interest_or_datetime():
    bad = """
    ex:o a sosa:Observation ; sosa:observedProperty synthpkg:steps ; sosa:hasSimpleResult 5000 ;
        sosa:resultTime "2024-03-01" .
    """
    got = _validate(bad)
    paths = {p for shape, p in got if shape == "SensorObservationShape"}
    assert {"madeBySensor", "hasFeatureOfInterest", "resultTime"} <= paths, got


def test_shapes_flag_a_condition_whose_code_is_a_literal():
    bad = """
    ex:p synthpkg:hasCondition ex:c . ex:c a fhir:Condition ; rdfs:label "Migraine" ;
        fhir:code "73583000" ; <https://w3id.org/dpv#hasSensitivityLevel> ex:high .
    """
    assert any(shape == "HealthConditionShape" for shape, _ in _validate(bad))


def test_shapes_accept_a_condition_with_a_codeable_concept():
    good = """
    ex:p synthpkg:hasCondition ex:c . ex:c a fhir:Condition ; rdfs:label "Migraine" ;
        fhir:code [ a fhir:CodeableConcept ; fhir:coding ( [ a fhir:Coding ;
            fhir:system [ fhir:v "http://snomed.info/sct"^^xsd:anyURI ] ; fhir:code [ fhir:v "73583000" ] ] ) ] ;
        <https://w3id.org/dpv#hasSensitivityLevel> ex:high .
    """
    assert _validate(good) == []


def test_shapes_flag_a_persona_that_is_not_a_foaf_person():
    bad = """
    ex:p a llmp:LLMPersona ; llmp:hasFullName "Anna"@en ; synthpkg:archetype "student" ;
        llmp:hasOccupation ex:occ ; llmp:hasGender ex:female .
    """
    assert any(shape == "PersonaShape" for shape, _ in _validate(bad))


def test_shapes_flag_a_persona_name_without_a_language_tag():
    bad = """
    ex:p a llmp:LLMPersona , foaf:Person ; llmp:hasFullName "Anna" ; synthpkg:archetype "student" ;
        llmp:hasOccupation ex:occ ; llmp:hasGender ex:female .
    """
    assert ("PersonaShape", "hasFullName") in _validate(bad)


def test_shapes_flag_a_dietary_preference_without_polarity_through_the_shared_shape():
    bad = "ex:d a synthpkg:DietaryPreference ; llmp:preferenceTarget ex:vegetarian ."
    assert any(shape == "DietaryPreferenceShape" for shape, _ in _validate(bad))


def test_shapes_flag_a_behaviour_constraint_with_two_kinds():
    bad = """
    ex:b a synthpkg:BehaviourConstraint ; rdfs:label "x" ;
        synthpkg:constraintKind "must_do" , "may_do" .
    """
    assert any(shape == "BehaviourConstraintShape" for shape, _ in _validate(bad))


def test_generation_activity_shape_is_scoped_to_run_metadata_carriers():
    unrelated = "ex:a a prov:Activity ."
    assert _validate(unrelated) == []
    partial = 'ex:a a prov:Activity ; synthpkg:generatorVersion "synthpkg 1.0" .'
    assert any(shape == "GenerationActivityShape" for shape, _ in _validate(partial))


@pytest.mark.parametrize("data, shape", [
    ("ex:f a synthpkg:SalaryFact .", "SalaryFactShape"),
    ("ex:f a synthpkg:LoanFact ; schema:price 1 .", "LoanFactShape"),
    ("ex:f a synthpkg:Merchant .", "MerchantShape"),
    ("ex:f a synthpkg:ConditionPhase ; synthpkg:conditionStatus \"active\" .", "ConditionPhaseShape"),
    ("ex:f a synthpkg:HousingPhase .", "HousingPhaseShape"),
    ("ex:f a synthpkg:PersonalRelationship .", "PersonalRelationshipShape"),
    ("ex:f a synthpkg:Visa ; synthpkg:visaType \"work\" .", "VisaShape"),
    ("ex:f a synthpkg:EducationPhase .", "EducationPhaseShape"),
    ("ex:f a synthpkg:LifeEvent ; synthpkg:lifeEventType \"job_change\" .", "LifeEventShape"),
    ("ex:f a synthpkg:LifePhase ; synthpkg:phaseType \"study\" .", "LifePhaseShape"),
])
def test_instance_class_shapes_fire_on_an_incomplete_node(data, shape):
    assert any(s == shape for s, _ in _validate(data))


def test_card_shapes_flag_a_persona_card_without_traits_goals_and_needs():
    bad = """
    ex:p a llmp:LLMPersona ; llmp:hasFullName "Anna"@en ; llmp:hasGender ex:female .
    """
    got = _validate(bad, "shapes-llmp-card.ttl")
    paths = {p for _, p in got}
    assert {"hasTraitAssessment", "hasGoal", "hasNeed"} <= paths, got


@pytest.mark.parametrize("data", [
    'ex:f a synthpkg:Visa ; synthpkg:visaType "work" ; synthpkg:destinationCountry "AT" ; '
    'schema:validFrom "2024-01-01"^^xsd:date ; schema:validThrough "2025-01-01"^^xsd:date ; '
    '<https://w3id.org/dpv#hasSensitivityLevel> ex:high .',
    'ex:f a synthpkg:EducationPhase ; synthpkg:educationLevel "bachelor" ; schema:startDate "2015-10-01"^^xsd:date .',
    'ex:f a synthpkg:LifeEvent ; synthpkg:lifeEventType "job_change" ; synthpkg:lifeEventDate "2024-05-01"^^xsd:date .',
    'ex:f a synthpkg:LifePhase ; synthpkg:phaseOrdinal 1 ; synthpkg:phaseType "study" ; '
    'schema:startDate "2015-10-01"^^xsd:date .',
])
def test_new_instance_shapes_accept_a_complete_node(data):
    assert _validate(data) == []


def test_config_shapes_require_an_iri_for_property_valued_terms():
    """withholdsPredicate and friends carry a property IRI (an individual under OWL 2 DL punning), never a literal."""
    bad = """
    @prefix pkgc: <https://w3id.org/synthpkg/config/> .
    ex:pol a pkgc:DisclosurePolicy ; pkgc:withholdsPredicate "hasCondition" ;
        pkgc:governedBy ex:x .
    ex:rule a pkgc:GeneralisationRule ; pkgc:generalisedPredicate "addr" ; pkgc:exposedAs "city" .
    """
    got = _validate(bad, "shapes-config.ttl")
    assert {"withholdsPredicate", "generalisedPredicate", "exposedAs"} <= {p for _, p in got}, got
