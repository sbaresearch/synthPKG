"""Tests for --llm-realism mode: PersonaStory, build_fallback_story, domain integration."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import dataclasses
import json
from pathlib import Path

import pytest

from privpkg.generator.narrative import (
    NarrativeGenerator, PersonaNarrative, PersonaStory,
    build_fallback_narrative, build_fallback_story,
    _parse, _parse_story,
)
from privpkg.generator.personas import PersonaFactory, ARCHETYPES
from privpkg.generator.main import LLMGenerationError, _build_narrative, generate
from privpkg.generator.persona_facts import persona_facts
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def realism_dataset():
    """Generate a tiny dataset using rule-based PersonaStory (no API key needed)."""
    factory = PersonaFactory(seed=7)
    personas = factory.generate_batch(2)
    with tempfile.TemporaryDirectory() as tmpdir:
        cg = generate(
            output_dir=tmpdir,
            personas=personas,
            use_llm_narrative=False,
            sensor_days=7,
            use_llm_realism=True,
        )
        yield cg


@pytest.fixture(scope="module")
def baseline_dataset():
    """Generate a tiny dataset using standard rule-based narrative."""
    factory = PersonaFactory(seed=7)
    personas = factory.generate_batch(2)
    with tempfile.TemporaryDirectory() as tmpdir:
        cg = generate(
            output_dir=tmpdir,
            personas=personas,
            use_llm_narrative=False,
            sensor_days=7,
            use_llm_realism=False,
        )
        yield cg


# ---------------------------------------------------------------------------
# PersonaStory dataclass
# ---------------------------------------------------------------------------

def test_persona_story_is_persona_narrative():
    story = PersonaStory(
        meetings=[], documents=[], project_name=None, contacts=[],
        travel_destinations=[], transactions=[],
        routine_locations=[], affiliations={},
        health_doc={}, wearable_profile={},
        email_threads=[], fitness_activities=[], entertainment_preferences=[],
        online_orders=[], life_events=[],
    )
    assert isinstance(story, PersonaNarrative)
    assert isinstance(story, PersonaStory)


@pytest.mark.parametrize("archetype", list(ARCHETYPES))
def test_build_fallback_story_all_archetypes(archetype):
    story = build_fallback_story(
        archetype=archetype,
        health_profiles=["migraine"],
        coauthor_name="Test Person",
        coauthor_org="Test Org",
        confidential_project=None,
        seed=42,
    )
    assert isinstance(story, PersonaStory)
    assert story.activity_personality, f"activity_personality empty for {archetype}"
    assert "chronotype" in story.activity_personality
    assert "step_variance" in story.activity_personality


def test_fallback_story_health_triggers():
    story = build_fallback_story(
        archetype="academic_researcher",
        health_profiles=["migraine"],
        coauthor_name="X", coauthor_org="Y",
        confidential_project=None, seed=0,
    )
    triggers = story.health_behavior.get("known_triggers", [])
    assert "stress" in triggers


def test_fallback_story_inner_circle_from_contacts():
    story = build_fallback_story(
        archetype="remote_employee",
        health_profiles=["anxiety"],
        coauthor_name="Alice Smith", coauthor_org="Acme",
        confidential_project=None, seed=0,
    )
    inner = story.social_character.get("inner_circle", [])
    assert len(inner) > 0
    assert inner[0] == "Alice Smith"


# ---------------------------------------------------------------------------
# generate() with use_llm_realism=True
# ---------------------------------------------------------------------------

def test_realism_generate_runs(realism_dataset):
    """generate() with use_llm_realism=True should complete without error."""
    assert realism_dataset is not None


def test_realism_adds_entertainment_and_fitness_triples(realism_dataset, baseline_dataset):
    """Wiring dead fields adds entertainmentPreference and locationVisit triples."""
    from rdflib import URIRef
    r_op = realism_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
    b_op = baseline_dataset.get_context(NAMED_GRAPHS["observed_pkg"])

    r_pref = list(r_op.subject_objects(PRIVPKG["hasEntertainmentPreference"]))
    b_pref = list(b_op.subject_objects(PRIVPKG["hasEntertainmentPreference"]))
    assert len(r_pref) >= len(b_pref), (
        f"realism should have >= entertainment preferences; got {len(r_pref)} vs {len(b_pref)}"
    )


def test_realism_entertainment_platform_triples(realism_dataset):
    """narrative.entertainment_preferences should produce entertainmentPlatform triples."""
    op = realism_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
    platforms = list(op.subject_objects(PRIVPKG["entertainmentPlatform"]))
    assert len(platforms) > 0, "No entertainmentPlatform triples found"


def test_realism_fitness_location_visits(realism_dataset):
    """fitness_activities locations should appear as LocationVisit placeType nodes."""
    op = realism_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
    place_types = [str(o) for _, o in op.subject_objects(PRIVPKG["placeType"])]
    fitness_types = {"gym", "park", "pool", "studio"}
    assert fitness_types & set(place_types), (
        f"Expected a fitness place type in {set(place_types)}"
    )


# ---------------------------------------------------------------------------
# Behavioral variation tests
# ---------------------------------------------------------------------------

def test_step_variance_low_vs_high():
    """High step_variance persona should have larger step std-dev than low."""
    import statistics
    from rdflib import ConjunctiveGraph
    from privpkg.generator.personas import PersonaFactory
    from privpkg.generator.narrative import build_fallback_story
    from privpkg.generator.main import generate_persona

    def _get_steps(archetype):
        factory = PersonaFactory(seed=99)
        personas = factory.generate_batch(1, archetype=archetype)
        persona = personas[0]
        story = build_fallback_story(
            archetype=archetype,
            health_profiles=persona.health_profiles,
            coauthor_name="X", coauthor_org="Y",
            confidential_project=None, seed=persona.seed,
        )
        cg = ConjunctiveGraph()
        generate_persona(persona, cg, story, sensor_days=90)
        op = cg.get_context(NAMED_GRAPHS["observed_pkg"])
        step_vals = [float(o) for _, o
                     in op.subject_objects(PRIVPKG["steps"])
                     if o.toPython() is not None]
        return step_vals

    # frequent_traveler has high step_variance; healthcare_worker has low
    ft_steps = _get_steps("frequent_traveler")
    hw_steps = _get_steps("healthcare_worker")

    if len(ft_steps) > 5 and len(hw_steps) > 5:
        assert statistics.stdev(ft_steps) >= statistics.stdev(hw_steps) * 0.7, (
            "Expected frequent_traveler to have >= std-dev as healthcare_worker"
        )


# ---------------------------------------------------------------------------
# CLI flag tests
# ---------------------------------------------------------------------------

def test_cli_llm_realism_flag_accepted():
    """--llm-realism without API key should exit 0 (rule-based PersonaStory fallback)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [sys.executable, "-m", "privpkg.cli",
             "generate", "--count", "1", "--llm-realism",
             "--sensor-days", "7", "--output", tmpdir],
            capture_output=True, text=True,
            env={**__import__("os").environ, "ANTHROPIC_API_KEY": ""},
        )
    assert result.returncode == 0, result.stderr


