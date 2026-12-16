import dataclasses
import hashlib
import inspect

import pytest

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.behaviour import TraitAssessment, ensure_behaviour
from privpkg.generator.personas import PersonaFactory
from privpkg import portrait as P
from privpkg import portrait_rules


_BASE = PersonaFactory(seed=7, locale_config=get_locale("AT"),
                       generation_config=DEFAULT_GEN_CONFIG).generate_batch(1)[0]

_DEFAULTS = dict(
    sex="male", age=67, job_title="Retired", city="Vienna", home_city="Korneuburg", country_code="AT",
    height_cm=180, weight_kg=102.7, health_profiles=["insomnia", "anxiety", "depression"],
    religious_affiliation="Roman Catholic", political_affiliation=None, union_affiliation=None,
    income_tier="medium_low", work_mode="remote", travel_frequency="medium",
    entertainment_preferences=["classical music", "history podcasts", "biography books"],
    dietary_preference="omnivore",
)
_TRAITS = {"openness": 3, "conscientiousness": 4, "extraversion": 2,
           "agreeableness": 4, "neuroticism": 2}

REFERENCE = (
    "Head-and-shoulders portrait photo of a 67-year-old man, Retired, from Korneuburg, Austria. "
    "Height 180 cm, weight 102.7 kg, BMI 31.7. "
    "He suffers from Insomnia, Anxiety Disorder and Depressive Disorder. "
    "Roman Catholic. "
    "Income tier: medium low. Work mode: remote. Travel frequency: medium. "
    "Personality (1-5): openness 3, conscientiousness 4, extraversion 2, agreeableness 4, neuroticism 2. "
    "Enjoys classical music, history podcasts and biography books; follows an omnivore diet. "
    "Realistic photo, natural light, neutral background, looking at the camera, no text, no watermark."
)


def _persona(traits=_TRAITS, **over):
    fields = {**_DEFAULTS, **over}
    if traits is None:
        behaviour = None
    else:
        behaviour = dataclasses.replace(
            ensure_behaviour(_BASE),
            traits=tuple(TraitAssessment(k, v, "") for k, v in traits.items()))
    return dataclasses.replace(_BASE, behaviour=behaviour, **fields)


class _PngBackend:
    mode = "photo"
    model = "fake"
    cfg = {"provider": "openai", "size": "512x512"}

    def __init__(self):
        self.calls = 0

    def render(self, persona):
        self.calls += 1
        return b"\x89PNG\r\n\x1a\n" + b"fake" + b"IEND\xaeB`\x82"


def test_age_bracket_boundaries():
    assert [P.age_bracket(a) for a in (18, 29, 30, 59, 60, 90)] == \
        ["young", "young", "adult", "adult", "senior", "senior"]


def test_prompt_full_persona_reference():
    assert P.portrait_prompt(_persona()) == REFERENCE


def test_prompt_without_behaviour_omits_personality():
    # ensure_behaviour samples a profile, so the sentence appears; it is only
    # omitted when the profile has no traits at all.
    p = _persona(traits=None)
    p = dataclasses.replace(p, behaviour=dataclasses.replace(ensure_behaviour(p), traits=()))
    out = P.portrait_prompt(p)
    assert "Personality" not in out
    assert "  " not in out and ".." not in out


def test_prompt_traits_match_card():
    p = _persona(traits=None)
    assert p.behaviour is None
    out = P.portrait_prompt(p)
    assert p.behaviour is not None  # same profile the card writer would record
    expected = portrait_rules.personality_phrase(
        [(t.trait, t.intensity) for t in p.behaviour.traits])
    assert expected and expected in out


def test_health_labels_come_from_card_mapping():
    p = _persona()
    cond = p.generation_config.health["conditions"]
    assert P._health_labels(p) == [cond[n]["label"] for n in p.health_profiles]
    assert P._health_labels(p) == ["Insomnia", "Anxiety Disorder", "Depressive Disorder"]
    with pytest.raises(ValueError):
        P._health_labels(_persona(health_profiles=["gout"]))


def test_prompt_non_ascii_city_passthrough():
    assert "from Zürich, Austria." in P.portrait_prompt(_persona(home_city="Zürich", country_code="AT"))


def test_prompt_is_deterministic():
    assert P.portrait_prompt(_persona()) == P.portrait_prompt(_persona())


def test_prompt_all_optional_sections_omitted():
    p = _persona(traits=None, health_profiles=[], religious_affiliation=None,
                 political_affiliation=None, union_affiliation=None,
                 income_tier="medium", work_mode="hybrid", travel_frequency="low",
                 entertainment_preferences=[], dietary_preference="vegan")
    p = dataclasses.replace(p, behaviour=dataclasses.replace(ensure_behaviour(p), traits=()))
    out = P.portrait_prompt(p)
    subject = (f"Head-and-shoulders portrait photo of a {p.age}-year-old "
               f"{P._gender_word(p.sex)}, {p.job_title}, from {p.home_city}, "
               f"{portrait_rules.country_name(p.country_code)}.")
    assert "  " not in out and ".." not in out
    assert out == (f"{subject} {portrait_rules.body_phrase(p.height_cm, p.weight_kg, p.bmi)} "
                   "Income tier: medium. Work mode: hybrid. Travel frequency: low. "
                   "Follows a vegan diet. Realistic photo, natural light, neutral "
                   "background, looking at the camera, no text, no watermark.")


def test_version_tracks_rules_module():
    base = inspect.getsource(P._health_labels) + inspect.getsource(P.portrait_prompt)
    rules = inspect.getsource(portrait_rules)
    same = hashlib.sha256((base + rules).encode()).hexdigest()[:8]
    prompt_only = hashlib.sha256(base.encode()).hexdigest()[:8]
    assert P.PORTRAIT_PROMPT_VERSION == same
    assert P.PORTRAIT_PROMPT_VERSION != prompt_only


def test_prompt_unknown_sex_raises():
    with pytest.raises(ValueError, match="X"):
        P.portrait_prompt(_persona(sex="X"))


def test_write_portrait_none_writes_nothing(tmp_path):
    assert P.write_portrait(tmp_path, _persona(), "none", _PngBackend(), None) is None
    assert list(tmp_path.iterdir()) == []


def test_write_portrait_photo_uses_cache(tmp_path):
    p, b = _persona(), _PngBackend()
    cache = tmp_path / "cache"
    out = tmp_path / "out"
    out.mkdir()
    path = P.write_portrait(out, p, "photo", b, cache)
    assert path == out / "persona_portrait.png" and path.read_bytes().startswith(b"\x89PNG")
    P.write_portrait(out, p, "photo", b, cache)
    assert b.calls == 1
    key = P.cache_key(b, p, P.portrait_prompt(p))
    assert (cache / f"{key}.png").exists()


def test_photo_cache_ignores_invalid_entry(tmp_path):
    p, b = _persona(), _PngBackend()
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / f"{P.cache_key(b, p, P.portrait_prompt(p))}.png").write_bytes(b"junk")
    P.write_portrait(tmp_path, p, "photo", b, cache)
    assert b.calls == 1


def test_cache_key_changes_with_prompt_version(monkeypatch):
    p, b = _persona(), _PngBackend()
    k1 = P.cache_key(b, p, "x")
    monkeypatch.setattr(P, "PORTRAIT_PROMPT_VERSION", "deadbeef")
    assert P.cache_key(b, p, "x") != k1
    assert P.cache_key(b, p, "x") != P.cache_key(b, p, "y")


def test_prompt_falls_back_to_city_without_home_city():
    out = P.portrait_prompt(_persona(home_city="", city="Vienna"))
    assert "from Vienna, Austria." in out
