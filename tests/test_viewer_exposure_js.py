"""Exposure helpers (viewer/static/exposure.js) under Node: grouping, selector label, answer text, HTML."""
from tests.jsharness import run_js

def test_exposure_grouping_label_and_rows():
    got = run_js("""
const q = (id, verdict, extra = {}) => ({id, question: 'Q ' + id, domain: 'health', answer_type: 'string', observed: [], full: [], entities: [], verdict, ...extra});
const data = {available: true, counts: {exposed: 1, partial: 0, hidden: 1, empty: 0, error: 1},
  questions: [q('e', 'error', {message: 'Expected <SelectQuery>'}), q('x', 'exposed', {observed: [['http://d/persona_005_contact_anna']], full: [['http://d/persona_005_contact_anna']], entities: ['http://d/persona_005_contact_anna']}), q('h', 'hidden', {full: [['2024-05-15']]})],
  derived: [{private: 'http://d/le', label: 'job <change>', observed: [{id: 'http://d/ev', label: 'Team sync', projection: 'calendar'}]}]};
out([E.groupByVerdict(data.questions).map(g => [g.verdict, g.items.map(i => i.id)]), E.exposureLabel(data.counts), E.exposureLabel({}),
     E.rowsText([]), E.rowsText([['a', null], ['http://x/y#z', '2']]), E.rowsText([['1'], ['2'], ['3'], ['4']], 2),
     E.exposureHtml(data), E.exposureHtml({available: false}), E.exposureHtml({available: true, questions: [], derived: []})]);
""", E="exposure.js")
    assert got[0] == [["exposed", ["x"]], ["hidden", ["h"]], ["error", ["e"]]]
    assert got[1] == "Exposure (1 exposed · 1 hidden · 1 error)" and got[2] == "Exposure"
    assert got[3] == "–" and got[4] == "a, ; z, 2" and got[5] == "1; 2 … (+2)"
    html = got[6]
    assert 'title="Expected &lt;SelectQuery&gt;"' in html and 'data-id="http://d/persona_005_contact_anna"' in html
    assert "job &lt;change&gt;" in html and "calendar" in html
    assert "dataset.nq is missing" in got[7] and "No benchmark questions" in got[8]
