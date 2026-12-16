"""Behaviour profile -> trip count/order, sensor cadence and wellness cadence (directional tests)."""
import dataclasses

import pytest
from rdflib import Graph, RDF

from privpkg.generator.grounding import grounding_factors
from privpkg.generator.main import _build_narrative
from privpkg.generator.travel import get_travel_date_ranges
from privpkg.namespaces import PRIVPKG, SCHEMA, SOSA
from privpkg.projections import PROJECTIONS, BackgroundKnowledge, build_generator_state

from .grounding_helpers import (directional, persona_with, risk, sign_test_p, state_for,
                                traits_at, with_trait)


def _graph(p, name) -> Graph:
    state, kb = state_for(p)
    res = PROJECTIONS[name](state, kb)
    return res.observed + res.private


def _trips(g):
    return list(g.subjects(RDF.type, PRIVPKG["Trip"]))


def _n_trips(p) -> float:
    return len(_trips(_graph(p, "travel")))


def _n_weigh_ins(p) -> float:
    g = _graph(p, "sensors")
    return sum(1 for o in g.subjects(SOSA["observedProperty"], PRIVPKG["weight"]))


def _senior(p):
    return dataclasses.replace(p, age=70)


def _n_wellness(p) -> float:
    g = _graph(p, "health")
    return sum(1 for e in g.subjects(RDF.type, SCHEMA["Event"])
               if "_wellness_" in str(e))


def _n_condition_appts(p) -> int:
    g = _graph(p, "health")
    return sum(1 for e in g.subjects(RDF.type, SCHEMA["Event"])
               if "_appt_" in str(e))


def _opn(p, level):
    return {"traits": with_trait(p.behaviour, "openness", level).traits}


def _trips_profile(opn, risk_label):
    return lambda prof: {"traits": with_trait(prof, "openness", opn).traits,
                         "risk_attitude": risk(risk_label)}


def _trait(name, level):
    return lambda prof: {"traits": with_trait(prof, name, level).traits}


def _neutral(p):
    return dataclasses.replace(
        p.behaviour, traits=traits_at(3), risk_attitude=risk("neutral"),
        information_seeking_level=0.5, collaboration_preference="collaborationPreferenceConsultative")


def test_openness_raises_trips_smoke():
    wins, n, _ = directional(_n_trips, _trips_profile(1, "averse"),
                             _trips_profile(5, "seeking"), seeds=range(3))
    assert wins >= 2 and n == 3


@pytest.mark.slow
def test_openness_raises_trips():
    wins, n, p = directional(_n_trips, _trips_profile(1, "averse"),
                             _trips_profile(5, "seeking"))
    assert p < 0.05, (wins, n, p)


def _first_purpose(p):
    # grounding order only: the preference policy's travel_bias reorders on top of it
    nar = _build_narrative(p, None, None)
    state = build_generator_state(p, nar, sensor_days=14, preference_policy=False)
    kb = BackgroundKnowledge(locale_config=p.locale_config, generation_config=p.generation_config)
    res = PROJECTIONS["travel"](state, kb)
    g = res.observed + res.private
    trips = sorted(_trips(g), key=str)
    first = [t for t in trips if str(t).endswith("_trip_0")]
    if not first:
        return None
    return str(g.value(first[0], PRIVPKG["travelPurpose"]))


def test_leisure_first_order():
    checked = 0
    for s in range(10):
        hi = persona_with(s)
        hi = dataclasses.replace(hi, behaviour=dataclasses.replace(
            hi.behaviour, **_opn(hi, 5)))
        lo = dataclasses.replace(hi, behaviour=dataclasses.replace(
            hi.behaviour, **_opn(hi, 1)))
        ph, pl = _first_purpose(hi), _first_purpose(lo)
        if ph is None or pl is None:
            continue
        pool = {str(d.get("purpose", "leisure"))
                for d in _build_narrative(hi, None, None).travel_destinations}
        if "leisure" in pool and pool - {"leisure"}:   # both kinds available
            checked += 1
            assert ph == "leisure"
            assert pl != "leisure"
    assert checked >= 1


def test_conscientiousness_raises_weighins_smoke():
    wins, n, _ = directional(_n_weigh_ins, _trait("conscientiousness", 1),
                             _trait("conscientiousness", 5), seeds=range(3))
    assert wins >= 2 and n == 3


@pytest.mark.slow
def test_conscientiousness_raises_weighins():
    wins, n, p = directional(_n_weigh_ins, _trait("conscientiousness", 1),
                             _trait("conscientiousness", 5))
    assert p < 0.05, (wins, n, p)


def _wellness_wins(seeds):
    """Seniors (base count 2): integer rounding of the factor shows up only there."""
    wins = 0.0
    for sd in seeds:
        base = _senior(persona_with(sd))
        def at(level):
            # neuroticism and information seeking both drive the factor: use the extremes
            prof = dataclasses.replace(
                base.behaviour, **_trait("neuroticism", level)(base.behaviour),
                information_seeking_level=1.0 if level == 5 else 0.0)
            return _n_wellness(dataclasses.replace(base, behaviour=prof))
        hi, lo = at(5), at(1)
        wins += 1.0 if hi > lo else 0.5 if hi == lo else 0.0
    return wins, len(seeds)


def test_neuroticism_raises_wellness_smoke():
    wins, n = _wellness_wins(range(3))
    assert wins > 1.5 and n == 3


@pytest.mark.slow
def test_neuroticism_raises_wellness():
    wins, n = _wellness_wins(range(20))
    assert sign_test_p(round(wins), n) < 0.05, (wins, n)


def test_condition_appointments_unchanged():
    checked = 0
    for s in range(20):
        p = persona_with(s)
        if not p.health_profiles:
            continue
        neutral = dataclasses.replace(p, behaviour=_neutral(p))
        hi = dataclasses.replace(p, behaviour=dataclasses.replace(
            p.behaviour, traits=traits_at(5)))
        assert _n_condition_appts(hi) == _n_condition_appts(neutral)
        checked += 1
        if checked == 5:
            break
    assert checked >= 1


def test_ablation_twins_share_factors():
    p = persona_with(1)
    nar = _build_narrative(p, None, None)
    a = build_generator_state(p, nar, coherence=False, sensor_days=14)
    b = build_generator_state(p, nar, coherence=True, sensor_days=14)
    assert grounding_factors(a.persona) == grounding_factors(b.persona)


def test_travel_sites_agree():
    for s in range(10):
        p = persona_with(s)
        nar = _build_narrative(p, None, None)
        ranges = get_travel_date_ranges(p, nar)
        state, kb = state_for(p)
        res = PROJECTIONS["travel"](state, kb)
        assert len(ranges) == len(_trips(res.observed + res.private)), s
