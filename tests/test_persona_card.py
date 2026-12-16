"""standalone LLMP persona card export and card-check."""
from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path

import pytest
from rdflib import ConjunctiveGraph, Graph, Literal, RDF, URIRef
from rdflib.namespace import FOAF, SKOS

from privpkg.card import CARD_NAME, check_card, extract_card, load_ontology, write_card
from privpkg.cli import cmd_card_check
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.generator.llmp_persona import NATURE_TO_PROPERTY
from privpkg.namespaces import BIO, DATA, DATA_ROOT, DPV, GRAPH, LLMP, NAMED_GRAPHS, PRIVPKG, REL, ns_for


pytestmark = pytest.mark.filterwarnings(
    "ignore:ConjunctiveGraph is deprecated:DeprecationWarning")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    gc = dataclasses.replace(
        DEFAULT_GEN_CONFIG,
        timeline=dict(DEFAULT_GEN_CONFIG.timeline, window_days=180))
    fac = PersonaFactory(seed=2, locale_config=get_locale("AT"), generation_config=gc)
    p = fac.generate_batch(2)[1]  # persona_002 has communities and private relationships
    cg = ConjunctiveGraph()
    generate_persona(p, cg, _build_narrative(p, None, None), sensor_days=30)
    pt = cg.get_context(NAMED_GRAPHS["private_truth"])
    op = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    d = tmp_path_factory.mktemp("card")
    path = write_card(d, pt, ns_for(p)[p.id], observed=op)
    return p, pt, op, path, d


@pytest.fixture(scope="module")
def card(built):
    g = Graph()
    g.parse(str(built[3]), format="turtle")
    return g


def test_card_written_per_persona(built, card):
    assert built[3].name == CARD_NAME and built[3].exists()
    assert len(list(card.subjects(RDF.type, LLMP.LLMPersona))) == 1


def test_card_has_no_privpkg_or_dpv_terms(card):
    banned = (str(PRIVPKG), str(DPV), str(GRAPH))
    for t in card:
        for term in t:
            assert not (isinstance(term, URIRef) and str(term).startswith(banned)
                        and not str(term).startswith(DATA_ROOT)), term


def test_card_materialises_supertypes(card):
    types = set(card.objects(None, RDF.type))
    assert LLMP.PreferenceStatement in types
    assert LLMP.Community in types
    assert not any(str(t).startswith(str(PRIVPKG)) for t in types)


def test_card_content_complete(built, card):
    me = ns_for(built[0])[built[0].id]
    assert len(list(card.objects(me, LLMP.hasTraitAssessment))) == 5
    for pred in ("hasGoal", "hasNeed", "hasInterest", "hasCommunity",
                 "hasOccupation", "hasHomeLocation", "hasBirthDate"):
        assert (me, LLMP[pred], None) in card, pred


def test_card_preference_targets_are_iris(card):
    targets = list(card.objects(None, LLMP.preferenceTarget))
    assert targets
    for t in targets:
        assert isinstance(t, URIRef), t
        assert (t, RDF.type, SKOS.Concept) in card
        assert (t, SKOS.prefLabel, None) in card


def test_card_career_position_and_employer_types(built, card):
    me = ns_for(built[0])[built[0].id]
    pos = card.value(me, LLMP.hasCareerPosition)
    assert pos is not None and (pos, RDF.type, BIO.Position) in card
    org = card.value(me, LLMP.hasAffiliation)
    assert (org, RDF.type, FOAF.Organization) in card
    assert not any(str(x).startswith(str(PRIVPKG)) and not str(x).startswith(DATA_ROOT)
                   for t in card for x in t)


def test_card_related_persons_minimal(built, card):
    me = ns_for(built[0])[built[0].id]
    others = [s for s in card.subjects(RDF.type, FOAF.Person) if s != me]
    assert others
    for s in others:
        assert {p for p in card.predicates(s, None)} == {RDF.type, FOAF.name}


def test_card_conforms(built):
    rep = check_card(built[3])
    assert rep.conforms is True, rep.text


def test_card_check_cli_exit_codes(built, tmp_path):
    good = built[3]
    me = ns_for(built[0])[built[0].id]
    g = Graph()
    g.parse(str(good), format="turtle")
    g.remove((me, LLMP.hasTraitAssessment, None))
    bad = tmp_path / "bad_card.ttl"
    g.serialize(bad, format="turtle")
    assert cmd_card_check(argparse.Namespace(paths=[str(good)])) == 0
    assert cmd_card_check(argparse.Namespace(paths=[str(good), str(bad)])) == 1


def test_card_is_deterministic(built, tmp_path):
    p, pt, op, path, _ = built
    a = tmp_path / "a"; b = tmp_path / "b"
    a.mkdir(); b.mkdir()
    pa = write_card(a, pt, ns_for(p)[p.id], observed=op)
    pb = write_card(b, pt, ns_for(p)[p.id], observed=op)
    assert pa.read_bytes() == pb.read_bytes()