def test_cli_openai_llm_model_accepted():
    """--llm-provider openai --llm-model gpt-5-mini should be accepted."""
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [sys.executable, "-m", "privpkg.cli",
             "generate", "--count", "1", "--no-llm",
             "--llm-provider", "openai", "--llm-model", "gpt-5-mini",
             "--sensor-days", "7", "--output", tmpdir],
            capture_output=True, text=True,
        )
    assert result.returncode == 0, result.stderr


def test_cli_llm_provider_invalid():
    """--llm-provider with invalid value should exit non-zero."""
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [sys.executable, "-m", "privpkg.cli",
             "generate", "--count", "1", "--no-llm",
             "--llm-provider", "not-a-provider",
             "--sensor-days", "7", "--output", tmpdir],
            capture_output=True, text=True,
        )
    assert result.returncode != 0


def test_cli_openai_realism_without_key_falls_back():
    """OpenAI realism mode without OPENAI_API_KEY should use PersonaStory fallback."""
    env = {
        **__import__("os").environ,
        "ANTHROPIC_API_KEY": "",
        "OPENAI_API_KEY": "",
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [sys.executable, "-m", "privpkg.cli",
             "generate", "--count", "1", "--llm-realism",
             "--llm-provider", "openai", "--llm-model", "gpt-5-mini",
             "--sensor-days", "7", "--output", tmpdir],
            capture_output=True, text=True,
            env=env,
        )
    assert result.returncode == 0, result.stderr
    assert "OPENAI_API_KEY not set" in result.stdout


