"""Judge request payloads are pure and unit-testable (no network)."""
import pytest

from privpkg.generator.narrative import (
    _SYSTEM_JUDGE, _judge_anthropic_kwargs, _judge_openai_payload,
)


def test_openai_judge_payload_has_no_temperature():
    p = _judge_openai_payload("gpt-6-astra", "PROMPT")
    assert "temperature" not in p
    assert p["instructions"] == _SYSTEM_JUDGE and p["input"] == "PROMPT"
    assert p["max_output_tokens"] == 1600
    assert p["text"] == {"format": {"type": "json_object"}}


@pytest.mark.parametrize("model", ["gpt-6-astra", "gpt-4o"])
def test_payload_model_passthrough_openai(model):
    assert _judge_openai_payload(model, "p")["model"] == model


def test_payload_model_passthrough_anthropic():
    k = _judge_anthropic_kwargs("claude-opus-5-5", "PROMPT")
    assert k["model"] == "claude-opus-5-5" and "temperature" not in k
    assert k["max_tokens"] == 1600 and k["system"] == _SYSTEM_JUDGE
    assert k["messages"] == [{"role": "user", "content": "PROMPT"}]


# --- wire-level guards: patch urlopen, no network ---------------------------
import dataclasses
import io
import json
import urllib.request

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.narrative import (
    _SYSTEM_REFINEMENT, build_fallback_narrative, generate_refinement, judge_narrative,
)
from privpkg.generator.personas import PersonaFactory


@pytest.fixture(scope="module")
def narrative_and_meta():
    gc = dataclasses.replace(DEFAULT_GEN_CONFIG, timeline=dict(DEFAULT_GEN_CONFIG.timeline, window_days=365))
    p = PersonaFactory(seed=42, locale_config=get_locale("AT"), generation_config=gc).generate_batch(1)[0]
    nar = build_fallback_narrative(
        archetype=p.archetype, health_profiles=p.health_profiles, coauthor_name=p.coauthor_name,
        coauthor_org=p.coauthor_org, confidential_project=p.confidential_project,
        locale_config=p.locale_config, generation_config=p.generation_config, seed=p.seed)
    meta = {"name": p.name, "archetype": p.archetype, "city": "Vienna", "country": "AT",
            "employer": "Acme", "health_profiles": list(p.health_profiles),
            "job_title": "Engineer", "confidential_project": p.confidential_project}
    return nar, meta


_DIMS = ("social_coherence", "health_plausibility", "professional_coherence", "financial_realism", "narrative_consistency")
_VERDICT = json.dumps({"overall": 3, **{d: 3 for d in _DIMS}})


def _capture_openai_requests(monkeypatch):
    seen = []

    class _Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(request, timeout=None):
        seen.append(json.loads(request.data.decode("utf-8")))
        return _Resp(json.dumps({"output_text": _VERDICT, "status": "completed"}).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return seen


def test_judge_narrative_sends_judge_payload(monkeypatch, narrative_and_meta):
    nar, meta = narrative_and_meta
    seen = _capture_openai_requests(monkeypatch)
    judge_narrative(nar, meta, provider="openai", model="gpt-6-astra", api_key="k")
    assert len(seen) == 1
    body = seen[0]
    assert body["model"] == "gpt-6-astra" and body["instructions"] == _SYSTEM_JUDGE
    assert body == _judge_openai_payload("gpt-6-astra", body["input"])
    assert body["max_output_tokens"] == 1600 and body["text"] == {"format": {"type": "json_object"}}


def test_refinement_request_still_uses_refinement_prompt(monkeypatch, tmp_path, narrative_and_meta):
    nar, meta = narrative_and_meta
    seen = _capture_openai_requests(monkeypatch)
    generate_refinement(nar, meta, provider="openai", model="gpt-5-mini", api_key="k", cache_dir=tmp_path)
    assert len(seen) == 1
    body = seen[0]
    assert body["instructions"] == _SYSTEM_REFINEMENT and body["instructions"] != _SYSTEM_JUDGE
    assert body["max_output_tokens"] != 1600 and body["model"] == "gpt-5-mini"
