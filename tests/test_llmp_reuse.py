"""LLMP is reused directly in public data; private facts sit behind private subproperties.

One generated persona (seed 2, ``persona_002``, 180-day window, as in
``tests/test_persona_card.py``) is checked against the ontology and the privacy list.
Tests that need the extended emitters (``LIFE_EVENT_KINDS``, the new predicates in the
generated graphs) import their symbols inside the test and stay red until 2b lands.
"""
from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path

import pytest
from rdflib import ConjunctiveGraph, Graph, Literal, OWL, RDF, URIRef
from rdflib.namespace import SKOS

from privpkg.card import CARD_NAME, write_card
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import LLMP, NAMED_GRAPHS, PRIVPKG, ns_for

REPO = Path(__file__).resolve().parents[1]
GOLDEN_OSM_SHA256 = "e9ac492ef93ad5404e33a65f5c808382283f8f8679fbf325209c01c014da4678"
GOLDEN = REPO / "tests" / "fixtures" / "card_golden" / "persona_card.ttl"
SCHEMA_NS = "https://schema.org/"
SDATE, EDATE = URIRef(SCHEMA_NS + "startDate"), URIRef(SCHEMA_NS + "endDate")

pytestmark = pytest.mark.filterwarnings(
    "ignore:ConjunctiveGraph is deprecated:DeprecationWarning")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    gc = dataclasses.replace(
        DEFAULT_GEN_CONFIG,
        timeline=dict(DEFAULT_GEN_CONFIG.timeline, window_days=180))
    fac = PersonaFactory(seed=2, locale_config=get_locale("AT"), generation_config=gc)
    p = fac.generate_batch(2)[1]
    cg = ConjunctiveGraph()
    generate_persona(p, cg, _build_narrative(p, None, None), sensor_days=30)
    graphs = {name: cg.get_context(iri) for name, iri in NAMED_GRAPHS.items()}
    d = tmp_path_factory.mktemp("card")
    card_path = write_card(d, graphs["private_truth"], ns_for(p)[p.id],
                           observed=graphs["observed_pkg"])
    return p, graphs, card_path


@pytest.fixture(scope="module")
def ontology() -> Graph:
    g = Graph()
    g.parse(str(REPO / "ontology" / "synthpkg.ttl"), format="turtle")
    return g


def _synthpkg_terms_used(g: Graph) -> set[URIRef]:
    ns = str(PRIVPKG)
    terms = {p for p in g.predicates() if isinstance(p, URIRef)}
    terms |= {o for o in g.objects(None, RDF.type) if isinstance(o, URIRef)}
    return {t for t in terms if str(t).startswith(ns)}


# --- ontology ---------------------------------------------------------------

def test_no_closematch(ontology):
    assert list(ontology.triples((None, SKOS.closeMatch, None))) == []


def test_new_private_properties_are_llmp_subproperties(ontology):
    from rdflib import RDFS
    assert (PRIVPKG["hasDietaryPreference"], RDFS.subPropertyOf, LLMP["hasPreference"]) in ontology
    assert (PRIVPKG["hasPrivateLifeEvent"], RDFS.subPropertyOf, LLMP["hasLifeEvent"]) in ontology
    for name in ("hasDietaryPreference", "hasPrivateLifeEvent"):
        assert (PRIVPKG[name], OWL.deprecated, None) not in ontology, name


def test_twins_are_absent_from_the_ontology(ontology):
    """The former twins of LLMP properties were removed, not kept as deprecated."""
    for name in ("hasInterest", "hasLifePhase", "hasHousingPhase",
                 "hasEducationPhase", "hasRelationshipStatus"):
        assert (PRIVPKG[name], None, None) not in ontology, name
    assert not list(ontology.subjects(OWL.deprecated, None))


# --- generated data ---------------------------------------------------------

def test_no_deprecated_term_in_generated_data(built, ontology):
    _, graphs, card_path = built
    deprecated = {s for s in ontology.subjects(OWL.deprecated, Literal(True))}
    card = Graph()
    card.parse(str(card_path), format="turtle")
    offenders = {}
    for name, g in [*graphs.items(), ("card", card)]:
        bad = _synthpkg_terms_used(g) & deprecated
        if bad:
            offenders[name] = sorted(str(t) for t in bad)
    assert offenders == {}


def test_dietary_preference_not_observed(built):
    p, graphs, card_path = built
    me = ns_for(p)[p.id]
    dietary = PRIVPKG["hasDietaryPreference"]
    priv, obs = graphs["private_truth"], graphs["observed_pkg"]
    nodes = list(priv.objects(me, dietary))
    assert len(nodes) == 1
    assert (None, dietary, None) not in obs
    assert (nodes[0], None, None) not in obs and (None, None, nodes[0]) not in obs
    assert (None, RDF.type, PRIVPKG["DietaryPreference"]) not in obs
    card = Graph()
    card.parse(str(card_path), format="turtle")
    assert (me, LLMP["hasPreference"], nodes[0]) in card
    assert (None, dietary, None) not in card


