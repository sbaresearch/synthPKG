"""The instantiation description must answer its competency questions.

Each test names the CCQ it covers (ontology/config_competency_questions.md).
A vocabulary whose questions cannot be answered on generated output is a
document, not a contract.
"""
from __future__ import annotations

import pytest
from rdflib import Graph, Namespace, RDF, URIRef

from privpkg.generator.instantiation import (PKGC, add_instantiation_description,
                                             instantiation_iri)

LOC = Namespace("https://w3id.org/synthpkg/locale/")
PROV = Namespace("http://www.w3.org/ns/prov#")


@pytest.fixture(scope="module")
def described() -> Graph:
    g = Graph()
    add_instantiation_description(g, "testhash", locales=("AT", "US"))
    return g


def test_ccq1_domains_and_their_projections(described):
    """CCQ1: which domains, emitted by which projection?"""
    from privpkg.projections import PROJECTIONS
    inst = instantiation_iri("testhash")
    domains = set(described.objects(inst, PKGC.declaresDomain))
    assert len(domains) == len(PROJECTIONS) - 1, "core is infrastructure, not a domain"
    for d in domains:
        mods = list(described.objects(d, PKGC.projectionModule))
        assert len(mods) == 1 and str(mods[0]).startswith("privpkg.projections.")


def test_ccq2_policy_names_what_it_withholds(described):
    """CCQ2: the withheld predicate families are enumerable from the graph."""
    from privpkg.eval.post_refine import PRIVATE_ONLY_PREDICATES
    policy = next(described.subjects(RDF.type, PKGC.DisclosurePolicy))
    withheld = set(described.objects(policy, PKGC.withholdsPredicate))
    assert withheld == set(PRIVATE_ONLY_PREDICATES), \
        "the described policy has drifted from the enforced one"


def test_ccq3_generalisation_distinguishes_itself_from_withholding(described):
    """CCQ3: a generalisation says what is reduced AND what replaces it."""
    rule = next(described.subjects(RDF.type, PKGC.GeneralisationRule))
    assert list(described.objects(rule, PKGC.generalisedPredicate))
    exposed = list(described.objects(rule, PKGC.exposedAs))
    assert exposed and "addressLocality" in str(exposed[0])


def test_ccq4_archetypes_carry_their_dimensions(described):
    """CCQ4: every archetype varies along at least one dimension."""
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    inst = instantiation_iri("testhash")
    arch = list(described.objects(inst, PKGC.declaresArchetype))
    assert len(arch) == len(DEFAULT_GEN_CONFIG.archetypes)
    for a in arch:
        assert list(described.objects(a, PKGC.variesAlong)), f"{a} has no dimension"


def test_ccq5_locales_point_at_published_facts(described):
    """CCQ5: each locale resolves to an RDF document of world facts."""
    inst = instantiation_iri("testhash")
    locales = list(described.objects(inst, PKGC.declaresLocale))
    assert {str(l).rsplit("/", 1)[-1] for l in locales} == {"AT", "US"}
    for l in locales:
        assert list(described.objects(l, PKGC.suppliesFacts))


def test_locale_fact_files_are_current():
    """The published world facts must match the YAML they are derived from."""
    import subprocess, sys, pathlib
    repo = pathlib.Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "scripts/emit_locale_facts.py", "--check"],
                       cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_locale_facts_exclude_sampling_parameters():
    """Vote shares are sampling weights, not election results: they must not
    be published as if the generator asserted them."""
    g = Graph()
    g.parse("ontology/locales/at.ttl", format="turtle")
    literals = [str(o) for o in g.objects(None, None) if isinstance(o, type(next(iter(g.objects()))))]
    parties = [s for s in g.subjects(RDF.type, URIRef("https://schema.org/PoliticalParty"))]
    assert parties, "parties should be published by name"
    for p in parties:
        preds = {str(x) for x in g.predicates(p, None)}
        assert not any("probab" in x or "share" in x or "weight" in x for x in preds)


def test_shapes_accept_the_description(described):
    pyshacl = pytest.importorskip("pyshacl")
    shapes = Graph(); shapes.parse("ontology/shapes-config.ttl", format="turtle")
    conforms, _, text = pyshacl.validate(described, shacl_graph=shapes, advanced=True)
    assert conforms, text


def test_vocabulary_has_no_orphan_terms():
    """Every term must be reachable from a competency question — enforced by
    requiring it to appear in the CQ document."""
    import pathlib, re
    voc = Graph(); voc.parse("ontology/privpkg-config.ttl", format="turtle")
    cqs = pathlib.Path("ontology/config_competency_questions.md").read_text()
    terms = {str(s).rsplit("/", 1)[-1] for s in voc.subjects()
             if str(s).startswith(str(PKGC)) and str(s) != str(PKGC)}
    missing = sorted(t for t in terms if t and t not in cqs)
    assert not missing, f"terms answering no competency question: {missing}"
