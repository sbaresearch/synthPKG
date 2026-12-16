import dataclasses

import pytest

from privpkg.generator.policy import build_policy, neutral_policy, weight
from privpkg.policy_vocab import load_vocabulary
from tests.grounding_helpers import REF_SEED, persona_with, retiree_with

V = load_vocabulary()


def _with(p, **kw):
    return dataclasses.replace(p, behaviour=dataclasses.replace(p.behaviour, **kw))


def test_neutral_policy_is_identity():
    n = neutral_policy()
    assert n.enabled is False and n.recurring_intents == () and n.hour_envelope is None
    assert weight(n.place_affinity, "gym") == 1.0 and n.decision.price_factor == 1.0
    assert n.decision.lead_days_factor == 1.0 and not n.forbidden


def test_persona42_fields():
    p = persona_with(REF_SEED)
    pol = build_policy(p, V, place_types=frozenset({"gym", "park", "supermarket"}))
    assert pol.enabled is True
    assert pol.merchant_affinity["books"] == pytest.approx(1.88)
    assert pol.place_affinity["park"] == pytest.approx(0.545)
    assert pol.decision.price_factor == 0.9
    assert pol.decision.lead_days_factor == 0.5
    assert pol.channel_mix == pytest.approx({"email": 0.925, "call": 1.075, "in_person": 0.975})
    assert pol.goal_trends["sleep_hours"] == pytest.approx(0.1)
    assert pol.hour_envelope[0][6] == pytest.approx(1.3)


def test_negated_not_do_becomes_positive_intent():
    p = retiree_with(42)                                  # should_not_do: "skip daily walks"
    pol = build_policy(p, V, place_types=frozenset({"park"}))
    assert "walking" not in pol.forbidden
    walk = [i for i in pol.recurring_intents if i.key == "walking"]
    assert walk and walk[0].domain == "commute" and walk[0].place_type == "park"


@pytest.mark.parametrize("text", ["skip rest breaks", "neglect rest entirely"])
def test_negated_must_not_do_is_never_forbidden(text):
    p = _with(retiree_with(42), must_not_do=(text,), should_not_do=())
    pol = build_policy(p, V)
    assert "sleep_hygiene" not in pol.forbidden
    tag = next(t for t in pol.mapped if t.text == text)
    assert tag.facet == "must_do" and tag.keys == ("sleep_hygiene",)
    assert pol.provenance["sleep_hygiene"] == tag.source_iri
    # sleep_hygiene has no cadence/place/event: it acts via the hour envelope, not an intent
    assert pol.hour_envelope[0][23] < 1.0


def test_real_ban_is_forbidden_and_soft_halves_weight():
    p = _with(persona_with(REF_SEED), must_not_do=("jazz concerts",),
              should_not_do=("watching cinema",))
    pol = build_policy(p, V)
    assert pol.forbidden["concert"] == "hard" and pol.forbidden["cinema"] == "soft"
    assert all(0.2 <= w <= 2.0 for w in pol.place_affinity.values())
    assert all(0.2 <= w <= 2.0 for w in pol.merchant_affinity.values())


def test_must_do_intent_has_top_priority():
    p = retiree_with(42)
    pol = build_policy(p, V)
    top = max(pol.recurring_intents, key=lambda i: i.priority)
    assert (top.key, top.priority, top.domain) == ("health_checkup", 100, "health")


def test_weights_stay_in_bounds():
    for seed in range(10):
        pol = build_policy(persona_with(seed), V)
        for m in (pol.place_affinity, pol.merchant_affinity, pol.contact_attention,
                  pol.travel_bias, pol.channel_mix):
            assert all(0.2 <= w <= 2.0 for w in m.values())
        if pol.hour_envelope:
            assert all(0.2 <= w <= 2.0 for v in pol.hour_envelope for w in v)


def test_build_is_deterministic():
    p = retiree_with(42)
    assert build_policy(p, V) == build_policy(p, V)
