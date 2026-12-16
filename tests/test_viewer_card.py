from pathlib import Path

import pytest
from rdflib import BNode, URIRef

from viewer.card import Labels, read_card

CARD = Path("tests/fixtures/viewer_run/persona_card.ttl")


def test_identity_and_descriptions():
    c = read_card(CARD, "persona_001")
    assert c["id"] == "persona_001"
    assert c["identity"]["occupation"] == "Retired" and c["identity"]["nationality"] == "AT"
    assert c["identity"]["gender"] == "Man" and c["identity"]["apparent_age"] == 67
    assert c["identity"]["age_reference_date"] == "2024-01-01"   # the timeline anchor, not today
    assert c["identity"]["home_location"] == "Korneuburg, AT"
    assert all(c["descriptions"][k] for k in ("personal", "backstory", "behavior", "social"))


def test_goals_needs_sorted_by_priority():
    c = read_card(CARD, "persona_001")
    assert len(c["goals"]) == 4 and len(c["needs"]) == 3
    pr = [g["priority"] for g in c["goals"]]
    assert pr == sorted(pr, reverse=True)
    assert c["goals"][0]["type"] and not c["goals"][0]["type"].startswith("http")
    assert c["needs"][0]["trigger"]


def test_interests_preferences_traits():
    c = read_card(CARD, "persona_001")
    assert {i["polarity"] for i in c["interests"]} <= {"likes", "dislikes"}
    assert any(i["strength"] is None for i in c["interests"])
    assert c["preferences"][0]["polarity"] == "prefers"
    assert c["preferences"][0]["kind"] is None
    assert sorted(t["trait"] for t in c["traits"]) == [
        "Agreeableness", "Conscientiousness", "Extraversion", "Neuroticism", "Openness"]
    assert all(1 <= t["intensity"] <= 5 for t in c["traits"])


def test_decision_levels_constraints():
    c = read_card(CARD, "persona_001")
    assert c["decision_style"]["risk_attitude"] == "Risk averse"
    assert c["decision_style"]["criteria"] == ["Cost", "Trust"]  # SKOS prefLabels are "cost" / "trust"
    assert set(c["levels"]) == {"autonomy", "confidence", "persistence", "information_seeking"}
    assert all(0.0 <= v <= 1.0 for v in c["levels"].values())
    assert set(c["constraints"]) == {"must", "must_not", "should", "should_not", "may"}
    assert all(isinstance(v, list) for v in c["constraints"].values())


def test_no_raw_iris_in_output():
    assert "http" not in str({k: v for k, v in read_card(CARD, "persona_001").items()})


def test_portrait_sidecar():
    p = read_card(CARD, "persona_001")["portrait"]
    assert p == {"available": True, "backend": "photo", "model": "gpt-image-2", "size": "1024x1024"}


def test_multivalued_constraints_and_missing_fields(tmp_path):
    ttl = CARD.read_text().replace('llmp:mustDo "', 'llmp:mustDo "Second rule"@en, "', 1)
    p = tmp_path / "persona_card.ttl"
    p.write_text(ttl)
    c = read_card(p, "persona_001")
    assert len(c["constraints"]["must"]) == 2
    assert c["portrait"]["available"] is False and c["portrait"]["model"] is None


def test_missing_card_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_card(tmp_path / "nope.ttl", "persona_001")


def test_labels_fallback_camel_case():
    lab = Labels.load()
    assert lab.label(URIRef("https://w3id.org/llm-persona/vocab/someUnknownThing")) == "Some unknown thing"


def test_unknown_persona_fails_fast():
    with pytest.raises(ValueError, match="no persona persona_999"):
        read_card(CARD, "persona_999")


def test_blank_node_label_is_unnamed():
    assert Labels.load().label(BNode()) == "(unnamed)"


def test_garbage_turtle_is_value_error(tmp_path):
    bad = tmp_path / "persona_card.ttl"
    bad.write_text("this is { not turtle")
    with pytest.raises(ValueError, match="cannot parse"):
        read_card(bad, "persona_001")


def test_garbage_sidecar_keeps_card(tmp_path):
    import shutil
    for f in CARD.parent.iterdir():
        shutil.copy(f, tmp_path / f.name)
    (tmp_path / "persona_portrait.json").write_text("{nope")
    p = read_card(tmp_path / "persona_card.ttl", "persona_001")["portrait"]
    assert p["model"] is None and p["backend"] is None and p["available"] is True