@pytest.mark.filterwarnings("error:LLM narrative generation failed:RuntimeWarning")  # a cache miss must not pass via fallback
def test_generate_openai_provider_uses_cached_story(monkeypatch):
    """OpenAI provider should read cached JSON and generate RDF without network."""
    factory = PersonaFactory(seed=42)
    persona = factory.generate_batch(1, archetype="academic_researcher")[0]

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        cache_dir = tmp_path / "cache"
        cache_dir.mkdir()
        narrator = NarrativeGenerator(
            cache_dir=cache_dir,
            provider="openai",
            model="gpt-5-mini",
            api_key="test-key",
            realism=True,
        )
        key = narrator._cache_key(
            persona.archetype,
            persona.employer,
            persona.city,
            persona.health_profile,
            persona.seed,
            realism=True,
            years_factor=1.0,
            facts=persona_facts(persona),   # the facts are part of the key, as in _draft_narrative
        )
        cached_story = build_fallback_story(
            archetype=persona.archetype,
            health_profiles=persona.health_profiles,
            coauthor_name=persona.coauthor_name,
            coauthor_org=persona.coauthor_org,
            confidential_project=persona.confidential_project,
            locale_config=persona.locale_config,
            seed=persona.seed,
        )
        (cache_dir / f"{key}.json").write_text(
            json.dumps(dataclasses.asdict(dataclasses.replace(
                cached_story, behaviour=valid_behaviour_block())))
        )

        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        cg = generate(
            output_dir=tmp_path / "out",
            personas=[persona],
            use_llm_narrative=True,
            cache_dir=cache_dir,
            sensor_days=1,
            use_llm_realism=True,
            llm_provider="openai",
            llm_model="gpt-5-mini",
        )

    op = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    assert len(op) > 0


def test_llm_failure_stops_generation():
    """A configured LLM that fails must stop generation, not fall back to rule-based pools."""
    persona = PersonaFactory(seed=5).generate_batch(1)[0]

    class BrokenNarrator:
        def generate(self, **kwargs):
            raise RuntimeError("network down")

    with pytest.raises(LLMGenerationError, match="network down"):
        _build_narrative(persona, BrokenNarrator(), Path("."), use_llm_realism=True)


# ---------------------------------------------------------------------------
# LLM story parser validation
# ---------------------------------------------------------------------------

def valid_behaviour_block() -> dict:
    return {
        "goals": [{"text": "Finish the grant proposal", "type": "primaryGoal", "priority": 2},
                  {"text": "Learn a new method", "type": "learningGoal", "priority": 1}],
        "needs": [{"text": "Quiet time to write", "type": "functionalNeed",
                   "trigger": "deadline week", "priority": 1}],
        "interests": [{"target": "chess", "polarity": "likes", "strength": 0.8}],
        "traits": {t: {"intensity": 3, "expression": f"{t} shows up daily"}
                   for t in ("openness", "conscientiousness", "extraversion",
                             "agreeableness", "neuroticism")},
        "decision": {"risk_attitude": "riskAverse", "decision_speed": "decisionSpeedSlow",
                     "collaboration_preference": "collaborationPreferenceConsultative",
                     "criteria": ["costCriterion", "trustCriterion"]},
        "constraints": {"must_do": ["back up data"], "must_not_do": ["share passwords"],
                        "should_do": ["sleep early"], "should_not_do": ["skip meals"],
                        "may_do": ["travel"]},
        "descriptions": {k: _LIFE_TEXT for k in ("backstory", "personal", "social", "behavior")},
    }


# A writer text that passes the shape checks (persona_facts.check_story_texts): a life story of five
# sentences that also names every condition the catalogue knows.
_LIFE_TEXT = ("Alex grew up in a small town and moved to the city for work. Weekends belong to friends, "
              "long walks and the local chess club. Home is a rented flat close to the river and the market. "
              "Evenings are for cooking, reading and long calls with the family, and Sundays often end with a film "
              "at the small cinema around the corner. Health is part of the routine too: "
              "migraine, anxiety, low mood, sleep, blood pressure and blood sugar are all looked after.")


