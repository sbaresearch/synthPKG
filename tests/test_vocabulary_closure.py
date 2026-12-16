"""The ontology and the artifact must describe the same vocabulary.

Two failures are possible and both were real before 2026-09-20:

* the generator emitted 35 terms in the `synthpkg:` namespace that the ontology
  never declared -- including the ten observable properties every sensor
  reading points at, and the whole cross-persona link layer. Neither SHACL nor
  an OWL reasoner catches that: an undeclared IRI is simply an individual.
* the ontology declared a privacy-evaluation layer (attackers, sanitizers,
  leakage metrics) that nothing in the repository produces, with no way for a
  reader to tell those terms apart from the ones a dataset actually contains.

`scripts/vocab_closure.py` decides both questions mechanically. This test is
the contract: it fails on a new undeclared term, on a documented term that does
not exist, and on a declared term that is neither exercised nor explicitly
marked an extension point or deprecated.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import vocab_closure  # noqa: E402


@pytest.fixture(scope="module")
def result():
    return vocab_closure.check(REPO, vocab_closure.DEFAULT_DATASET)


def test_closure_holds(result):
    errors, _summary = result
    assert errors == [], "vocabulary closure broken:\n  " + "\n  ".join(errors)


def test_every_declared_term_has_a_status(result):
    """Exercised, extension point or deprecated — no fourth category."""
    _errors, summary = result
    accounted = (summary["exercised"] + summary["extension_points"]
                 + summary["deprecated"])
    assert accounted == summary["declared"], (
        f"{summary['declared'] - accounted} declared terms have no status")


def test_deprecated_terms_name_their_replacement():
    """A deprecation that does not say what to use instead is a dead end."""
    from rdflib import Literal, OWL
    from rdflib.namespace import DCTERMS

    _declared, onto = vocab_closure.declared_terms(REPO)
    missing = [str(s) for s, _, o in onto.triples((None, OWL.deprecated, None))
               if o == Literal(True) and not list(onto.objects(s, DCTERMS.isReplacedBy))]
    assert missing == [], f"deprecated with no dcterms:isReplacedBy: {missing}"


def test_extension_points_explain_themselves():
    """Every extension point says what a downstream study would use it for."""
    from rdflib import SKOS, URIRef

    _declared, onto = vocab_closure.declared_terms(REPO)
    silent = [s for s in vocab_closure.extension_points(onto)
              if not list(onto.objects(URIRef(s), SKOS.note))]
    assert silent == [], f"extension points with no skos:note: {silent}"


def test_observable_properties_are_declared():
    """Every object of sosa:observedProperty in the sample is a declared term.

    The sensor domain is unreadable without them: an observation says it
    measured <https://w3id.org/synthpkg/steps> and nothing more.
    """
    from rdflib import Dataset, URIRef

    dataset = vocab_closure.DEFAULT_DATASET
    if dataset is None:
        pytest.skip("released sample missing")
    ds = Dataset()
    ds.parse(str(dataset), format="nquads")
    observed = {str(o) for _s, _p, o, _g in
                ds.quads((None, URIRef("http://www.w3.org/ns/sosa/observedProperty"),
                          None, None))}
    assert observed, "sample has no observations"
    declared, _onto = vocab_closure.declared_terms(REPO)
    assert observed <= set(declared), (
        f"undeclared observable properties: {sorted(observed - set(declared))}")


LLMP_IRI = "https://w3id.org/llm-persona/0.1.1"
LLMP_NS = "https://w3id.org/llm-persona#"
BIO_NS = "http://purl.org/vocab/bio/0.1/"
REL_NS = "http://purl.org/vocab/relationship/"
PRIV = "https://w3id.org/synthpkg/"


def test_bench_imports_llmp():
    from rdflib import OWL, URIRef

    _declared, onto = vocab_closure.declared_terms(REPO)
    assert (URIRef(PRIV), OWL.imports, URIRef(LLMP_IRI)) in onto


def test_llmp_extension_terms_declared():
    from rdflib import RDFS, URIRef

    _declared, onto = vocab_closure.declared_terms(REPO)
    has_rel = URIRef(LLMP_NS + "hasRelationship")
    for name in ("estrangedRelativeOf", "supportGroupContactOf", "secretFriendOf"):
        assert (URIRef(PRIV + name), RDFS.subPropertyOf, has_rel) in onto, name
    event = URIRef(BIO_NS + "Event")
    for name in ("LifeEvent", "LifePhase", "HousingPhase", "EducationPhase",
                 "RelationshipStatus", "ParentalStatus"):
        assert (URIRef(PRIV + name), RDFS.subClassOf, event) in onto, name
    pref = URIRef(LLMP_NS + "PreferenceStatement")
    for name in ("EntertainmentPreference", "DietaryPreference"):
        assert (URIRef(PRIV + name), RDFS.subClassOf, pref) in onto, name


def test_external_terms_used_are_declared():
    """Closure extended to the LLMP, LLMPV, BIO and REL namespaces."""
    declared = vocab_closure.external_declared_terms(REPO)
    referenced = vocab_closure.referenced_external_terms(REPO)
    undeclared = {str(t): sorted(src) for t, src in referenced.items()
                  if t not in declared}
    assert undeclared == {}, f"external terms used but not declared: {undeclared}"


def test_external_term_collector_recognises_both_spellings(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "m.py").write_text(
        'a = LLMP.hasRelationship\nb = BIO["Event"]\nc = REL.friendOf\n'
        'd = LLMPV.x\n', encoding="utf-8")
    (tmp_path / "queries").mkdir()
    (tmp_path / "queries" / "q.rq").write_text(
        "SELECT * WHERE { ?s llmp:hasInterest ?o . ?o bio:date ?d }\n"
        "# rel:ignoredInComment\n"
        "FILTER(?u = <http://example.org/rel:notATerm>)\n", encoding="utf-8")
    (tmp_path / "queries" / "x.bak-1").mkdir()
    (tmp_path / "queries" / "x.bak-1" / "old.rq").write_text(
        "?s llmp:fromBackup ?o", encoding="utf-8")
    got = {str(t) for t in vocab_closure.referenced_external_terms(
        tmp_path, (("scripts", "**/*.py"), ("queries", "**/*")))}
    assert got == {LLMP_NS + "hasRelationship", BIO_NS + "Event",
                   REL_NS + "friendOf", "https://w3id.org/llm-persona/vocab/x",
                   LLMP_NS + "hasInterest", BIO_NS + "date"}


def test_external_scan_covers_the_bench_ontology():
    """The axioms in synthpkg.ttl are scanned, not just the generator."""
    referenced = vocab_closure.referenced_external_terms(REPO)
    from rdflib import URIRef
    assert URIRef(REL_NS + "lostContactWith") in referenced
    assert URIRef(LLMP_NS + "hasRelationship") in referenced


def test_llmp_extension_axioms_in_detail():
    from rdflib import Literal, OWL, RDF, RDFS, SKOS, URIRef
    from rdflib.namespace import DCTERMS, FOAF

    _declared, g = vocab_closure.declared_terms(REPO)
    P = lambda n: URIRef(PRIV + n)
    L = lambda n: URIRef(LLMP_NS + n)

    assert (P("secretFriendOf"), RDFS.subPropertyOf, URIRef(REL_NS + "friendOf")) in g
    assert (P("estrangedRelativeOf"), RDFS.subPropertyOf,
            URIRef(REL_NS + "lostContactWith")) in g
    for n in ("estrangedRelativeOf", "supportGroupContactOf", "secretFriendOf"):
        assert (P(n), RDFS.domain, L("LLMPersona")) in g, n
        assert (P(n), RDFS.range, FOAF.Person) in g, n
    for n in ("PoliticalAffiliation", "ReligiousAffiliation", "UnionMembership"):
        assert (P(n), RDFS.subClassOf, L("Community")) in g, n
    expected = {"archetype": "hasPersonaLiteralFeature",
                "workMode": "hasBiographicalIdentityLiteralFeature",
                "heightCm": "hasPersonalIdentityLiteralFeature",
                "weightKg": "hasPersonalIdentityLiteralFeature",
                "bodyMassIndex": "hasPersonalIdentityLiteralFeature"}
    for prop, parent in expected.items():
        assert (P(prop), RDFS.subPropertyOf, L(parent)) in g, prop
    for prop in ("hasHousingPhase", "hasEducationPhase", "hasLifePhase",
                 "hasRelationshipStatus"):
        # A phase/status period is itself an LLMP life event of the persona, so the
        # LLMP property carries it and the former twin is gone from the ontology.
        assert (P(prop), None, None) not in g, prop
        assert (None, None, P(prop)) not in g, prop
    assert (P("ArchetypeScheme"), RDF.type, SKOS.ConceptScheme) in g
    concepts = set(g.subjects(SKOS.inScheme, P("ArchetypeScheme")))
    assert len(concepts) == 12
    assert all((c, RDF.type, SKOS.Concept) in g for c in concepts)
    assert (P("PersonaArchetype"), None, None) not in g


def test_emitted_term_problems_flags_undeclared_and_incomplete():
    from rdflib import Graph, RDF, URIRef

    g = Graph()
    ex = URIRef("http://example.org/x")
    g.add((ex, URIRef(PRIV + "noSuchProperty"), ex))
    g.add((ex, RDF.type, URIRef(PRIV + "NoSuchClass")))
    problems = vocab_closure.emitted_term_problems(g, REPO)
    assert any("noSuchProperty" in p for p in problems)
    assert any("NoSuchClass" in p for p in problems)


def test_vocab_closure_smoke(tmp_path):
    """Every privpkg/LLMP term a freshly generated dataset emits is fully declared."""
    from privpkg.generator.main import generate

    ds = generate(tmp_path, count=4, seed=42, use_llm_narrative=False,
                  sensor_days=7, workers=1)
    problems = vocab_closure.emitted_term_problems(ds, REPO)
    assert problems == [], "undeclared or incomplete terms:\n  " + "\n  ".join(problems)
    # The paper's own closure check, on the same fresh data.
    errors, summary, _ = _closure_on(ds, tmp_path)
    assert errors == [] and summary["undeclared"] == 0, errors


def test_every_lab_in_the_generator_schedule_is_declared():
    """Lab observable properties occur only as objects of sosa:observedProperty,
    so a smoke seed that lacks the condition would never notice a missing one."""
    from rdflib import RDF, RDFS, URIRef
    from privpkg.generator.health import _LAB_SCHEDULE

    declared, onto = vocab_closure.declared_terms(REPO)
    names = {t["name"].replace(" ", "_") for labs in _LAB_SCHEDULE.values() for t in labs}
    assert names
    for n in sorted(names):
        iri = PRIV + n
        assert iri in declared, f"lab observable property not declared: {n}"
        assert (URIRef(iri), RDF.type, URIRef("http://www.w3.org/ns/sosa/ObservableProperty")) in onto, n
        assert list(onto.objects(URIRef(iri), RDFS.label)), n


def _closure_on(ds, tmp_path):
    nq = tmp_path / "closure.nq"
    ds.serialize(destination=str(nq), format="nquads")
    errors, summary = vocab_closure.check(REPO, nq)
    return errors, summary, vocab_closure.emitted_term_problems(ds, REPO)


@pytest.mark.slow
def test_vocab_closure_every_archetype(tmp_path):
    """One persona per archetype, the paper's own check() and the term check both clean."""
    from privpkg.generator.main import generate
    from privpkg.generator.personas import ARCHETYPES, PersonaFactory

    factory = PersonaFactory(seed=777)
    personas = [factory.generate(archetype=a) for a in ARCHETYPES]
    assert len(personas) == 12
    ds = generate(tmp_path, personas=personas, seed=777, use_llm_narrative=False,
                  sensor_days=120, workers=1)
    errors, summary, problems = _closure_on(ds, tmp_path)
    assert errors == [], errors
    assert summary["undeclared"] == 0
    assert problems == [], problems