_REWRITE = {PRIVPKG.secretFriendOf: REL.friendOf, PRIVPKG.lifePartnerOf: REL.lifePartnerOf,
            REL.lifePartnerOf: REL.lifePartnerOf,
            PRIVPKG.estrangedRelativeOf: LLMP.hasRelationship,
            PRIVPKG.supportGroupContactOf: LLMP.hasRelationship}


def test_card_relationship_predicates_are_rewritten(built, card):
    _, pt, _, _, _ = built
    me = ns_for(built[0])[built[0].id]
    nature_preds = set(NATURE_TO_PROPERTY.values())
    expected = {_REWRITE.get(p, p) for p in pt.predicates(me, None) if p in nature_preds}
    assert expected, "fixture persona must carry relationships"
    actual = {p for p in card.predicates(me, None)
              if p in set(_REWRITE.values())}
    assert actual == expected
    assert not any(str(p).startswith(str(PRIVPKG)) for p in card.predicates())


def test_secret_friend_is_rewritten_to_rel_friend_of():
    me, x = DATA["me"], DATA["x"]
    g = Graph()
    g.add((me, PRIVPKG.secretFriendOf, x))
    g.add((x, RDF.type, FOAF.Person))
    g.add((x, FOAF.name, Literal("X", lang="en")))
    card = extract_card(g, me, load_ontology())
    assert (me, REL.friendOf, x) in card
    assert (me, PRIVPKG.secretFriendOf, x) not in card


def test_private_subproperties_lift_to_llmp_roots():
    me, diet, ev = DATA["me"], DATA["diet"], DATA["ev"]
    g = Graph()
    g.add((me, PRIVPKG.hasDietaryPreference, diet))
    g.add((diet, RDF.type, LLMP.PreferenceStatement))
    g.add((me, PRIVPKG.hasPrivateLifeEvent, ev))
    g.add((ev, RDF.type, LLMP.LifeEvent))
    g.add((me, PRIVPKG.height, Literal(1)))
    card = extract_card(g, me, load_ontology())
    assert (me, LLMP.hasPreference, diet) in card
    assert (me, LLMP.hasLifeEvent, ev) in card
    assert not any(str(p).startswith(str(PRIVPKG)) for p in card.predicates())


def test_card_skips_phase_nodes_whatever_the_predicate():
    me, ph, st = DATA["me"], DATA["ph"], DATA["st"]
    g = Graph()
    g.add((me, LLMP.hasRelationshipEvent, st))
    g.add((st, RDF.type, PRIVPKG.RelationshipStatus))
    g.add((me, LLMP.hasLifeEvent, ph))
    g.add((ph, RDF.type, PRIVPKG.LifePhase))
    card = extract_card(g, me, load_ontology())
    assert (me, None, st) not in card and (me, None, ph) not in card
    assert (st, None, None) not in card and (ph, None, None) not in card


def test_card_has_preference_and_life_event_nodes_no_phase(built, card):
    me = ns_for(built[0])[built[0].id]
    _, pt, _, _, _ = built
    diets = set(pt.objects(me, PRIVPKG.hasDietaryPreference))
    assert diets and all((me, LLMP.hasPreference, d) in card for d in diets)
    events = set(pt.objects(me, PRIVPKG.hasPrivateLifeEvent))
    assert events and all((me, LLMP.hasLifeEvent, e) in card for e in events)
    phase_classes = {PRIVPKG[c] for c in ("LifePhase", "HousingPhase", "EducationPhase", "RelationshipStatus")}
    for s in set(card.subjects()):
        assert not (set(pt.objects(s, RDF.type)) & phase_classes)


def test_card_keeps_data_iris(built, card):
    """Persona and item IRIs live under the synthpkg data root and must stay in the card."""
    me = ns_for(built[0])[built[0].id]
    assert str(me).startswith(DATA_ROOT)
    assert len(card) > 50
    assert (me, RDF.type, LLMP.LLMPersona) in card


def test_check_card_fails_on_empty_card(tmp_path):
    path = tmp_path / CARD_NAME
    path.write_text("\n")
    assert not check_card(path).conforms


_COLLECTIONS = Path(__file__).resolve().parents[1] / "collections"
_BUILT_CARDS = sorted(c for name in ("synthpkg-2", "synthpkg-60", "synthpkg-60-alias")
                      for c in (_COLLECTIONS / name).glob("*/persona_*/" + CARD_NAME))


@pytest.mark.skipif(not _BUILT_CARDS, reason="no built collections")
@pytest.mark.parametrize("path", _BUILT_CARDS, ids=lambda p: str(p.relative_to(_COLLECTIONS)))
def test_built_card_non_empty_and_valid(path):
    card = Graph()
    card.parse(str(path), format="turtle")
    assert len(list(card.subjects(RDF.type, LLMP.LLMPersona))) == 1, path
    assert len(card) > 50, path
    assert check_card(path).conforms, path
