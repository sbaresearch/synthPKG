from pathlib import Path

import pytest

from privpkg import portrait_rules as R
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG


def test_country_name():
    assert R.country_name("AT") == "Austria"
    with pytest.raises(ValueError):
        R.country_name("XX")


def test_body_phrase():
    assert R.body_phrase(180, 102.7, 31.7) == "Height 180 cm, weight 102.7 kg, BMI 31.7."
    assert R.body_phrase(165, 60.0, 22.0) == "Height 165 cm, weight 60.0 kg, BMI 22.0."


def test_health_phrase():
    assert R.health_phrase(["Insomnia", "Anxiety Disorder", "Depressive Disorder"], "male") == \
        "He suffers from Insomnia, Anxiety Disorder and Depressive Disorder."
    assert R.health_phrase(["Insomnia", "Migraine"], "female") == "She suffers from Insomnia and Migraine."
    assert R.health_phrase(["Insomnia"], "female") == "She suffers from Insomnia."
    assert R.health_phrase([], "male") is None
    with pytest.raises(ValueError):
        R.health_phrase(["Insomnia"], "other")


def test_affiliation_phrase():
    assert R.affiliation_phrase("Roman Catholic", "SPÖ", "GPA") == \
        "Roman Catholic. Supports SPÖ. Member of GPA."
    assert R.affiliation_phrase("Roman Catholic", None, None) == "Roman Catholic."
    assert R.affiliation_phrase(None, "Independent", None) == "Politically independent."
    assert R.affiliation_phrase(None, "Independent (no party)", None) == "Politically independent."
    assert R.affiliation_phrase(None, None, "Unite the Union") == "Member of Unite the Union."
    assert R.affiliation_phrase(None, None, None) is None


def test_affiliation_strips_parenthetical_expansion():
    assert R.affiliation_phrase(None, "NFP - La France Insoumise (LFI)", None) == \
        "Supports NFP - La France Insoumise."
    assert R.affiliation_phrase(None, None, "GPA (Gewerkschaft der Privatangestellten)") == \
        "Member of GPA."


def test_socioeconomic_phrase():
    assert R.socioeconomic_phrase("medium_low", "remote", "medium") == \
        "Income tier: medium low. Work mode: remote. Travel frequency: medium."
    assert R.socioeconomic_phrase("high", "onsite", "high") == \
        "Income tier: high. Work mode: onsite. Travel frequency: high."


def test_personality_phrase():
    traits = [("openness", 3), ("conscientiousness", 4), ("extraversion", 2),
              ("agreeableness", 4), ("neuroticism", 2)]
    expected = ("Personality (1-5): openness 3, conscientiousness 4, extraversion 2, "
                "agreeableness 4, neuroticism 2.")
    assert R.personality_phrase(traits) == expected
    assert R.personality_phrase(reversed(traits)) == expected  # BIG_FIVE order
    assert R.personality_phrase([(t, 3) for t in R.BIG_FIVE]).startswith("Personality (1-5): openness 3")
    assert R.personality_phrase([]) is None
    with pytest.raises(ValueError):
        R.personality_phrase([("charm", 4)])
    for bad in (0, 6):
        with pytest.raises(ValueError):
            R.personality_phrase([("openness", bad)])


def test_interests_phrase():
    assert R.interests_phrase(
        ["classical music", "history podcasts", "biography books", "jazz"], "omnivore") == \
        "Enjoys classical music, history podcasts and biography books; follows an omnivore diet."
    assert R.interests_phrase(["jazz"], "vegan") == "Enjoys jazz; follows a vegan diet."
    assert R.interests_phrase(["jazz", "football"], "halal") == \
        "Enjoys jazz and football; follows a halal diet."
    assert R.interests_phrase([], "vegan") == "Follows a vegan diet."


def test_sentence_keeps_case():
    assert R.sentence("SPÖ supporter") == "SPÖ supporter."
    assert R.sentence("tidy look") == "Tidy look."


def test_tables_cover_config_vocabularies():
    labels = {v["label"] for v in DEFAULT_GEN_CONFIG.health["conditions"].values()}
    assert labels and all(labels)
    assert set(DEFAULT_GEN_CONFIG.health["base_prevalence"]) <= set(DEFAULT_GEN_CONFIG.health["conditions"])
    locales = sorted((Path(R.__file__).parent / "config" / "locales").glob("*.yaml"))
    assert locales
    import yaml
    # PORTRAIT_PROMPT_VERSION hashes this module's source, so COUNTRY_NAMES stays a literal
    # here (editing it invalidates the frozen portrait cache); the locale YAML is the source.
    for path in locales:
        d = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert R.COUNTRY_NAMES.get(d["country_code"]) == d["country_name"], path.stem
