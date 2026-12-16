"""The ontology must stay consistent, and its axioms must point at typed terms.

Both checks are offline and fast. The second exists because of a regression
made on 2026-09-20: alignment axioms such as
`synthpkg:travelDeparture rdfs:subPropertyOf schema:startDate` were added
without declaring `schema:startDate` locally, which is OOPS! pitfall P34/P35
(untyped class / untyped property) — an axiom pointing at a term the ontology
knows nothing about. The same edit later did it again with the
`dcterms:isReplacedBy` targets on deprecated terms. A reviewer running OOPS!
would have found both; now the suite does.

The network-dependent OOPS! scan lives in `scripts/ontology_quality.py --oops`
and is not part of the suite.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import ontology_quality as oq  # noqa: E402


def test_ontology_is_consistent_under_owl_rl():
    problems = oq.check_consistency(oq.load())
    assert problems == [], "\n".join(problems)


def test_every_axiom_target_is_typed():
    problems = oq.check_typed_references(oq.load())
    assert problems == [], (
        f"{len(problems)} axiom target(s) have no type:\n  "
        + "\n  ".join(problems))


def test_released_sample_is_consistent_with_the_ontology():
    """The disjointness axioms are only worth asserting if data is checked
    against them. Ontology plus the released sample, closed under OWL 2 RL."""
    import pytest

    sample = REPO / "examples" / "dataset.nq"
    if not sample.exists():
        pytest.skip("released sample missing")
    problems = oq.check_data_consistency(sample)
    assert problems == [], "\n".join(problems)


def test_disjointness_is_declared():
    """OOPS! P10. Three sets: graph roles, record kinds, sanitization methods."""
    from rdflib import OWL, RDF

    g = oq.load()
    sets = list(g.subjects(RDF.type, OWL.AllDisjointClasses))
    assert len(sets) >= 3, f"expected three disjoint-class sets, found {len(sets)}"


def test_every_module_declares_its_version():
    from rdflib import OWL, RDF

    g = oq.load()
    ontologies = list(g.subjects(RDF.type, OWL.Ontology))
    assert len(ontologies) == 3, f"expected three modules, found {len(ontologies)}"
    for o in ontologies:
        assert list(g.objects(o, OWL.versionInfo)), f"{o} has no owl:versionInfo"
        assert list(g.objects(o, OWL.versionIRI)), f"{o} has no owl:versionIRI"


def test_version_matches_the_package():
    """A vocabulary that says 0.3.0 while the release says 0.4.0 misleads
    anyone pinning a version."""
    from rdflib import OWL, RDF

    import privpkg

    g = oq.load()
    versions = {str(v) for o in g.subjects(RDF.type, OWL.Ontology)
                for v in g.objects(o, OWL.versionInfo)}
    assert versions == {privpkg.__version__}, (
        f"ontology versionInfo {versions} != package {privpkg.__version__}")


# ---------------------------------------------------------------------------
# WP-A: ontology-only axiom and declaration fixes (docs/ontology-review)
# ---------------------------------------------------------------------------

import re  # noqa: E402

import pytest  # noqa: E402

from rdflib import BNode, Graph, Literal, URIRef  # noqa: E402
from rdflib import OWL, RDF, RDFS, SKOS, XSD  # noqa: E402
from rdflib.collection import Collection  # noqa: E402
from rdflib.namespace import DCTERMS, FOAF  # noqa: E402

SYN = "https://w3id.org/synthpkg/"
CFG = "https://w3id.org/synthpkg/config/"
SCHEMA_NS = "https://schema.org/"
LLMP_NS = "https://w3id.org/llm-persona#"
SH = "http://www.w3.org/ns/shacl#"
SYNTH_TTL = REPO / "ontology" / "synthpkg.ttl"


def S(name):
    return URIRef(SYN + name)


def _union_members(g, node):
    """Members of an `owl:unionOf` class expression, or [node] if it is a plain IRI."""
    if isinstance(node, BNode):
        head = g.value(node, OWL.unionOf)
        if head is not None:
            return list(Collection(g, head))
    return [node]


def _domain_members(g, prop):
    return {m for d in g.objects(prop, RDFS.domain) for m in _union_members(g, d)}


def _range_members(g, prop):
    return {m for d in g.objects(prop, RDFS.range) for m in _union_members(g, d)}


def _synthpkg_graph():
    g = Graph()
    g.parse(str(SYNTH_TTL), format="turtle")
    return g


def _is_deprecated(g, s):
    return (s, OWL.deprecated, Literal(True)) in g


# -- A1, A2 -----------------------------------------------------------------

def test_no_subclass_of_deprecated_class():
    """A1: a live class must not sit under a class the ontology deprecates."""
    g = oq.load()
    bad = []
    for s, o in g.subject_objects(RDFS.subClassOf):
        if isinstance(o, URIRef) and _is_deprecated(g, o) and not _is_deprecated(g, s):
            bad.append(f"{s} subClassOf deprecated {o}")
    for s, o in g.subject_objects(RDFS.subPropertyOf):
        if isinstance(o, URIRef) and _is_deprecated(g, o) and not _is_deprecated(g, s):
            bad.append(f"{s} subPropertyOf deprecated {o}")
    assert bad == [], "\n".join(bad)


def test_extension_point_has_no_live_subclass():
    """A1/A2: a class marked extension-point ('never emitted') cannot have an
    emitted live subclass; RDFS would entail instances of it."""
    g = oq.load()
    ext = {s for s in g.subjects(S("termStatus"), Literal("extension-point"))}
    bad = [f"{s} (live) subClassOf extension-point {o}"
           for s, o in g.subject_objects(RDFS.subClassOf)
           if o in ext and s not in ext and not _is_deprecated(g, s)]
    assert bad == [], "\n".join(bad)


# -- A3 .. A9 ---------------------------------------------------------------

def test_is_recurring_domain_admits_calendar_events():
    g = _synthpkg_graph()
    dom = _domain_members(g, S("isRecurring"))
    assert {S("Transaction"), URIRef(SCHEMA_NS + "Event")} <= dom


def test_thread_properties_have_thread_domain():
    g = _synthpkg_graph()
    sioc_thread = URIRef("http://rdfs.org/sioc/ns#Thread")
    for p in ("emailCategory", "messageCount"):
        assert _domain_members(g, S(p)) == {sioc_thread}, p


def test_dc_identifier_declared_datatype_property():
    """A5: configHash subPropertyOf dc:identifier needs a datatype property."""
    g = _synthpkg_graph()
    assert (DCTERMS.identifier, RDF.type, OWL.DatatypeProperty) in g
    assert (DCTERMS.identifier, RDF.type, OWL.AnnotationProperty) not in g
    assert (S("configHash"), RDFS.subPropertyOf, DCTERMS.identifier) in g


def test_lang_tagged_properties_have_langstring_range():
    g = _synthpkg_graph()
    declared = {str(s) for s in g.subjects(RDFS.range, RDF.langString)}
    expected = {str(S(p)) for p in ("deviceModel", "senderName", "nlQuestion", "destination", "emailBody")}
    assert declared == expected, "rdf:langString-range properties changed; extend this test"
    for p in expected:
        assert set(g.objects(URIRef(p), RDFS.range)) == {RDF.langString}, p


def test_call_duration_is_seconds_integer():
    g = _synthpkg_graph()
    label = str(g.value(S("callDuration"), RDFS.label))
    assert "(s)" in label and "minutes" not in label
    assert set(g.objects(S("callDuration"), RDFS.range)) == {XSD.integer}


def test_one_persona_domain_class():
    """A8: no property uses schema:Person as domain; LLMPersona is a foaf:Person."""
    g = _synthpkg_graph()
    bad = [str(s) for s, d in g.subject_objects(RDFS.domain)
           if URIRef(SCHEMA_NS + "Person") in _union_members(g, d)]
    assert bad == [], bad
    assert (URIRef(LLMP_NS + "LLMPersona"), RDFS.subClassOf, FOAF.Person) in g


def test_commute_domain_includes_commute_route():
    """A9: the three commute values sit on the route node as well as the persona."""
    g = _synthpkg_graph()
    for p in ("commuteDistanceM", "commuteDurationS", "commuteMode"):
        dom = _domain_members(g, S(p))
        assert dom == {FOAF.Person, S("CommuteRoute")}, (p, dom)


# -- A13 --------------------------------------------------------------------

def test_non_fhir_axiom_targets_are_declared_locally():
    """A13: members of union domains/ranges and prov:Activity are typed in the
    ontology itself (GEN-12)."""
    g = oq.load()
    types_of = lambda t: set(g.objects(t, RDF.type))  # noqa: E731
    missing = set()
    for p in (RDFS.domain, RDFS.range):
        for _s, _p, d in g.triples((None, p, None)):
            for m in _union_members(g, d):
                if not isinstance(m, URIRef):
                    continue
                if str(m).startswith(("http://hl7.org/fhir/",) + oq.EXEMPT_PREFIXES):
                    continue
                if not types_of(m):
                    missing.add(str(m))
    assert missing == set(), sorted(missing)


def test_medical_specialty_members_are_named_individuals():
    """Typed in the ontology; background_kg.ttl is a generator input and stays untouched."""
    bg = Graph()
    bg.parse(str(REPO / "ontology" / "background_kg.ttl"), format="turtle")
    onto = oq.load()
    spec = URIRef(SCHEMA_NS + "MedicalSpecialty")
    objs = {s for s in bg.subjects(S("associatedConditionCategory"), None)
            if str(s).startswith(SCHEMA_NS)}
    assert objs, "background_kg no longer uses schema.org specialties?"
    for o in objs:
        types = set(onto.objects(o, RDF.type))
        assert {OWL.NamedIndividual, spec} <= types, (o, types)


# -- A14 --------------------------------------------------------------------

def test_sosa_prefix_is_named_sosa():
    text = SYNTH_TTL.read_text()
    assert "@prefix sosa: <http://www.w3.org/ns/sosa/>" in text
    assert not re.search(r"(?<![\w:])ssn:", text)


# -- A16, A17 ---------------------------------------------------------------

def test_special_category_affiliations_not_subclass_of_dpv_class():
    g = _synthpkg_graph()
    scpd = URIRef("https://w3id.org/dpv#SpecialCategoryPersonalData")
    for c in ("PoliticalAffiliation", "ReligiousAffiliation", "UnionMembership"):
        assert (S(c), RDFS.subClassOf, scpd) not in g, c
        assert (S(c), RDFS.subClassOf, URIRef(LLMP_NS + "Community")) in g, c


# -- A18 --------------------------------------------------------------------

def test_functional_matches_shacl_maxcount_1():
    """A18: single-valuedness enforced by SHACL is part of the model."""
    g = oq.load()
    sh = Graph()
    for f in ("shapes.ttl", "shapes-config.ttl"):
        sh.parse(str(REPO / "ontology" / f), format="turtle")
    paths = set()
    for ps in sh.subjects(URIRef(SH + "maxCount"), Literal(1)):
        p = sh.value(ps, URIRef(SH + "path"))
        if isinstance(p, URIRef) and str(p).startswith((SYN, CFG)):
            paths.add(p)
    assert len(paths) >= 13, paths
    bad = [str(p) for p in paths if (p, RDF.type, OWL.FunctionalProperty) not in g]
    assert bad == [], bad


# -- A19 ... A36 + EXT ------------------------------------------------------

_TERM_TYPES = {OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty,
               OWL.AnnotationProperty, RDFS.Datatype}


def _own_subjects(g):
    return {s for s in g.subjects() if isinstance(s, URIRef) and str(s).startswith(SYN)
            and not str(s).startswith(CFG)}


def test_term_hygiene():
    """A19, A20, A21, A22, A23, A30, A32: every synthpkg term has an @en label
    and a comment, every individual is a NamedIndividual, language tags are
    present, no declaration block is duplicated, labels are unique, comments
    are not copy-pasted, rdfs:isDefinedBy is used on none."""
    g = _synthpkg_graph()
    subjects = _own_subjects(g)
    terms = [s for s in subjects if set(g.objects(s, RDF.type)) & _TERM_TYPES]
    problems = []
    for t in terms:
        if not any(isinstance(o, Literal) and o.language == "en" for o in g.objects(t, RDFS.label)):
            problems.append(f"no @en label: {t}")
        if not list(g.objects(t, RDFS.comment)):
            problems.append(f"no rdfs:comment: {t}")
    for s, p, o in g:
        if s in subjects and p in (RDFS.label, RDFS.comment, SKOS.note) \
                and isinstance(o, Literal) and not o.language:
            problems.append(f"untagged {p.n3(g.namespace_manager)} on {s}")
    for s in subjects:
        types = set(g.objects(s, RDF.type))
        if types and not types & (_TERM_TYPES | {OWL.Ontology}) \
                and OWL.NamedIndividual not in types:
            problems.append(f"individual without owl:NamedIndividual: {s}")
        if (s, RDFS.isDefinedBy, None) in g:
            problems.append(f"rdfs:isDefinedBy only on some terms: {s}")
    heads = re.findall(r"^(synthpkg:[A-Za-z0-9_\-]+) a ", SYNTH_TTL.read_text(), flags=re.M)
    problems += [f"declared twice: {h}" for h in sorted({h for h in heads if heads.count(h) > 1})]
    labels = {}
    for t in terms:
        for o in g.objects(t, RDFS.label):
            labels.setdefault(str(o).lower(), []).append(str(t))
    problems += [f"duplicate label {k!r}: {v}" for k, v in labels.items() if len(v) > 1]
    comments = {}
    for t in terms:
        for o in g.objects(t, RDFS.comment):
            comments.setdefault(str(o), []).append(str(t))
    problems += [f"copy-pasted comment on {v}" for v in comments.values() if len(v) > 1]
    assert problems == [], "\n".join(problems)


def test_extension_point_notes_match_their_term():
    g = _synthpkg_graph()
    for t in ("FreeBusyBlock", "AbsencePattern"):
        assert "privacy mechanism" not in str(g.value(S(t), SKOS.note)), t
    assert "app scenario" in str(g.value(S("ThirdPartyApp"), SKOS.note))


def test_domains_and_ranges_for_previously_unconstrained_terms():
    """A24, A25, A28."""
    g = _synthpkg_graph()
    assert set(g.objects(S("emittedBy"), RDFS.domain)) == {OWL.Thing}
    assert list(g.objects(S("requestedEntityAbsent"), RDFS.domain))
    assert set(g.objects(S("transportMode"), RDFS.domain)) == {URIRef(SCHEMA_NS + "ReservationPackage")}
    assert set(g.objects(S("contactRole"), RDFS.domain)) == {FOAF.Person}


def test_condition_phase_ordinal_renamed():
    """A26: no has-prefix on a datatype property; script and ontology agree."""
    g = _synthpkg_graph()
    assert (S("conditionPhaseOrdinal"), RDF.type, OWL.DatatypeProperty) in g
    assert (S("hasPhase"), RDF.type, None) not in g
    assert "hasPhase" not in (REPO / "scripts" / "convert_to_rdfstar.py").read_text()


def test_no_deprecated_terms_remain():
    """The ontology ships no superseded term (they were removed in 2026-12)."""
    g = _synthpkg_graph()
    assert not list(g.subjects(OWL.deprecated, None))
    for t in ("hasHomeCity", "EventVisibility", "relationshipNature", "Persona"):
        assert (S(t), None, None) not in g, t


def test_behaviour_constraint_declared_like_its_siblings():
    g = _synthpkg_graph()
    assert str(g.value(S("BehaviourConstraint"), RDFS.label)) == "Behaviour Constraint"
    assert (S("BehaviourConstraint"), RDFS.subClassOf, URIRef("http://www.w3.org/ns/prov#Entity")) in g


def test_no_internal_task_language_in_release_text():
    for f in ("synthpkg.ttl", "shapes.ttl", "shapes-config.ttl", "shapes-llmp-card.ttl"):
        text = (REPO / "ontology" / f).read_text()
        for pat in (r"later task", r"task 28f", r"requirement R7", r"\(R7\)", r"paper Listing"):
            assert not re.search(pat, text), (f, pat)


def test_header_metadata():
    """A34 + EXT-10: publisher is an IRI, seeAlso present, FHIR R5 stated."""
    g = _synthpkg_graph()
    onto = URIRef(SYN)
    assert all(isinstance(o, URIRef) for o in g.objects(onto, DCTERMS.publisher))
    assert list(g.objects(onto, DCTERMS.publisher))
    see = {str(o) for o in g.objects(onto, RDFS.seeAlso)}
    assert any("doi.org/10.5281/zenodo" in u for u in see)
    assert "https://hl7.org/fhir/R5/rdf.html" in see
    assert "R5" in str(g.value(onto, RDFS.comment))
    assert "dc:" not in re.findall(r"^@prefix (\w+):", SYNTH_TTL.read_text(), flags=re.M)


def test_disjointness_covers_record_and_phase_classes():
    """A35: extends the record-kind set; never makes phases disjoint with
    llmp:LifeEvent / llmp:PreferenceStatement."""
    g = _synthpkg_graph()
    members = set()
    for s in g.subjects(RDF.type, OWL.AllDisjointClasses):
        ms = set(Collection(g, g.value(s, OWL.members)))
        members |= ms
    for c in ("Merchant", "Visa", "LoanFact", "SalaryFact", "LifePhase",
              "HousingPhase", "EducationPhase"):
        assert S(c) in members, c
    assert URIRef(LLMP_NS + "LifeEvent") not in members
    assert URIRef(LLMP_NS + "PreferenceStatement") not in members


def test_future_rename_noted_on_generic_names():
    """A36."""
    g = _synthpkg_graph()
    for t in ("domain", "unit"):
        assert "rename" in str(g.value(S(t), SKOS.note)), t


# -- EXT-4, EXT-8, EXT-9, EXT-10, EXT-11 ------------------------------------

def test_introduced_in_admits_employment_roles():
    g = _synthpkg_graph()
    assert _domain_members(g, S("introducedIn")) == {
        S("PersonalRelationship"), URIRef(SCHEMA_NS + "EmployeeRole")}


def test_booking_links_are_documented_as_independent():
    """EXT-8: hasBooking runs to a reservation node, bookingForTrip from a
    payment transaction; the generator emits different nodes, so they are NOT
    inverses and must not be declared so."""
    g = _synthpkg_graph()
    assert (S("hasBooking"), OWL.inverseOf, S("bookingForTrip")) not in g
    assert (S("bookingForTrip"), OWL.inverseOf, S("hasBooking")) not in g
    assert "not an inverse" in str(g.value(S("bookingForTrip"), RDFS.comment))


def test_no_http_schema_org_in_own_modules():
    """EXT-9: the vendored LLMP SKOS files bind http://schema.org/ (unused,
    unmodified); our modules must not."""
    g = oq.load()
    bad = {str(t) for triple in g for t in triple if str(t).startswith("http://schema.org/")}
    assert bad == set(), bad
    assert "http://schema.org/" in (REPO / "ontology/external/llmp/SOURCE.md").read_text()


def test_loinc_iri_form_is_single_and_documented():
    """EXT-10: one LOINC IRI form (resolvable https://loinc.org/<code>)."""
    text = SYNTH_TTL.read_text()
    assert re.findall(r"^@prefix loinc: <([^>]+)>", text, flags=re.M) == ["https://loinc.org/"]
    assert "http://loinc.org" in text and "Coding.system" in text


def test_birth_date_encodings_documented():
    """EXT-11: schema:birthDate is the generalised public month-day form,
    llmp:hasBirthDate the private-only full date."""
    text = SYNTH_TTL.read_text()
    assert "schema:birthDate" in text and "llmp:hasBirthDate" in text
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES
    assert URIRef(LLMP_NS + "hasBirthDate") in {URIRef(str(p)) for p in PRIVATE_ONLY_PREDICATES}


# ---------------------------------------------------------------------------
# C1/C4: the checkers must fail on a known-bad input (liveness, F4)
# ---------------------------------------------------------------------------

_EX = "http://example.org/c1/"
_PREFIXES = """
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <http://example.org/c1/> .
"""


def _ttl(body: str) -> Graph:
    g = Graph()
    g.parse(data=_PREFIXES + body, format="turtle")
    return g


def test_typed_references_flags_untyped_range_target():
    g = _ttl("ex:p a owl:ObjectProperty ; rdfs:range ex:Untyped .")
    problems = oq.check_typed_references(g)
    assert len(problems) == 1 and "Untyped" in problems[0]


def test_typed_references_accepts_typed_range_target():
    g = _ttl("ex:p a owl:ObjectProperty ; rdfs:range ex:Typed . ex:Typed a owl:Class .")
    assert oq.check_typed_references(g) == []


def test_typed_references_descends_into_union_of_domain():
    g = _ttl("ex:A a owl:Class . ex:p a owl:ObjectProperty ; "
             "rdfs:domain [ a owl:Class ; owl:unionOf ( ex:A ex:Missing ) ] .")
    problems = oq.check_typed_references(g)
    assert len(problems) == 1 and "Missing" in problems[0]


def test_typed_references_descends_into_intersection_and_nested_expressions():
    g = _ttl("ex:A a owl:Class . ex:p a owl:ObjectProperty ; "
             "rdfs:range [ a owl:Class ; owl:intersectionOf ( ex:A "
             "[ a owl:Class ; owl:unionOf ( ex:A ex:Deep ) ] ) ] .")
    problems = oq.check_typed_references(g)
    assert len(problems) == 1 and "Deep" in problems[0]


def test_typed_references_flags_untyped_restriction_filler():
    g = _ttl("ex:A a owl:Class . ex:p a owl:ObjectProperty . ex:B a owl:Class ; "
             "rdfs:subClassOf [ a owl:Restriction ; owl:onProperty ex:p ; "
             "owl:someValuesFrom ex:Gone ] .")
    problems = oq.check_typed_references(g)
    assert any("Gone" in p for p in problems)


def test_consistency_flags_disjoint_conflict():
    g = _ttl("ex:A a owl:Class . ex:B a owl:Class ; owl:disjointWith ex:A . "
             "ex:x a ex:A , ex:B .")
    problems = oq.check_consistency(g)
    assert any("ex:x".replace("ex:", _EX) in p for p in problems), problems


def test_consistency_is_quiet_on_a_clean_graph():
    g = _ttl("ex:A a owl:Class . ex:B a owl:Class ; owl:disjointWith ex:A . "
             "ex:x a ex:A . ex:y a ex:B .")
    assert oq.check_consistency(g) == []


def test_data_consistency_flags_a_transaction_that_is_also_a_call_event(tmp_path):
    nq = tmp_path / "bad.nq"
    node = "<https://w3id.org/synthpkg/data/XX_test/e1>"
    nq.write_text(
        f"{node} <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> "
        f"<https://w3id.org/synthpkg/Transaction> <http://example.org/g> .\n"
        f"{node} <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> "
        f"<https://w3id.org/synthpkg/CallEvent> <http://example.org/g> .\n",
        encoding="utf-8")
    problems = oq.check_data_consistency(nq)
    assert any("XX_test/e1" in p for p in problems), problems


def test_data_consistency_flags_an_ill_typed_literal():
    """OWL 2 RL (dt-not-type) rejects a lexical form outside its datatype's
    value space. It does not compare a literal's datatype with rdfs:range;
    that is SHACL's job (tests/test_liveness.py)."""
    onto = _ttl("ex:n a owl:DatatypeProperty ; rdfs:range xsd:integer .")
    data = _ttl('ex:x ex:n "twelve"^^xsd:integer .')
    problems = oq.check_graph_consistency(data, onto)
    assert any("twelve" in p or "dt" in p.lower() or "integer" in p for p in problems), problems


# -- C9 -----------------------------------------------------------------------

def untagged_own_labels(g):
    """IRIs of synthpkg/pkgc terms whose rdfs:label is not a language-tagged string."""
    return sorted(str(s) for s, o in g.subject_objects(RDFS.label)
                  if str(s).startswith("https://w3id.org/synthpkg") and not o.language)


def test_every_own_label_has_a_language_tag():
    """GEN-14: an rdfs:label on a synthpkg/pkgc term is a language-tagged string."""
    for f in ("synthpkg.ttl", "privpkg-config.ttl", "calibration.ttl"):
        g = Graph().parse(str(REPO / "ontology" / f), format="turtle")
        assert untagged_own_labels(g) == [], f


def test_language_tag_check_fires_on_an_untagged_label():
    g = _ttl('ex:A a owl:Class ; rdfs:label "no tag" . <https://w3id.org/synthpkg/B> rdfs:label "no tag" .')
    assert untagged_own_labels(g) == ["https://w3id.org/synthpkg/B"]


_OOPS_XML = (
    '<?xml version="1.0"?><oops:OOPSResponse xmlns:oops="http://www.oeg-upm.net/oops">'
    "<oops:Pitfall><oops:Code>P08</oops:Code><oops:Name>Missing annotations</oops:Name>"
    "<oops:Importance>Minor</oops:Importance>"
    "<oops:NumberAffectedElements>3</oops:NumberAffectedElements></oops:Pitfall>"
    "</oops:OOPSResponse>")


class _FakeResponse:
    def __init__(self, text):
        self._text = text

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._text.encode("utf-8")


def test_run_oops_saves_the_raw_response(monkeypatch, tmp_path):
    from rdflib import Graph

    monkeypatch.setattr(oq.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResponse(_OOPS_XML))
    raw = tmp_path / "sub" / "oops-x.xml"
    found = oq.run_oops(Graph(), raw_out=raw)
    assert found == [("Minor", "P08", "Missing annotations", "3")]
    assert raw.read_text(encoding="utf-8") == _OOPS_XML


def test_run_oops_does_not_save_an_error_envelope(monkeypatch, tmp_path):
    import pytest
    from rdflib import Graph

    bad = '<oops:OOPSResponse><oops:Response>unexpected_error</oops:Response></oops:OOPSResponse>'
    monkeypatch.setattr(oq.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResponse(bad))
    raw = tmp_path / "oops-x.xml"
    with pytest.raises(OSError):
        oq.run_oops(Graph(), raw_out=raw)
    assert not raw.exists()


def test_phase_classes_are_bio_events_not_owl_time_intervals():
    """Phases are dated by schema:startDate/endDate; they are not OWL-Time intervals (O9)."""
    from rdflib import Graph, URIRef
    from rdflib import RDFS

    g = Graph().parse(str(REPO / "ontology" / "synthpkg.ttl"), format="turtle")
    interval = URIRef("http://www.w3.org/2006/time#ProperInterval")
    event = URIRef("http://purl.org/vocab/bio/0.1/Event")
    for name in ("LifePhase", "HousingPhase", "EducationPhase", "RelationshipStatus"):
        cls = URIRef("https://w3id.org/synthpkg/" + name)
        assert (cls, RDFS.subClassOf, interval) not in g, name
        assert (cls, RDFS.subClassOf, event) in g, name
