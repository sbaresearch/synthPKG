"""relationships, communities, preferences and life events in LLMP terms."""
from __future__ import annotations

import dataclasses

import pytest
from rdflib import Graph, RDF, XSD
from rdflib.namespace import FOAF, SKOS

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.llmp_persona import (
    LIFE_EVENT_KINDS, NATURE_TO_PROPERTY, _DPV_CATEGORY_BY_NATURE,
    add_dietary_preference, add_relationships, life_event_property, topic_iri)
from privpkg.generator.main import _build_narrative
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import DATA, DPV, LLMP, LLMPV, PRIVPKG, REL
from privpkg.projections import PROJECTIONS, BackgroundKnowledge, build_generator_state

_LEGACY = (PRIVPKG.hasPrivateRelationship, PRIVPKG.relationshipNature,
           PRIVPKG.hasEntertainmentPreference,
           PRIVPKG.hasAffiliation, PRIVPKG.hasLifeEvent)


def _state(seed=42):
    fac = PersonaFactory(seed=seed, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    p = dataclasses.replace(p, political_affiliation="Grüne",
                            religious_affiliation="Catholic",
                            union_affiliation="Gewerkschaft X")
    nar = dataclasses.replace(_build_narrative(p, None, None),
                              private_relationships=[
        {"name": f"Contact {n}", "nature": n} for n in NATURE_TO_PROPERTY])
    state = build_generator_state(p, nar, sensor_days=7)
    kb = BackgroundKnowledge(locale_config=p.locale_config,
                             generation_config=p.generation_config)
    return p, nar, state, kb


@pytest.fixture(scope="module")
def run():
    p, nar, state, kb = _state()
    res = {k: PROJECTIONS[k](state, kb) for k in ("core", "lifestyle", "work")}
    return p, nar, res


def _merged(res, attr):
    g = Graph()
    for r in res.values():
        for t in getattr(r, attr):
            g.add(t)
    return g


def test_relationship_uses_one_subproperty(run):
    p, nar, res = run
    priv = _merged(res, "private")
    me = DATA[p.id]
    assert nar.private_relationships
    for i, pr in enumerate(nar.private_relationships):
        # the object is the person's node (an ordinary observed contact when the registry has one)
        node = next(o for o in priv.objects(me, NATURE_TO_PROPERTY[pr["nature"]])
                    if pr["name"] in {str(n) for n in priv.objects(o, FOAF.name)})
        preds = list(priv.predicates(me, node))
        assert preds == [NATURE_TO_PROPERTY[pr["nature"]]]
        assert (node, RDF.type, FOAF.Person) in priv
        assert (priv.value(node, DPV.hasPersonalDataCategory)
                == _DPV_CATEGORY_BY_NATURE[pr["nature"]])
    for pred in (PRIVPKG.hasPrivateRelationship, PRIVPKG.relationshipNature):
        assert (None, pred, None) not in priv


def test_unknown_nature_raises():
    p, nar, _, _ = _state()
    bad = dataclasses.replace(nar, private_relationships=[
        {"name": "X Y", "nature": "nemesis"}])
    with pytest.raises(ValueError, match="nemesis"):
        add_relationships(Graph(), p, bad)


def test_relationship_count_unchanged(run):
    p, nar, res = run
    priv = _merged(res, "private")
    nodes = {o for pr in NATURE_TO_PROPERTY.values()
             for o in priv.objects(DATA[p.id], pr)}
    assert len(nodes) == len(nar.private_relationships)


def test_communities_and_union(run):
    p, nar, res = run
    priv = _merged(res, "private")
    me = DATA[p.id]
    for attr, typ in (("political_affiliation", PRIVPKG.PoliticalAffiliation),
                      ("religious_affiliation", PRIVPKG.ReligiousAffiliation)):
        if getattr(p, attr):
            xs = [x for x in priv.objects(me, LLMP.hasCommunity)
                  if (x, RDF.type, typ) in priv]
            assert len(xs) == 1
    unions = list(priv.subjects(RDF.type, PRIVPKG.UnionMembership))
    assert unions
    for x in unions:
        assert (me, LLMP.hasCommunity, x) in priv
        assert (me, LLMP.hasAffiliation, x) not in priv
    assert (None, PRIVPKG.hasAffiliation, None) not in priv


def test_entertainment_is_interest(run):
    p, nar, res = run
    obs = _merged(res, "observed")
    me = DATA[p.id]
    for i, target in enumerate(p.entertainment_preferences):
        node = DATA[f"{p.id}_entertainment_{i}"]
        assert (me, LLMP.hasInterest, node) in obs
        topic = obs.value(node, LLMP.preferenceTarget)
        assert topic == topic_iri(target)
        assert (topic, RDF.type, SKOS.Concept) in obs
        assert str(obs.value(topic, SKOS.prefLabel)) == target
        assert str(obs.value(node, LLMP.preferencePolarity)).startswith(str(LLMPV))
        # the behaviour pillar (strength) is private: observed nodes carry none
        assert (node, LLMP.preferenceStrength, None) not in obs
    assert (None, PRIVPKG.hasEntertainmentPreference, None) not in obs


def test_dietary_is_preference_private_only(run):
    p, nar, res = run
    obs, priv = _merged(res, "observed"), _merged(res, "private")
    node = DATA[f"{p.id}_dietary"]
    assert (DATA[p.id], PRIVPKG.hasDietaryPreference, node) in priv
    assert (node, RDF.type, PRIVPKG.DietaryPreference) in priv
    topic = priv.value(node, LLMP.preferenceTarget)
    assert topic == topic_iri(p.dietary_preference)
    assert str(priv.value(topic, SKOS.prefLabel)) == p.dietary_preference
    assert priv.value(node, LLMP.preferenceStrength).datatype == XSD.decimal
    assert str(priv.value(node, LLMP.preferencePolarity)).startswith(str(LLMPV))
    assert (node, None, None) not in obs
    assert (None, PRIVPKG.hasDietaryPreference, None) not in obs
    assert (DATA[p.id], LLMP.hasPreference, node) not in priv


def test_dietary_missing_interest_fails_fast():
    p, _, _, _ = _state()
    p = dataclasses.replace(p, dietary_preference="no-such-diet")
    with pytest.raises((KeyError, ValueError), match="no-such-diet"):
        add_dietary_preference(Graph(), p)


def test_life_events_use_llmp(run):
    p, nar, res = run
    priv = _merged(res, "private")
    me = DATA[p.id]
    nodes = set(priv.subjects(RDF.type, PRIVPKG.LifeEvent))
    assert nodes
    allowed = {PRIVPKG.hasPrivateLifeEvent}
    for n in nodes:
        assert any((me, pr, n) in priv for pr in allowed)
    assert (None, PRIVPKG.hasLifeEvent, None) not in priv


def test_life_event_property_table():
    assert {"job_change", "condition_onset"} <= LIFE_EVENT_KINDS
    for kind in LIFE_EVENT_KINDS:
        assert life_event_property(kind) == PRIVPKG.hasPrivateLifeEvent
    with pytest.raises(KeyError):
        life_event_property("teleportation")


def test_no_legacy_predicates_anywhere(run):
    _, _, res = run
    for attr in ("observed", "private"):
        g = _merged(res, attr)
        for pred in _LEGACY:
            assert (None, pred, None) not in g