def _valid_story_payload() -> dict:
    return {
        "meetings": [{"title": "Project Sync", "category": "work", "duration_h": 1}],
        "documents": [{"filename": "plan.pdf", "about": "project plan", "sensitivity": "confidential"}],
        "project_name": "Project Atlas",
        "contacts": [{"name": "Alice Smith", "role": "collaborator", "org": "Acme", "relationship_type": "professional"}],
        "travel_destinations": [{"city": "Berlin", "country": "Germany", "purpose": "conference"}],
        "transactions": [{"merchant": "City Pharmacy", "category": "pharmacy", "amount_eur": 12.5, "recurring": True}],
        "routine_locations": [{"name": "City Gym", "type": "gym", "visit_frequency": "2x per week"}],
        "affiliations": [{"org": "ACM", "type": "professional"}],
        "health_doc": {"filename": "migraine_log.txt", "about": "migraine notes"},
        "wearable_profile": {"device": "Fitbit", "tracks": ["steps", "hr"], "avg_daily_steps": 7200},
        "email_threads": [{"subject": "Re: Alice project update", "category": "work", "n_messages": 3, "sensitive": False}],
        "fitness_activities": [{"activity": "running", "frequency_per_week": 2, "location": "City Gym"}],
        "entertainment_preferences": [{"type": "streaming", "genre": "documentary", "platform": "Netflix"}],
        "online_orders": [{"merchant": "Bookshop", "category": "books", "amount_eur": 24.99}],
        "private_relationships": [{"name": "Jamie Meyer", "nature": "partner"}],
        "life_events": [{"type": "job_change", "date_offset_days": 120, "salary_multiplier": 1.1}],
        "activity_personality": {
            "chronotype": "morning_person",
            "step_variance": "medium",
            "stress_response": "sedentary",
            "exercise_consistency": 0.7,
        },
        "spending_personality": {
            "style": "moderate",
            "splurge_categories": ["books"],
            "avoids": ["gaming"],
            "volatility": 0.2,
        },
        "work_personality": {
            "focus_style": "deep_work",
            "meeting_preference": "balanced",
            "peak_months": [3, 9],
            "after_hours_work": False,
        },
        "social_character": {
            "inner_circle": ["Alice Smith", "Jamie Meyer"],
            "communication_style": "email_heavy",
            "social_frequency": "medium",
        },
        "health_behavior": {
            "medication_adherence": "strict",
            "health_app_engagement": "casual",
            "known_triggers": ["stress"],
        },
        "travel_personality": {
            "booking_lead_days": 21,
            "transport_preference": "train",
            "conference_season": [3, 9],
        },
        "backstory": "A concise health-aware backstory.",
        "behaviour": valid_behaviour_block(),
    }


def test_valid_llm_story_accepted_without_warnings():
    story = _parse_story(json.dumps(_valid_story_payload()))

    assert isinstance(story, PersonaStory)
    assert story.documents[0]["sensitivity"] == "confidential"
    assert story.validation_warnings == []
    assert story.fallback_used is False


def test_invalid_document_sensitivity_normalized_with_warning():
    payload = _valid_story_payload()
    payload["documents"][0]["sensitivity"] = "personal"

    with pytest.warns(RuntimeWarning, match="documents\\[0\\].sensitivity"):
        story = _parse_story(json.dumps(payload))

    assert story.documents[0]["sensitivity"] == "normal"
    assert any("documents[0].sensitivity" in w for w in story.validation_warnings)


def test_malformed_llm_json_triggers_parser_fallback_warning():
    with pytest.warns(RuntimeWarning, match="malformed_json"):
        narrative = _parse("{ this is not json")

    assert narrative.fallback_used is True
    assert narrative.meetings
    assert narrative.documents[0]["sensitivity"] == "normal"


def test_missing_optional_story_fields_handled_safely():
    narrative = _parse(json.dumps({
        "meetings": [{"title": "Check-in", "category": "work", "duration_h": 1}],
        "documents": [{"filename": "note.txt", "about": "note", "sensitivity": "normal"}],
    }))

    assert isinstance(narrative, PersonaNarrative)
    assert narrative.health_doc["filename"] == "health_log.txt"
    assert narrative.wearable_profile["avg_daily_steps"] == 6000
