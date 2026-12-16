import copy
import json

import pytest

from privpkg.generator import narrative as n
from privpkg.generator.behaviour import (
    BEHAVIOUR_JSON_SPEC, BehaviourValidationError, profile_from_dict)
from privpkg.llm import Completion, ModelSpec
from tests.test_realism import _valid_story_payload, valid_behaviour_block

ARGS = ("remote_employee", "Name", "Example", "Vienna", "AT", "healthy", "Engineer", 1)


@pytest.fixture(autouse=True)
def offline_boundaries(monkeypatch):
    from privpkg import offline
    monkeypatch.setenv(offline.ENV_FLAG, "1")
    with offline.strict_offline():
        yield


def _spec():
    return ModelSpec("azure", "gpt-6.1-sol", api="responses", endpoint="https://example.test",
                     deployment="writer", api_key_env="CUSTOM_AZURE_KEY")


def _payload(**block_changes) -> str:
    p = _valid_story_payload()
    p["behaviour"] = copy.deepcopy(valid_behaviour_block())
    for path, value in block_changes.items():
        node = p["behaviour"]
        *head, last = path.split("__")
        for h in head:
            node = node[int(h)] if h.isdigit() else node[h]
        node[int(last) if last.isdigit() else last] = value
    return json.dumps(p)


class Fake:
    def __init__(self, *payloads):
        self.payloads, self.calls, self.prompts, self.budgets = list(payloads), 0, [], []

    def __call__(self, spec, prompt, budget, **kw):
        self.prompts.append(prompt)
        self.budgets.append(budget)
        text = self.payloads[min(self.calls, len(self.payloads) - 1)]
        self.calls += 1
        return Completion(text, 5, 7, "returned-model", "completed", {})


def _narrator(tmp_path, monkeypatch, fake):
    monkeypatch.setattr(n, "complete", fake)
    return n.NarrativeGenerator(tmp_path, model_spec=_spec(), max_tokens=500, realism=True)


def test_valid_block_builds_profile():
    prof = profile_from_dict(valid_behaviour_block(), entertainment=["jazz"], dietary="vegan")
    assert len(prof.traits) == 5
    for v in (prof.autonomy_level, prof.confidence_level,
              prof.information_seeking_level, prof.persistence_level):
        assert 0 <= v <= 1
    assert prof.risk_attitude == "riskAverse"
    assert [i.target for i in prof.interests] == ["jazz", "vegan", "chess"]
    assert prof.interests[0].polarity == "likes" and prof.interests[1].strength == 0.8


def test_labels_resolve_case_insensitively():
    d = valid_behaviour_block()
    d["decision"]["risk_attitude"] = "Risk-Averse"
    d["goals"][0]["type"] = "primary goal"
    prof = profile_from_dict(d, entertainment=[], dietary="")
    assert prof.risk_attitude == "riskAverse"
    assert prof.goals[0].goal_type == "primaryGoal"


def test_duplicate_priorities_are_reranked_by_order():
    d = valid_behaviour_block()
    d["goals"][1]["priority"] = d["goals"][0]["priority"]
    prof = profile_from_dict(d, entertainment=[], dietary="")
    assert [g.priority for g in prof.goals] == [2, 1]


def test_errors_list_every_defect():
    d = valid_behaviour_block()
    d["goals"][0]["type"] = "nonsense"
    del d["traits"]["neuroticism"]
    d["decision"]["criteria"] = []
    with pytest.raises(BehaviourValidationError) as ei:
        profile_from_dict(d, entertainment=[], dietary="")
    text = " | ".join(ei.value.errors)
    assert "goals[0].type" in text and "traits" in text and "decision.criteria" in text


def test_missing_block_raises():
    with pytest.raises(BehaviourValidationError) as ei:
        profile_from_dict({}, entertainment=[], dietary="")
    assert "behaviour: missing" in ei.value.errors
    p = _valid_story_payload()
    del p["behaviour"]
    assert n._parse_story(json.dumps(p)).behaviour == {}


def test_valid_payload_generates_and_caches(tmp_path, monkeypatch):
    fake = Fake(_payload())
    story = _narrator(tmp_path, monkeypatch, fake).generate(*ARGS)
    assert fake.calls == 1 and story.behaviour["decision"]["risk_attitude"] == "riskAverse"
    assert len(list(tmp_path.glob("*.json"))) == 1
    _narrator(tmp_path, monkeypatch, fake).generate(*ARGS)   # cache hit, validated
    assert fake.calls == 1