def test_diagram_renderer_does_not_count_as_use():
    """The ontology-diagram script names synthpkg:Persona (deprecated) to draw
    it; that must not make the term count as exercised (regression: e16a5fc)."""
    refs = vocab_closure.referenced_terms(REPO)
    srcs = refs.get(vocab_closure.PRIVPKG_NS + "Persona", set())
    assert not any("gen_ontology_diagram" in s for s in srcs), srcs


# -- C5: closure over rdfs:subClassOf / rdfs:subPropertyOf --------------------

_MINI_HEAD = """\
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix synthpkg: <https://w3id.org/synthpkg/> .
"""


def _mini_repo(tmp_path, ttl: str, py: str):
    (tmp_path / "ontology").mkdir()
    (tmp_path / "ontology" / "synthpkg.ttl").write_text(_MINI_HEAD + ttl, encoding="utf-8")
    (tmp_path / "ontology" / "privpkg-config.ttl").write_text(_MINI_HEAD, encoding="utf-8")
    (tmp_path / "privpkg").mkdir()
    (tmp_path / "privpkg" / "gen.py").write_text(py, encoding="utf-8")
    return tmp_path


def test_check_flags_extension_point_with_exercised_subclass(tmp_path):
    """A class marked 'never emitted' that has an emitted subclass is
    exercised by RDFS entailment: the marker is wrong and the check must say so."""
    repo = _mini_repo(tmp_path, """
synthpkg:Super a owl:Class ; synthpkg:termStatus "extension-point" .
synthpkg:Sub a owl:Class ; rdfs:subClassOf synthpkg:Super .
""", 'x = PRIVPKG["Sub"]\n')
    errors, _ = vocab_closure.check(repo)
    assert any("actually exercised: synthpkg:Super" in e for e in errors), errors


