"""Writer prompts carry the structured persona facts; the writer's fact echo is checked."""
from __future__ import annotations

import datetime
import json

import pytest

from privpkg.generator import narrative as n
from privpkg.generator.contacts import household_roles
from privpkg.generator.llmp_persona import birth_date
from privpkg.generator.persona_facts import (
    FACTS_RULES, age_on, check_fact_echo, facts_block, persona_facts)
from privpkg.generator.personas import PersonaFactory
from privpkg.generator.phases import _student_level
from tests.test_writer_behaviour_block import ARGS, Fake, _narrator, _payload

pytestmark = [pytest.mark.no_osm, pytest.mark.fact_echo]


@pytest.fixture(autouse=True)
def offline_boundaries(monkeypatch):
    from privpkg import offline
    monkeypatch.setenv(offline.ENV_FLAG, "1")
    with offline.strict_offline():
        yield


@pytest.fixture(scope="module")
def personas():
    import os
    os.environ["SYNTHPKG_ALLOW_NO_OSM"] = "1"
    from privpkg.offline import strict_offline
    try:
        with strict_offline():
            return {a: PersonaFactory(seed=2026, locale="AT").generate(a)
                    for a in ("student", "retiree", "parent_caregiver", "remote_employee")}
    finally:
        os.environ.pop("SYNTHPKG_ALLOW_NO_OSM", None)


def test_age_is_at_the_window_start(personas):
    for p in personas.values():
        f = persona_facts(p)
        start = datetime.date.fromisoformat(f["window_start"])
        assert f["age_at_window_start"] == age_on(birth_date(p), start)
        assert f["age_at_window_start"] in (p.age, p.age + 1)
        assert f["birth_date"] == birth_date(p).isoformat()


def test_facts_match_the_household_used_for_contacts(personas):
    for p in personas.values():
        f = persona_facts(p)
        role, _, n_children = household_roles(p)
        assert (role is not None) == (f["relationship_status"] in ("married", "partnered", "civil_partnership"))
        assert len(f["children"]) == n_children
    assert persona_facts(personas["parent_caregiver"])["children"]


def test_student_level_follows_the_title():
    assert _student_level("Master Student") == "masters"
    assert _student_level("Postgraduate Student") == "masters"
    assert _student_level("Undergraduate Student") == "undergraduate"
    assert _student_level("Bachelor-Student") == "undergraduate"
    assert _student_level("Doktorand") == "phd"
    assert _student_level("Étudiant(e) en licence") == "undergraduate"


def test_facts_block_states_age_sex_city_and_conditions(personas):
    p = personas["retiree"]
    f = persona_facts(p)
    text = facts_block(f)
    assert f"Age: {f['age_at_window_start']} at the start" in text
    assert "pronouns she/her" in text or "pronouns he/him" in text
    assert f"Home city: {f['home_city']}" in text
    assert "Employer: none (not employed)" in text and "Work city" not in text
    for c in f["conditions"]:
        assert c["label"] in text and c["medication"] in text


def test_fact_echo_check():
    f = {"age_at_window_start": 27, "sex": "female", "home_city": "Graz",
         "relationship_status": "single", "children": []}
    ok = {"age": 27, "sex": "Female", "home_city": "graz", "relationship_status": "single", "children": 0}
    assert check_fact_echo(ok, f) == []
    bad = check_fact_echo({**ok, "age": 22, "children": 1}, f)
    assert len(bad) == 2 and "fact_check.age: 22" in bad[0]
    assert check_fact_echo(None, f) == ["fact_check: missing or not an object"]


def test_system_prompts_carry_the_facts_rules():
    for system in (n._SYSTEM, n._SYSTEM_REALISM):
        assert FACTS_RULES in system and '"fact_check"' in system
    for system in (n._SYSTEM_BIOGRAPHY, n._SYSTEM_REFINEMENT):
        assert FACTS_RULES in system


FACTS = {"name": "Name", "sex": "female", "archetype": "remote_employee", "birth_date": "1990-05-02",
         "age_at_window_start": 33, "age_at_window_end": 34, "window_start": "2024-01-10",
         "window_end": "2025-01-09", "home_city": "Vienna", "work_city": "Vienna", "country": "AT",
         "nationality": "AT", "occupation": "Engineer", "employer": "Example", "employer_type": "company",
         "work_mode": "remote", "relationship_status": "single", "partner_name": None, "children": [],
         "housing_tenure": "rental", "education": [], "conditions": []}
ECHO = {"age": 33, "sex": "female", "home_city": "Vienna", "relationship_status": "single", "children": 0}


def _with_echo(echo):
    p = json.loads(_payload())
    p["fact_check"] = echo
    return json.dumps(p)


