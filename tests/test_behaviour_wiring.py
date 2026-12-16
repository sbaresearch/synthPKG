import copy
import json

import pytest
from rdflib import ConjunctiveGraph, RDF, RDFS

from privpkg.config.locale_config import get_locale
from privpkg.generator import narrative as n
from privpkg.generator.behaviour import (
    BehaviourValidationError, apply_written_behaviour)
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.llm import Completion, ModelSpec
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG
from tests.test_realism import _valid_story_payload, valid_behaviour_block

pytestmark = pytest.mark.filterwarnings("ignore:ConjunctiveGraph is deprecated:DeprecationWarning")
GOAL = "Publish the distinctive zeppelin study"
_META = {"name": "N", "archetype": "remote_employee", "city": "Vienna", "country": "AT"}


@pytest.fixture(autouse=True)
def offline_boundaries(monkeypatch):
    from privpkg import offline
    monkeypatch.setenv(offline.ENV_FLAG, "1")
    with offline.strict_offline():
        yield


def _payload(goal=GOAL, extraversion=3, drop=False) -> str:
    p = _valid_story_payload()
    if not drop:
        b = copy.deepcopy(valid_behaviour_block())
        b["goals"][0]["text"] = goal
        b["traits"]["extraversion"]["intensity"] = extraversion
        p["behaviour"] = b
    else:
        p.pop("behaviour", None)
    return json.dumps(p)


def _persona(seed=7):
    return PersonaFactory(seed=seed, locale_config=get_locale("AT"),
                          generation_config=_gc()).generate_batch(1)[0]


def _gc():
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    return DEFAULT_GEN_CONFIG


def _narrate(tmp_path, monkeypatch, persona, *payloads):
    calls = {"i": 0}
    _narrate.calls = calls   # call counter, read by tests that pin the retry

    def fake(spec, prompt, budget, **kw):
        text = payloads[min(calls["i"], len(payloads) - 1)]
        calls["i"] += 1
        return Completion(text, 5, 7, "m", "completed", {})

    monkeypatch.setattr(n, "complete", fake)
    spec = ModelSpec("azure", "gpt-6.1-sol", api="responses", endpoint="https://example.test",
                     deployment="writer", api_key_env="CUSTOM_AZURE_KEY")
    gen = n.NarrativeGenerator(tmp_path, model_spec=spec, max_tokens=500, realism=True)
    return _build_narrative(persona, gen, tmp_path, use_llm_realism=True)


def _generate(persona, narrative):
    cg = ConjunctiveGraph()
    generate_persona(persona, cg, narrative, sensor_days=7)
    return cg


def test_written_profile_reaches_graph(tmp_path, monkeypatch):
    persona = _persona()
    nar = _narrate(tmp_path, monkeypatch, persona, _payload())
    cg = _generate(persona, nar)
    priv = cg.get_context(NAMED_GRAPHS["private_truth"])
    assert any(str(o) == GOAL for o in priv.objects(None, RDFS.label))


def test_written_profile_drives_factors(tmp_path, monkeypatch):
    results = {}
    for ext in (5, 1):
        persona = _persona()
        nar = _narrate(tmp_path / str(ext), monkeypatch, persona, _payload(extraversion=ext))
        cg = _generate(persona, nar)
        obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])
        calls = len(set(obs.subjects(RDF.type, PRIVPKG.CallEvent)))
        results[ext] = (grounding_factors(persona), calls)
    hi, lo = results[5][0], results[1][0]
    assert hi.calls > lo.calls
    assert hi.emails > lo.emails
    assert hi.contacts_by_layer["friend"] > lo.contacts_by_layer["friend"]
    assert results[5][1] > results[1][1]


def test_missing_block_fails_persona_no_fallback(tmp_path, monkeypatch, recwarn):
    persona = _persona()
    with pytest.raises(BehaviourValidationError):
        _narrate(tmp_path, monkeypatch, persona, _payload(drop=True))
    assert _narrate.calls["i"] == 2   # first reply plus exactly one retry
    assert not [w for w in recwarn if "rule-based fallback" in str(w.message)]


def test_rules_arm_unchanged():
    persona, fresh = _persona(), _persona()
    nar = _build_narrative(persona, None, None)
    assert apply_written_behaviour(persona, nar) == "rules"
    assert persona.behaviour is None or persona.behaviour == fresh.behaviour
    from privpkg.generator.behaviour import ensure_behaviour
    assert ensure_behaviour(persona) == ensure_behaviour(fresh)


def test_judge_context_mentions_behaviour(tmp_path, monkeypatch):
    persona = _persona()
    nar = _narrate(tmp_path, monkeypatch, persona, _payload())
    text = n._narrative_context_summary(nar, _META)
    assert GOAL in text and "openness" in text


def test_judge_prompt_mentions_behaviour_fit():
    assert "goals, traits and constraints" in n._SYSTEM_JUDGE