def test_card_unchanged_golden(built):
    """The card of the fixture persona is byte-identical to the golden card taken before the
    LLMP reuse. The golden file holds no blank nodes, so byte identity is valid (``write_card``
    serialises sorted). Runs only with the author's recorded Klagenfurt OSM snapshot (street names
    depend on it); otherwise it skips."""
    cached = REPO / ".osm_cache" / "Klagenfurt_AT.pkl"   # the fixture persona lives in Klagenfurt
    if not cached.is_file() or hashlib.sha256(cached.read_bytes()).hexdigest() != GOLDEN_OSM_SHA256:
        pytest.skip("needs the Klagenfurt OSM snapshot the golden card was recorded with (street names depend on it)")
    golden = GOLDEN.read_bytes()
    assert b"_:" not in golden
    assert built[2].name == CARD_NAME
    assert built[2].read_bytes() == golden


def test_private_life_events_not_observed(built):
    from privpkg.generator.llmp_persona import LIFE_EVENT_KINDS, life_event_property
    assert LIFE_EVENT_KINDS
    for kind in LIFE_EVENT_KINDS:
        assert life_event_property(kind) == PRIVPKG["hasPrivateLifeEvent"], kind
    with pytest.raises(KeyError):
        life_event_property("no_such_kind")

    p, graphs, _ = built
    me = ns_for(p)[p.id]
    priv, obs = graphs["private_truth"], graphs["observed_pkg"]
    events = list(priv.objects(me, PRIVPKG["hasPrivateLifeEvent"]))
    assert events, "the fixture persona has point life events"
    assert (None, PRIVPKG["hasPrivateLifeEvent"], None) not in obs
    for e in events:
        assert (me, LLMP["hasLifeEvent"], e) not in priv, \
            "point life events use the private subproperty, not the bare LLMP property"
    for e in events:
        assert (e, None, None) not in obs and (None, None, e) not in obs


_PHASES = (("LifePhase", "hasLifeEvent"), ("HousingPhase", "hasResidenceEvent"),
           ("EducationPhase", "hasEducationTrainingEvent"))


def test_phases_use_llmp_event_properties(built):
    p, graphs, _ = built
    me = ns_for(p)[p.id]
    priv, obs = graphs["private_truth"], graphs["observed_pkg"]
    seen = 0
    for cls, prop in _PHASES:
        nodes = set(obs.subjects(RDF.type, PRIVPKG[cls]))
        for n in nodes:
            assert (me, LLMP[prop], n) in obs, (cls, n)
            assert (n, SDATE, None) in obs, (cls, n, "schema:startDate")
            assert (n, URIRef("http://www.w3.org/2006/time#hasBeginning"), None) not in obs
        seen += len(nodes)
    assert seen, "the fixture persona has phases"
    assert set(obs.subjects(RDF.type, PRIVPKG["LifePhase"])), "life phases are emitted"

    statuses = set(priv.subjects(RDF.type, PRIVPKG["RelationshipStatus"]))
    assert statuses, "the fixture persona has relationship statuses"
    for n in statuses:
        assert (me, LLMP["hasRelationshipEvent"], n) in priv
        assert (n, SDATE, None) in priv
    assert not set(obs.subjects(RDF.type, PRIVPKG["RelationshipStatus"]))
    assert (None, LLMP["hasRelationshipEvent"], None) not in obs


def test_observed_closure_consistent(built):
    """F30: the OWL RL closure of one persona's observed graph plus the ontologies has no
    disjointness violation (interest items now carry llmp:PreferenceStatement via RDFS)."""
    from experiments.eswc.entailment_checks import unintended_entailments
    from experiments.eswc.ontologies import ontology_modules
    from privpkg.generator.background import add_background_knowledge
    obs = built[1]["observed_pkg"]
    for term in ("hasInterest", "hasLifeEvent", "hasResidenceEvent"):   # the closure exercises the LLMP terms
        assert (None, LLMP[term], None) in obs, term
    bg = Graph()
    add_background_knowledge(bg)
    res = unintended_entailments(built[1]["observed_pkg"], bg, ontology_modules(), set(), Graph())
    assert res["disjoint_type_conflicts"] == 0


def test_protects_keys_follow_the_private_list():
    """CCQ2 ``pkgc:protects`` is keyed by local name: every key is on the private list, the
    relationship status moved to ``hasRelationshipEvent``, and the two new private
    subproperties add no entry (their LLMP parents were never in the table)."""
    from privpkg.generator.instantiation import _PROTECTS
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES
    locals_ = {str(p).rsplit("/", 1)[-1].rsplit("#", 1)[-1] for p in PRIVATE_ONLY_PREDICATES}
    assert set(_PROTECTS) <= locals_
    assert _PROTECTS["hasRelationshipEvent"] == "PrivateRelationship"
    assert "hasRelationshipStatus" not in _PROTECTS
    assert not {"hasDietaryPreference", "hasPrivateLifeEvent"} & set(_PROTECTS)
    assert set(_PROTECTS.values()) == {"HealthCondition", "FinancialData", "PrivateRelationship",
                                       "SensitiveAffiliation", "ConfidentialWorkProject"}