def test_unknown_label_fails_after_one_retry(tmp_path, monkeypatch):
    fake = Fake(_payload(decision__risk_attitude="reckless"))
    with pytest.raises(BehaviourValidationError):
        _narrator(tmp_path, monkeypatch, fake).generate(*ARGS)
    assert fake.calls == 2
    assert "rejected" in fake.prompts[1] and "reckless" in fake.prompts[1]
    assert list(tmp_path.glob("*.json")) == []


def test_retry_succeeds_once(tmp_path, monkeypatch):
    fake = Fake(_payload(decision__risk_attitude="reckless"), _payload())
    story = _narrator(tmp_path, monkeypatch, fake).generate(*ARGS)
    assert fake.calls == 2 and story.behaviour
    # the retry prompt carries the exact validation error so the writer can correct itself
    assert "reckless" in fake.prompts[1] and "reckless" not in fake.prompts[0]
    assert "decision.risk_attitude: unknown label" in fake.prompts[1]
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_non_realism_path_validates_too(tmp_path, monkeypatch):
    fake = Fake(_payload(decision__risk_attitude="reckless"))
    monkeypatch.setattr(n, "complete", fake)
    g = n.NarrativeGenerator(tmp_path, model_spec=_spec(), max_tokens=500)
    with pytest.raises(BehaviourValidationError):
        g.generate(*ARGS)
    assert fake.calls == 2


def test_cache_key_changes_with_prompt_version(tmp_path, monkeypatch):
    g = n.NarrativeGenerator(tmp_path, model_spec=_spec(), max_tokens=500)
    a = g._cache_key("a", "e", "c", "h", 1)
    monkeypatch.setattr(n, "PROMPT_VERSION", "deadbeef")
    assert g._cache_key("a", "e", "c", "h", 1) != a


def test_prompt_contains_behaviour_spec_and_no_rdf_terms():
    assert '"behaviour"' in n._SYSTEM and '"behaviour"' in n._SYSTEM_REALISM
    assert BEHAVIOUR_JSON_SPEC.count("llmp") == 0
    for term in ("llmp:", "synthpkg:", "http"):
        assert term not in BEHAVIOUR_JSON_SPEC
    assert "__BEHAVIOUR" not in n._SYSTEM + n._SYSTEM_REALISM


def test_empty_descriptions_is_a_validation_error():
    d = valid_behaviour_block()
    d["descriptions"] = {}
    with pytest.raises(BehaviourValidationError) as ei:
        profile_from_dict(d, entertainment=[], dietary="")
    assert sum(e.startswith("descriptions.") for e in ei.value.errors) == 4


@pytest.mark.parametrize("key", ["descriptions", "constraints", "traits", "decision"])
@pytest.mark.parametrize("bad", [{}, [], "x", None])
def test_non_dict_subobjects_are_validation_errors(key, bad):
    d = valid_behaviour_block()
    d[key] = bad
    with pytest.raises(BehaviourValidationError) as ei:
        profile_from_dict(d, entertainment=[], dietary="")
    assert any(e.startswith(key) for e in ei.value.errors)


def test_goals_not_a_list_is_a_validation_error():
    d = valid_behaviour_block()
    d["goals"] = {"text": "x"}
    with pytest.raises(BehaviourValidationError) as ei:
        profile_from_dict(d, entertainment=[], dietary="")
    assert any(e.startswith("goals") for e in ei.value.errors)


def test_unexpected_shape_becomes_typed_error():
    d = valid_behaviour_block()
    d["interests"] = [{"target": "x", "polarity": "likes", "strength": [1]}]
    d["traits"]["openness"] = ["not", "a", "dict"]
    d["goals"][0]["priority"] = "high"
    with pytest.raises(BehaviourValidationError):
        profile_from_dict(d, entertainment=[], dietary="")


def test_explicit_story_budget_gets_behaviour_allowance(tmp_path, monkeypatch):
    fake = Fake(_payload())
    monkeypatch.setattr(n, "complete", fake)
    g = n.NarrativeGenerator(tmp_path, model_spec=_spec(), max_tokens=6000, realism=True)
    g.generate(*ARGS)
    assert fake.budgets == [6000 + n._BEHAVIOUR_TOKENS]
    # the cache identity uses the effective budget (6800), not the configured one
    assert g._story_budget(0, True) == 6800 and g._story_budget(0, False) == 6000
    other = n.NarrativeGenerator(tmp_path, model_spec=_spec(), max_tokens=6800, realism=True)
    # configured 6800 -> effective 7600: a different budget, hence a different cache identity
    assert g._cache_key("a", "e", "c", "h", 1, realism=True) != \
        other._cache_key("a", "e", "c", "h", 1, realism=True)


