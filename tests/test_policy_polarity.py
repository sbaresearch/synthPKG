"""Dislike/avoid tags never count as positive signals in bias, attention or envelope."""
from __future__ import annotations

from rdflib import URIRef

from privpkg.generator.behaviour import BehaviourProfile
from privpkg.generator.policy import (FacetTag, _contact_attention, _hour_envelope,
                                      _travel_bias)
from tests.grounding_helpers import persona_with


def _tag(key, polarity):
    return FacetTag("interest", URIRef("urn:x"), key, (key,), polarity=polarity, strength=0.9)


def _profile():
    return persona_with(3).behaviour


def test_disliked_leisure_does_not_raise_travel_bias():
    prof = _profile()
    likes = _travel_bias(prof, (_tag("museum", "likes"),))["leisure"]
    dislikes = _travel_bias(prof, (_tag("museum", "dislikes"),))["leisure"]
    avoids = _travel_bias(prof, (_tag("museum", "avoids"),))["leisure"]
    none = _travel_bias(prof, ())["leisure"]
    assert dislikes == avoids == none
    assert likes >= none


def test_disliked_family_time_does_not_bump_family_attention():
    prof = _profile()
    base = _contact_attention(prof, (), ())["partner"]
    assert _contact_attention(prof, (_tag("family_time", "dislikes"),), ())["partner"] == base
    assert _contact_attention(prof, (_tag("family_time", "avoids"),), ())["partner"] == base
    assert _contact_attention(prof, (_tag("family_time", "likes"),), ())["partner"] > base


def test_avoided_sleep_hygiene_is_not_a_sleep_goal():
    import dataclasses
    from privpkg.generator.behaviour import TraitAssessment
    prof = _profile()
    prof = dataclasses.replace(prof, traits=tuple(
        TraitAssessment(t.trait, 4 if t.trait == "conscientiousness" else 3, "") for t in prof.traits))
    plain = _hour_envelope(prof, ())
    assert _hour_envelope(prof, (_tag("sleep_hygiene", "avoids"),)) == plain
    assert _hour_envelope(prof, (_tag("sleep_hygiene", "likes"),)) != plain