def test_check_flags_extension_property_with_exercised_subproperty(tmp_path):
    repo = _mini_repo(tmp_path, """
synthpkg:superP a owl:ObjectProperty ; synthpkg:termStatus "extension-point" .
synthpkg:subP a owl:ObjectProperty ; rdfs:subPropertyOf synthpkg:superP .
""", 'x = PRIVPKG["subP"]\n')
    errors, _ = vocab_closure.check(repo)
    assert any("actually exercised: synthpkg:superP" in e for e in errors), errors


def test_check_counts_a_superclass_of_an_exercised_class_as_exercised(tmp_path):
    repo = _mini_repo(tmp_path, """
synthpkg:Super a owl:Class .
synthpkg:Sub a owl:Class ; rdfs:subClassOf synthpkg:Super .
""", 'x = PRIVPKG["Sub"]\n')
    errors, summary = vocab_closure.check(repo)
    assert errors == [] and summary["exercised"] == 2, errors


def test_check_still_flags_a_class_nothing_reaches(tmp_path):
    repo = _mini_repo(tmp_path, """
synthpkg:Lonely a owl:Class .
synthpkg:Sub a owl:Class .
""", 'x = PRIVPKG["Sub"]\n')
    errors, _ = vocab_closure.check(repo)
    assert any("never exercised" in e and "synthpkg:Lonely" in e for e in errors), errors