def test_story_prompt_contains_the_facts_and_cache_key_depends_on_them(tmp_path, monkeypatch):
    fake = Fake(_with_echo(ECHO))
    nar = _narrator(tmp_path, monkeypatch, fake)
    nar.generate(*ARGS, facts=FACTS)
    assert "PERSONA FACTS" in fake.prompts[0] and "Age: 33 at the start" in fake.prompts[0]
    base = nar._cache_key("remote_employee", "Example", "Vienna", "healthy", 1, realism=True, facts=FACTS)
    other = nar._cache_key("remote_employee", "Example", "Vienna", "healthy", 1, realism=True,
                           facts={**FACTS, "age_at_window_start": 34})
    assert base != other
    nar.generate(*ARGS, facts=FACTS)        # cache hit, echo validated again
    assert fake.calls == 1


def test_wrong_echo_is_retried_once_then_fatal(tmp_path, monkeypatch):
    fake = Fake(_with_echo({**ECHO, "age": 22}), _with_echo(ECHO))
    _narrator(tmp_path, monkeypatch, fake).generate(*ARGS, facts=FACTS)
    assert fake.calls == 2 and "fact_check.age: 22" in fake.prompts[1]
    fake = Fake(_with_echo({**ECHO, "age": 22}))
    with pytest.raises(n.BehaviourValidationError):
        _narrator(tmp_path / "b", monkeypatch, fake).generate(*ARGS, facts=FACTS)


def test_contact_family_roles_follow_the_household():
    """No spouse or partner contact without a partner, at most one partner, children only as recorded."""
    import os
    from collections import Counter
    from rdflib import Graph
    from privpkg.generator.contacts import add_contacts
    from privpkg.generator.narrative import build_fallback_story
    os.environ["SYNTHPKG_ALLOW_NO_OSM"] = "1"
    try:
        for seed in range(1, 9):
            for arch in ("student", "retiree", "parent_caregiver", "gig_worker"):
                p = PersonaFactory(seed=seed, locale="DE").generate(arch)
                role, _, n_children = household_roles(p)
                story = build_fallback_story(p.archetype, p.health_profiles, p.coauthor_name, p.coauthor_org,
                                             p.confidential_project, p.locale_config, seed=p.seed,
                                             household=household_roles(p))
                roles = Counter(c["role"] for c in add_contacts(Graph(), p, story))
                partners = roles["spouse"] + roles["partner"]
                assert partners <= 1, (seed, arch, roles)
                if role is None:
                    assert partners == 0, (seed, arch, roles)
                assert roles["child"] <= n_children, (seed, arch, roles)
                if p.age >= 75:
                    assert roles["parent"] == 0
    finally:
        os.environ.pop("SYNTHPKG_ALLOW_NO_OSM", None)


def test_inner_circle_roles_follow_the_writer():
    """Inner-circle names keep the relation the writer states; without one they are friends, not random relatives."""
    import os
    from rdflib import Graph
    from privpkg.generator.contacts import add_contacts
    from privpkg.generator.narrative import build_fallback_story
    os.environ["SYNTHPKG_ALLOW_NO_OSM"] = "1"
    try:
        p = PersonaFactory(seed=3, locale="GB").generate("gig_worker")
        story = build_fallback_story(p.archetype, p.health_profiles, p.coauthor_name, p.coauthor_org,
                                     p.confidential_project, p.locale_config, seed=p.seed,
                                     household=household_roles(p))
        story.social_character = {"inner_circle": ["Daniel Foster", "Sarah Bennett", "Ann Wheeler"]}
        story.behaviour = {"descriptions": {"social": "Daniel Foster is a fellow driver, Sarah Bennett is a "
                                                      "friend he meets for walks, and his sister Ann calls often."}}
        roles = {c["name"]: c["role"] for c in add_contacts(Graph(), p, story)}
        assert roles["Daniel Foster"] == "friend" and roles["Sarah Bennett"] == "friend"
        assert roles["Ann Wheeler"] == "sibling"
    finally:
        os.environ.pop("SYNTHPKG_ALLOW_NO_OSM", None)


def test_life_events_rule_asks_for_an_empty_list():
    assert "life_events: return an empty list" in FACTS_RULES
    assert "life_events: return an empty list" in n._SYSTEM_REALISM


def test_writer_life_events_never_reach_the_structured_data(personas):
    """A writer's job change or diagnosis is ignored; the seeded plan is the same with or without it."""
    from privpkg.generator.main import _draft_narrative
    p = personas["remote_employee"]
    invented = [{"type": "job_change", "date_offset_days": 40, "salary_multiplier": 3.0},
                {"type": "condition_onset", "date_offset_days": 90, "condition": "diabetes"}]

    import dataclasses

    class Writer:
        def generate(self, **kw):
            story = n.build_fallback_story(
                archetype=p.archetype, health_profiles=p.health_profiles, coauthor_name="A B",
                coauthor_org="X", confidential_project=None, locale_config=p.locale_config,
                seed=p.seed, household=None)
            return dataclasses.replace(story, life_events=invented)

    story = _draft_narrative(p, Writer(), None)
    assert story.life_events == n.plan_life_events(p)
    assert invented[0] not in story.life_events
