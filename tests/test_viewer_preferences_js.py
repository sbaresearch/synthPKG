"""Preferences view (viewer/static/preferences.js) under Node: sections, escaping, empty state, label."""
from tests.jsharness import run_js

DATA = """{available: true, enabled: true,
  preferences: [
    {facet: 'likes', source: 's1', text: 'Coffee <b>', polarity: 'positive', keys: ['cafe', 'bakery'], count: 2,
     actions: [{id: 'http://x/a"1', label: 'Cafe Uno', type: 'Visit', date: '2024-05-01'}, {id: 'http://x/a2', label: 'Cafe Dos', type: 'Order', date: null}]},
    {facet: 'goal', source: 's2', text: 'Run', polarity: '', keys: ['gym'], count: 0, actions: []}],
  intents: [{key: 'cafe', domain: 'food', source: 's1', realised: 2, unrealised: false}, {key: 'gym', domain: 'health', source: 's2', realised: 0, unrealised: true}],
  unmapped: [{facet: 'need', source: 's3', text: 'Quiet mornings'}],
  dropped: [{facet: 'goals[1]', text: 'Learn pottery', tag: 'pottery'}],
  questions: {written: 2, skipped_ambiguous: 1, skipped_empty: 0}}"""


def test_preferences_html_sections_and_escaping():
    got = run_js(f"out({{html: P.preferencesHtml({DATA})}})", P="preferences.js")
    h = got["html"]
    idx = [h.index(s) for s in ("Preference → actions", "Intents", "Not used", "Benchmark questions")]
    assert idx == sorted(idx)
    assert "Coffee &lt;b&gt;" in h and "Coffee <b>" not in h
    assert h.count('class="link pref-action"') == 2 and 'data-id="http://x/a&quot;1"' in h
    assert "No actions" in h and "unrealised" in h and "pottery" in h and "skipped_ambiguous" in h
    assert "cafe, bakery" in h and "Quiet mornings" in h


def test_preferences_html_empty_state():
    got = run_js("out(P.preferencesHtml({available: false}))", P="preferences.js")
    assert "No policy report for this persona" in got and "<section" not in got


def test_preferences_private_source_off_note():
    got = run_js("out(P.preferencesHtml({available: false, reason: 'private source off'}))", P="preferences.js")
    assert "Turn on the private source to see motivations" in got and "<section" not in got


def test_preferences_label():
    got = run_js(f"out([P.preferencesLabel({{available: false}}), P.preferencesLabel({DATA})])", P="preferences.js")
    assert got == ["Preferences", "Preferences (2 mapped)"]


def test_preferences_not_used_tables_wrap():
    h = run_js(f"out(P.preferencesHtml({DATA}))", P="preferences.js")
    assert h.count('<table class="grid exposure-table">') == 2
