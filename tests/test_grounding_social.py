"""Behaviour profile -> group share, virtual mode, communication volume and contact layers (directional tests)."""
import pytest
from rdflib import Graph, RDF
from rdflib.namespace import FOAF

from privpkg.generator.contacts import _SOCIAL_ROLES
from privpkg.namespaces import PRIVPKG, SCHEMA
from privpkg.projections import PROJECTIONS

from .grounding_helpers import directional, persona_with, state_for, with_trait


def _graph(p, name) -> Graph:
    state, kb = state_for(p)
    res = PROJECTIONS[name](state, kb)
    return res.observed + res.private


def _work_events(g):
    return [e for e in g.subjects(RDF.type, SCHEMA["Event"])
            if str(g.value(e, PRIVPKG["eventCategory"])) == "work"]


def _group_share(p) -> float:
    state, kb = state_for(p)
    res = PROJECTIONS["calendar"](state, kb)
    g = res.observed + res.private
    people = {str(c["uri"]) for c in state.registry}   # contacts live in another projection
    ev = _work_events(g)
    if not ev:
        return 0.0
    n = sum(1 for e in ev
            if any(str(c) in people for c in g.objects(e, PRIVPKG["involvesEntity"])))
    return n / len(ev)


def _virtual_share(p) -> float:
    g = _graph(p, "calendar")
    ev = _work_events(g)
    if not ev:
        return 0.0
    return sum(1 for e in ev if str(g.value(e, PRIVPKG["meetingMode"])) == "virtual") / len(ev)


def _n_threads(p) -> float:
    g = _graph(p, "communication")
    return len(list(g.objects(None, PRIVPKG["hasEmailThread"])))


def _n_calls(p) -> float:
    g = _graph(p, "communication")
    return len(list(g.objects(None, PRIVPKG["hasCall"])))


def _n_friends(p) -> float:
    g = _graph(p, "contacts")
    return sum(1 for c in g.subjects(RDF.type, FOAF.Person)
               if str(g.value(c, PRIVPKG["contactLayer"])) == "friend")


def _social_share(p) -> float:
    g = _graph(p, "contacts")
    tot = soc = 0
    for c in g.subjects(RDF.type, FOAF.Person):
        if str(g.value(c, PRIVPKG["contactLayer"])) in ("close", "friend"):
            tot += 1
            soc += str(g.value(c, PRIVPKG["contactRole"])) in _SOCIAL_ROLES
    return soc / tot if tot else 0.0


EXT_LO = lambda b: {"traits": with_trait(b, "extraversion", 1).traits}
EXT_HI = lambda b: {"traits": with_trait(b, "extraversion", 5).traits}
AGR_LO = lambda b: {"traits": with_trait(b, "agreeableness", 1).traits}
AGR_HI = lambda b: {"traits": with_trait(b, "agreeableness", 5).traits}
SOLO = {"collaboration_preference": "collaborationPreferenceIndependent"}
GROUP = {"collaboration_preference": "collaborationPreferenceGroupDecision"}


def _assert_directional(stat, lo, hi, seeds, min_wins):
    wins, n, p = directional(stat, lo, hi, seeds=seeds)
    print(f"directional wins_hi={wins}/{n} p={p:.4f}")
    assert wins >= min_wins, (wins, n, p)
    if n >= 20:
        assert p < 0.05, (wins, n, p)


def _assert_lower(stat, lo, hi, seeds, min_wins):
    """hi-level persona should have the LOWER statistic."""
    _assert_directional(stat, hi, lo, seeds, min_wins)


# ---- smoke (3 seeds, always on) ----
def test_smoke_collaboration_raises_group_share():
    _assert_directional(_group_share, SOLO, GROUP, range(3), 2)


def test_smoke_collaboration_shifts_virtual():
    _assert_lower(_virtual_share, SOLO, GROUP, range(3), 2)


def test_smoke_extraversion_raises_threads_and_calls():
    _assert_directional(_n_threads, EXT_LO, EXT_HI, range(3), 2)
    _assert_directional(_n_calls, EXT_LO, EXT_HI, range(3), 2)


def test_smoke_extraversion_widens_friend_layer():
    _assert_directional(_n_friends, EXT_LO, EXT_HI, range(3), 2)


def test_smoke_agreeableness_raises_social_roles():
    _assert_directional(_social_share, AGR_LO, AGR_HI, range(3), 2)


@pytest.mark.parametrize("seed", range(3))
def test_registry_matches_contacts_projection(seed):
    p = persona_with(seed)
    state, kb = state_for(p)
    res = PROJECTIONS["contacts"](state, kb)
    g = res.observed + res.private
    emitted = {str(c) for c in g.subjects(RDF.type, FOAF.Person)}
    registry = {str(c["uri"]) for c in state.registry}
    assert registry
    # the contacts projection also emits the GP doctor and the family contact (not registry
    # entries); every other foaf:Person IRI must be a registry contact
    extras = {u for u in emitted - registry if u.endswith(('_contact_family', '_doctor')) or '_doctor' in u}
    assert registry <= emitted
    assert emitted - registry == extras, sorted(emitted - registry - extras)


# ---- full (20 seeds) ----
@pytest.mark.slow
def test_collaboration_raises_group_share():
    _assert_directional(_group_share, SOLO, GROUP, range(20), 0)


@pytest.mark.slow
def test_collaboration_shifts_virtual():
    _assert_lower(_virtual_share, SOLO, GROUP, range(20), 0)


@pytest.mark.slow
def test_extraversion_raises_threads_and_calls():
    # 40 seeds for threads: since the work mail cap (task 28e) the email volume of office archetypes is
    # smaller, so the factor's effect is smaller against the anchored mail and the call transfer
    _assert_directional(_n_threads, EXT_LO, EXT_HI, range(40), 0)
    _assert_directional(_n_calls, EXT_LO, EXT_HI, range(20), 0)


@pytest.mark.slow
def test_extraversion_widens_friend_layer():
    _assert_directional(_n_friends, EXT_LO, EXT_HI, range(20), 0)


@pytest.mark.slow
def test_agreeableness_raises_social_roles():
    _assert_directional(_social_share, AGR_LO, AGR_HI, range(20), 0)
