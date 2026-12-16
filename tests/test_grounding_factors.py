import dataclasses
from types import SimpleNamespace

import pytest
from rdflib import Graph

from privpkg.generator.behaviour import BIG_FIVE, BehaviourProfile, Interest, TraitAssessment
from privpkg.generator.grounding import HI, LO, VISIT_HI, VISIT_LO, grounding_factors
from privpkg.generator.llmp_persona import add_topic

FLOATS = ("visits_default", "orders", "transactions", "weekend_spend",
          "loan_probability", "emails", "calls", "trips",
          "sensor_cadence", "appointments")


def profile(intensity=3, risk="riskNeutral", collab="collaborationPreferenceConsultative",
            level=0.5, interests=(), **trait_over):
    traits = tuple(TraitAssessment(t, trait_over.get(t, intensity), "") for t in BIG_FIVE)
    return BehaviourProfile(
        goals=(), needs=(), interests=tuple(interests), traits=traits,
        risk_attitude=risk, decision_speed="decisionSpeedModerate",
        collaboration_preference=collab, decision_criteria=(),
        autonomy_level=0.5, confidence_level=0.5, information_seeking_level=level,
        persistence_level=0.5, must_do=(), must_not_do=(), should_do=(),
        should_not_do=(), may_do=(), backstory="", personal_description="",
        social_description="", behavior_description="")


def gf(**kw):
    return grounding_factors(SimpleNamespace(behaviour=profile(**kw), seed=1))


def all_floats(f):
    vals = [getattr(f, n) for n in FLOATS]
    vals += list(f.contacts_by_layer.values())
    return vals


def visit_floats(f):
    return [f.visits_default, *f.visits_by_place_type.values()]


def test_neutral_profile_is_identity():
    f = gf()
    assert all(v == 1.0 for v in all_floats(f) + visit_floats(f))
    assert f.group_share == 1.0
    assert f.virtual_shift == 0.0
    assert f.social_role_weight == 1
    assert f.leisure_first is False


@pytest.mark.parametrize("intensity,risk,collab,level", [
    (1, "riskAverse", "collaborationPreferenceIndependent", 0.0),
    (5, "riskSeeking", "collaborationPreferenceGroupDecision", 1.0),
    (1, "riskSeeking", "collaborationPreferenceIndependent", 1.0),
    (5, "riskAverse", "collaborationPreferenceGroupDecision", 0.0),
])
def test_factors_bounded(intensity, risk, collab, level):
    f = gf(intensity=intensity, risk=risk, collab=collab, level=level,
           interests=[Interest(f"sport {i}", "likes", 0.9) for i in range(30)])
    assert all(LO <= v <= HI for v in all_floats(f))
    assert all(VISIT_LO <= v <= VISIT_HI for v in visit_floats(f))
    assert 0.5 <= f.group_share <= 1.0
    assert -0.15 <= f.virtual_shift <= 0.15
    assert 1 <= f.social_role_weight <= 3


def test_directions():
    hi, lo = gf(openness=5), gf(openness=1)
    assert hi.trips > lo.trips and hi.visits_default > lo.visits_default
    hi, lo = gf(extraversion=5), gf(extraversion=1)
    assert hi.calls > lo.calls
    assert hi.emails > lo.emails
    assert hi.contacts_by_layer["friend"] > lo.contacts_by_layer["friend"]
    hi, lo = gf(risk="riskSeeking"), gf(risk="riskAverse")
    assert hi.loan_probability > lo.loan_probability
    assert hi.weekend_spend > lo.weekend_spend
    hi, lo = gf(conscientiousness=5), gf(conscientiousness=1)
    assert hi.transactions < lo.transactions and hi.sensor_cadence > lo.sensor_cadence
    assert gf(agreeableness=5).social_role_weight == 3
    assert gf(openness=5).leisure_first is True


def test_interest_boosts_gym():
    f = gf(interests=[Interest("fitness", "likes", 0.8)])
    assert f.visits_by_place_type["gym"] == pytest.approx(min(VISIT_HI, 1.0 * 1.3))
    assert f.visits_by_place_type["gym"] > f.visits_default
    weak = gf(interests=[Interest("fitness", "likes", 0.4)])
    assert weak.visits_by_place_type["gym"] == 1.0


def test_topic_iri_no_collision():
    a, b = "x" * 32 + "alpha tail", "x" * 32 + "bravo tail"
    g = Graph()
    assert add_topic(g, a) != add_topic(g, b)
    assert add_topic(g, a) == add_topic(g, a)


GROUP = "collaborationPreferenceGroupDecision"
SOLO = "collaborationPreferenceIndependent"


def test_collaboration_directions():
    g, s = gf(collab=GROUP), gf(collab=SOLO)
    assert g.group_share >= gf(collab="collaborationPreferenceConsultative").group_share > s.group_share
    assert g.virtual_shift < 0 < s.virtual_shift


def test_extraversion_group_share_and_venues():
    hi, lo = gf(extraversion=5), gf(extraversion=1)
    assert hi.group_share >= lo.group_share
    assert hi.visits_by_place_type["cafe"] > lo.visits_by_place_type["cafe"]
    assert hi.visits_by_place_type["restaurant"] > lo.visits_by_place_type["restaurant"]
    assert hi.contacts_by_layer["acquaintance"] > lo.contacts_by_layer["acquaintance"]


def test_information_seeking_directions():
    hi, lo = gf(level=1.0), gf(level=0.0)
    assert hi.visits_by_place_type["library"] > lo.visits_by_place_type["library"]
    assert hi.emails > lo.emails
    assert hi.appointments > lo.appointments


def test_neuroticism_raises_appointments():
    assert gf(neuroticism=5).appointments > gf(neuroticism=1).appointments


def test_orders_count_likes_beyond_three():
    likes = lambda n: [Interest(f"topic {i}", "likes", 0.5) for i in range(n)]
    assert gf(interests=likes(3)).orders == 1.0
    assert gf(interests=likes(6)).orders == pytest.approx(1 + 0.08 * 3)
    dislikes = [Interest(f"topic {i}", "dislikes", 0.5) for i in range(6)]
    assert gf(interests=dislikes).orders == 1.0


@pytest.mark.parametrize("agreeableness,weight", [(3, 1), (4, 2), (5, 3), (1, 1)])
def test_social_role_weight_steps(agreeableness, weight):
    assert gf(agreeableness=agreeableness).social_role_weight == weight
