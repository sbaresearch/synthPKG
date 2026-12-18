import pytest

from privpkg.policy_vocab import load_vocabulary, matching_keys


def test_vocabulary_loads_31_keys():
    v = load_vocabulary()
    assert v.enabled is True
    assert len(v.activities) == 31
    assert v.activities["gym"].place_types == ("gym",)
    assert v.activities["walking"].metric == "steps" and v.activities["walking"].monthly_delta == 400
    assert v.activities["health_checkup"].domain == "health"


def test_lexicon_entries_are_unique(tmp_path):
    bad = tmp_path / "v.yaml"
    bad.write_text("enabled: true\nactivities:\n"
                   "  a: {lexicon: [x], cadence_per_week: 1, time_window: [8, 9], days: any}\n"
                   "  b: {lexicon: [x], cadence_per_week: 1, time_window: [8, 9], days: any}\n")
    with pytest.raises(ValueError, match="lexicon entry 'x'"):
        load_vocabulary.__wrapped__(bad)


def test_delta_cap_enforced(tmp_path):
    bad = tmp_path / "v.yaml"
    bad.write_text("enabled: true\nactivities:\n  a: {lexicon: [x], cadence_per_week: 1, "
                   "time_window: [8, 9], days: any, metric: steps, direction: 1, monthly_delta: 900}\n")
    with pytest.raises(ValueError, match="monthly_delta"):
        load_vocabulary.__wrapped__(bad)


def test_every_defect_is_listed(tmp_path):
    bad = tmp_path / "v.yaml"
    bad.write_text("enabled: true\nactivities:\n"
                   "  a: {lexicon: [Up], cadence_per_week: 1, time_window: [9, 8], days: monthly}\n")
    with pytest.raises(ValueError) as e:
        load_vocabulary.__wrapped__(bad)
    msg = str(e.value)
    assert "lower-case" in msg and "time_window" in msg and "days" in msg


def test_lexicon_match_rule():
    v = load_vocabulary()
    assert "walking" in matching_keys(v, "Skip daily walks and walking")
    assert matching_keys(v, "walking") == ("walking",)
    assert "sleep_hygiene" not in matching_keys(v, "a restaurant of interest")
    assert matching_keys(v, "Secure a steady and predictable income") == ("saving",)


def test_appointment_evidence_requires_medical_specialty():
    v = load_vocabulary()
    for key in ("health_checkup", "medication_routine"):
        ev = [e for e in v.activities[key].evidence if e.cls == "schema:Event"]
        assert ev and all(e.predicate == "schema:medicalSpecialty" for e in ev)


def test_merchant_categories_cover_config_pools():
    v = load_vocabulary()
    cats = {c for a in v.activities.values() for c in a.merchant_categories}
    assert {"health_food", "organic_food", "specialty_food", "music", "fitness",
            "outdoor", "newspapers"} <= cats


def test_healthy_eating_weight_metric():
    a = load_vocabulary().activities["healthy_eating"]
    assert (a.metric, a.direction, a.monthly_delta) == ("weight_kg", -1, -0.3)


def test_shared_evidence_is_exposed():
    shared = load_vocabulary().shared_evidence
    assert {"walking", "gardening", "hiking", "cycling", "photography"} <= set(shared["walking"]) | {"walking"}
    assert "gardening" in shared["walking"] and "walking" in shared["gardening"]
    assert "yoga" in shared["gym"]
    assert "saving" not in shared


def test_privacy_exclusion_loaded_and_validated(tmp_path):
    assert "privacy" in load_vocabulary().privacy_exclusion
    bad = tmp_path / "v.yaml"
    bad.write_text("enabled: true\nprivacy_exclusion: '('\nactivities:\n"
                   "  a: {lexicon: [x], cadence_per_week: 1, time_window: [8, 9], days: any}\n")
    with pytest.raises(ValueError, match="privacy_exclusion"):
        load_vocabulary.__wrapped__(bad)


def test_privacy_texts_match_no_key():
    v = load_vocabulary()
    assert matching_keys(v, "keep children's data private") == ()
    assert matching_keys(v, "Change the account password regularly") == ()
    assert matching_keys(v, "ignore security warnings about family") == ()
    assert matching_keys(v, "Spend more time with family and close friends") == ("family_time",)
