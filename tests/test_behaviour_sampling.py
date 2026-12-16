"""Rule-based LLMP behaviour profile sampling."""
from __future__ import annotations

import dataclasses
import random

import pytest

from privpkg import llmp_vocab
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG as GC
from privpkg.config.locale_config import get_locale
from privpkg.generator.behaviour import (
    BehaviourProfile, ensure_behaviour, sample_behaviour,
)
from privpkg.generator.personas import ALL_PERSONAS, PersonaFactory

LC = get_locale("AT")
BIG5 = {"openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism"}


def _sample(seed=7, archetype="student"):
    return sample_behaviour(
        archetype=archetype, age=30, job_title="Analyst", city="Vienna",
        entertainment=["music", "books"], dietary="vegan",
        rng=random.Random(seed), gc=GC, lc=LC)


def test_profile_is_deterministic():
    assert _sample() == _sample()


def test_counts_and_ranges():
    for seed in range(30):
        p = _sample(seed)
        assert 2 <= len(p.goals) <= 4
        assert len({g.priority for g in p.goals}) == len(p.goals)
        assert 1 <= len(p.needs) <= 3
        assert len(p.traits) == 5 and {t.trait for t in p.traits} == BIG5
        assert all(1 <= t.intensity <= 5 for t in p.traits)
        for v in (p.autonomy_level, p.confidence_level,
                  p.information_seeking_level, p.persistence_level):
            assert 0.0 <= v <= 1.0
        assert p.risk_attitude
        assert {i.target for i in p.interests} >= {"music", "books", "vegan"}


def test_behaviour_config_concepts_exist():
    b = GC.behaviour
    for g in b["goals"].values():
        llmp_vocab.concept("GoalTypeScheme", g["type"])
    for n in b["needs"].values():
        llmp_vocab.concept("NeedTypeScheme", n["type"])
    for pol in b["polarity_weights"]:
        llmp_vocab.concept("PreferencePolarityScheme", pol)
    for tr in b["trait_expressions"]:
        llmp_vocab.concept("BigFiveTraitScheme", tr)
    schemes = {"risk_attitude": "RiskAttitudeScheme",
               "decision_speed": "DecisionSpeedScheme",
               "collaboration_preference": "CollaborationPreferenceScheme",
               "decision_criteria": "DecisionCriterionScheme"}
    for entry in b["decision"].values():
        for key, scheme in schemes.items():
            for label in entry[key]:
                llmp_vocab.concept(scheme, label)
    for cfg in b["traits"].values():
        for tr in cfg:
            llmp_vocab.concept("BigFiveTraitScheme", tr)


def test_catalogue_sizes():
    b = GC.behaviour
    assert len(b["goals"]) >= 12 and len(b["needs"]) >= 8
    assert len(b["interests"]) >= 10


@pytest.mark.parametrize("archetype", list(GC.archetypes))
def test_every_archetype_covered(archetype):
    assert archetype in GC.behaviour["traits"]
    assert archetype in GC.behaviour["decision"]
    assert isinstance(_sample(archetype=archetype), BehaviourProfile)


def test_factory_sets_behaviour():
    p = PersonaFactory(seed=42, locale_config=LC).generate_batch(1)[0]
    assert isinstance(p.behaviour, BehaviourProfile)
    fixture = ALL_PERSONAS[0]
    before = fixture.behaviour
    copy = dataclasses.replace(fixture)
    assert isinstance(ensure_behaviour(copy), BehaviourProfile)
    assert fixture.behaviour is before  # shared fixture untouched


def test_factory_and_ensure_behaviour_agree():
    a = PersonaFactory(seed=42, locale_config=LC).generate_batch(1)[0]
    b = PersonaFactory(seed=42, locale_config=LC).generate_batch(1)[0]
    assert a.behaviour == b.behaviour
    reset = dataclasses.replace(a, behaviour=None)
    assert ensure_behaviour(reset) == a.behaviour


def test_missing_behaviour_block_fails_fast():
    gc = dataclasses.replace(GC, behaviour={})
    with pytest.raises(ValueError, match="missing the required 'behaviour' block"):
        PersonaFactory(seed=1, locale_config=LC, generation_config=gc)


def test_behaviour_rng_is_salted_and_deterministic():
    from privpkg.generator.behaviour import behaviour_rng
    assert behaviour_rng(42).random() == behaviour_rng(42).random()
    assert behaviour_rng(42).random() != random.Random(42).random()