def test_activity_tags_valid_kept_unknown_dropped_and_reported():
    # Contract change (was: unknown key -> BehaviourValidationError). A real gpt-5-mini run
    # aborted on tags like 'writing'/'mentoring'; a stray tag costs one policy hook, so it is
    # dropped and reported (policy_report.json) rather than failing the whole persona.
    b = valid_behaviour_block()
    b["interests"][0]["activity_tags"] = ["chess"]
    b["goals"][0]["activity_tags"] = ["writing", "learning"]
    b["goals"][1]["activity_tags"] = ["mentoring"]
    b["needs"][0]["activity_tags"] = ["skydiving"]
    prof = profile_from_dict(b, entertainment=[], dietary="")
    assert [i.activity_tags for i in prof.interests if i.target == "chess"] == [("chess",)]
    assert prof.goals[0].activity_tags == ("learning",)
    assert prof.goals[1].activity_tags == () and prof.needs[0].activity_tags == ()
    assert [(w, t) for w, _, t in prof.dropped_activity_tags] == [
        ("goals[0]", "writing"), ("goals[1]", "mentoring"), ("needs[0]", "skydiving")]
    assert prof.dropped_activity_tags[0][1] == b["goals"][0]["text"]


def test_user_reported_run_shape_is_not_fatal_but_bad_goal_type_still_is():
    b = valid_behaviour_block()
    b["goals"].append(dict(b["goals"][0]))
    b["goals"][0]["activity_tags"] = ["writing"]
    b["goals"][2]["activity_tags"] = ["mentoring"]
    b["goals"][1]["type"] = "healthGoal"
    with pytest.raises(BehaviourValidationError) as ei:
        profile_from_dict(b, entertainment=[], dietary="")
    assert all("activity_tags" not in e for e in ei.value.errors)
    assert any("goals[1].type" in e for e in ei.value.errors)


def test_dropped_tags_reach_policy_report_and_log(caplog):
    from types import SimpleNamespace
    from privpkg.generator.behaviour import apply_written_behaviour
    from privpkg.generator.policy import policy_report
    b = valid_behaviour_block()
    b["goals"][0]["activity_tags"] = ["writing"]
    persona = SimpleNamespace(id="p1", entertainment_preferences=[], dietary_preference="")
    with caplog.at_level("WARNING"):
        apply_written_behaviour(persona, SimpleNamespace(behaviour=b))
    assert len([r for r in caplog.records if "activity_tags" in r.getMessage()]) == 1
    from unittest.mock import MagicMock
    pol = MagicMock(mapped=[], unmapped=[], recurring_intents=[], forbidden={}, enabled=True)
    rep = policy_report(pol, None, "p1",
                        dropped_activity_tags=persona.behaviour.dropped_activity_tags)
    assert rep["dropped_activity_tags"] == [
        {"facet": "goals[0]", "text": b["goals"][0]["text"], "tag": "writing"}]


def test_writer_generate_survives_unknown_activity_tag(tmp_path, monkeypatch):
    fake = Fake(_payload(goals__0__activity_tags=["writing"]))
    story = _narrator(tmp_path, monkeypatch, fake).generate(*ARGS)
    assert fake.calls == 1 and story.behaviour


def test_activity_tags_optional_and_capped_at_three():
    b = valid_behaviour_block()
    prof = profile_from_dict(b, entertainment=[], dietary="")
    assert all(g.activity_tags == () for g in prof.goals) and prof.dropped_activity_tags == ()
    # duplicates collapse silently; keys beyond the third are dropped and reported
    b["goals"][0]["activity_tags"] = ["chess", "learning", "chess", "focus_time", "reading"]
    prof = profile_from_dict(b, entertainment=[], dietary="")
    assert prof.goals[0].activity_tags == ("chess", "learning", "focus_time")
    assert [t for _, _, t in prof.dropped_activity_tags] == ["reading"]
    b["goals"][0]["activity_tags"] = "chess"          # wrong shape stays an error
    with pytest.raises(BehaviourValidationError, match=r"goals\[0\]\.activity_tags"):
        profile_from_dict(b, entertainment=[], dietary="")