def test_summary_counts_classes_and_properties_by_status(tmp_path):
    repo = _mini_repo(tmp_path, """
synthpkg:Used a owl:Class .
synthpkg:Spare a owl:Class ; synthpkg:termStatus "extension-point" .
synthpkg:Old a owl:Class ; owl:deprecated true .
synthpkg:linksTo a owl:ObjectProperty .
synthpkg:label2 a owl:DatatypeProperty ; synthpkg:termStatus "extension-point" .
synthpkg:oldProp a owl:DatatypeProperty ; owl:deprecated true .
synthpkg:note a owl:AnnotationProperty .
""", 'x = PRIVPKG["Used"]\\n')
    s = vocab_closure.vocab_summary(repo)
    assert s["classes"] == {"emitted": 1, "extension_point": 1, "deprecated": 1}
    assert s["properties"] == {"emitted": 2, "extension_point": 1, "deprecated": 1}
    assert (s["object_properties"], s["datatype_properties"]) == (1, 2)
    assert s["other_properties"] == 1   # the annotation property counts as a property
    assert s["total_terms"] == 7
    assert "classes: 3 (1 emitted, 1 extension point, 1 deprecated)" in vocab_closure.format_summary(s)


@pytest.mark.parametrize("doc", ["ontology/README.md", "docs/vocabulary_rationale.md"])
def test_documented_counts_are_the_summary_output(doc):
    """F2: no hand-typed counts; the block between the markers is --summary verbatim."""
    text = (REPO / doc).read_text(encoding="utf-8")
    start = text.index("<!-- vocab-summary:start")
    opened = text.index("\n```\n", start) + 5
    block = text[opened:text.index("\n```", opened)]
    assert block == vocab_closure.format_summary(vocab_closure.vocab_summary(REPO)), (
        f"{doc}: counts are stale; paste `scripts/vocab_closure.py --summary`")
