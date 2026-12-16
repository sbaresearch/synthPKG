"""Persona card markup (viewer/static/card.js) under Node: cardHtml is pure."""
import json

from tests.jsharness import run_js

SAMPLE = {
    "id": "persona_001", "available": True,
    "identity": {"full_name": "Ana María <b>Lopez</b>", "gender": "female", "birth_date": "1950-03-02", "apparent_age": 74,
                 "agent_type": "human", "nationality": "Austrian", "home_location": "Vienna", "occupation": "Retired",
                 "community": None},
    "portrait": {"available": True, "backend": "azure", "model": "gpt-image-2", "size": "1024x1024"},
    "descriptions": {"personal": "A calm person.", "backstory": "Worked as a nurse.", "behavior": None, "social": None},
    "goals": [{"label": "Stay active", "type": "health", "priority": 4}, {"label": "Visit family", "type": "social", "priority": 3}],
    "needs": [{"label": "Sleep", "type": "rest", "trigger": "night", "priority": 5}],
    "interests": [{"target": "Gardening", "polarity": "likes", "strength": 0.8},
                  {"target": "Loud music", "polarity": "dislikes", "strength": None}],
    "preferences": [{"target": "Tea", "polarity": "prefers", "strength": 0.5, "kind": "drink"}],
    "traits": [{"trait": t, "intensity": i, "expression": f"{t} shows"} for t, i in
               [("Openness", 4), ("Conscientiousness", 3), ("Extraversion", 2), ("Agreeableness", 5), ("Neuroticism", 1)]],
    "decision_style": {"speed": "slow", "risk_attitude": "averse", "criteria": ["cost", "safety"], "collaboration": "high"},
    "levels": {"autonomy": 0.7, "confidence": None, "persistence": 0.25, "information_seeking": 0.5},
    "constraints": {"must": ["take pills", "sleep early"], "must_not": [], "should": ["walk"], "should_not": [], "may": []},
    "private": [{"group": "Health", "items": [{"label": "Insomnia", "detail": "since the move", "since": "2020-01-05"}]}],
}


def html(card):
    return run_js(f"out(C.cardHtml({json.dumps(card)}))", C="card.js")


def header_meta(birth, apparent, ref="2024-01-01"):
    ident = {**SAMPLE["identity"], "birth_date": birth, "apparent_age": apparent, "age_reference_date": ref}
    out = html({**SAMPLE, "identity": ident})
    return out.split('<div class="hint">')[1].split("</div>")[0]


def test_header_age_is_at_the_timeline_anchor_not_today():
    """Regression: the card showed the age on the wall-clock date (30) instead of the simulated year (27)."""
    meta = header_meta("1996-01-27", 27)
    assert "27 years on 2024-01-01" in meta and "30 years" not in meta


def test_header_age_birthday_before_and_on_reference():
    assert "28 years on 2024-02-24" in header_meta("1996-02-24", None, "2024-02-24")   # birthday counts
    assert "27 years on 2024-02-23" in header_meta("1996-02-24", None, "2024-02-23")


def test_header_age_falls_back_to_apparent_age():
    assert "41 years" in header_meta(None, 41, None)
    assert "41 years on 2024-01-01" in header_meta(None, 41)


def test_card_sections_in_order():
    out = html(SAMPLE)
    heads = ["Description", "Goals", "Needs", "Interests", "Preferences", "Personality", "Decision style", "Levels",
             "Constraints", "Private knowledge"]
    pos = [out.index(f">{h}<") for h in heads]
    assert pos == sorted(pos) and len(set(pos)) == len(pos)


def test_card_chip_and_meter_markup():
    out = html(SAMPLE)
    assert 'class="chip like"' in out and "--strength:0.8" in out
    assert 'class="chip dislike"' in out and "--strength:1" in out
    assert out.count('class="meter"') == 5
    assert 'data-n="4"' in out and "width:70%" in out and "n/a" in out
    assert 'src="/portrait/persona_001"' in out and "Retired" in out and "Insomnia" in out


def test_card_escapes_and_initials():
    out = html(SAMPLE)
    assert "<b>Lopez</b>" not in out and "&lt;b&gt;" in out
    placeholder = html({**SAMPLE, "portrait": {"available": False}})
    assert 'class="portrait placeholder">AM<' in placeholder and "<img" not in placeholder


def test_card_unavailable():
    card = {"id": "persona_001", "available": False, "identity": None, "portrait": None, "descriptions": None,
            "goals": [], "needs": [], "interests": [], "preferences": [], "traits": [], "decision_style": None,
            "levels": None, "constraints": None, "private": SAMPLE["private"]}
    out = html(card)
    assert "no persona card in this folder" in out and "Private knowledge" in out and "Goals" not in out
    card["private"] = []
    assert "Private knowledge" not in html(card)


def test_card_no_raw_iri():
    out = html(SAMPLE)
    assert "http://" not in out and "https://" not in out


def test_clear_persona_state_draws_nothing():
    got = run_js("""
const st = S.createState(['observed'], ['work']);
S.openProfile(st, {id: 'p1', iri: 'x:p1', name: 'P', hubs: [{domain: 'work', triples: 1}]});
S.clearPersona(st);
const v = S.viewData(st);
out([st.persona, st.profile, st.hoods.size, v.nodes.length, v.links.length]);
""", S="state.js")
    assert got == [None, None, 0, 0, 0]


def test_analysis_reset_empties_body_and_option_counts():
    got = run_js("""
const body = {innerHTML: ''}, select = {innerHTML: '', value: 'sensors'};
const root = {querySelector: (q) => q === '#analysis-view' ? select : body};
const a = A.createAnalysis(root, {pick() {}, onError(e) { throw e; }});
body.innerHTML = '<table>old persona</table>';
select.innerHTML = '<option>Sensors (12)</option>';
a.reset();
out([body.innerHTML, select.innerHTML.includes('(12)'), select.innerHTML.includes('Sensors')]);
""", A="analysis.js")
    assert got == ["", False, True]


def test_empty_state_hint():
    out = run_js("out(C.EMPTY)", C="card.js")
    assert "Pick a persona in the sidebar" in out and 'class="hint' in out
