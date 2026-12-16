"""Sensors helpers (viewer/static/sensors.js) under Node: arrows, number format, summary table, interval lookup."""
from tests.jsharness import run_js

def test_arrow_and_fmt():
    got = run_js("out([X.arrow(100, 111), X.arrow(100, 110), X.arrow(100, 89), X.arrow(null, 5), X.arrow(5, null), X.arrow(0, 0), X.arrow(0, 3), "
                 "X.fmt(null), X.fmt(2871.07), X.fmt(7.716), X.fmt(0)])", X="sensors.js")
    assert got == ["↑", "", "↓", "", "", "", "↑", "–", "2871", "7.72", "0"]


def test_summary_table_orders_kinds_and_properties():
    got = run_js("""
const summary = [
  {kind: 'trip', property: 'steps', n: 1, before: 3000, during: 6500, after: 9000},
  {kind: 'gym', property: 'sleep', n: 1, before: 7, during: 7, after: 7},
  {kind: 'gym', property: 'GAD-7_Score', n: 1, before: null, during: 14, after: null},
  {kind: 'gym', property: 'steps', n: 1, before: 2000, during: 4000, after: 7500}];
const t = X.summaryTable(summary);
out({props: t.properties, kinds: t.rows.map(r => r.kind), trip: t.rows[1].cells.map(c => c && [c.during, c.arrow]),
     html: X.summaryHtml(summary), none: X.summaryHtml([])});
""", X="sensors.js")
    assert got["props"] == ["steps", "sleep", "GAD-7_Score"] and got["kinds"] == ["gym", "trip"]
    assert got["trip"] == [[6500, "↑"], None, None]
    assert "Gym day" in got["html"] and "<b>4000↑</b>" in got["html"] and "–" in got["html"]
    assert "No activity intervals" in got["none"]


def test_intervals_at_inclusive_days():
    got = run_js("""
const iv = X.prepareIntervals([{kind: 'trip', id: 't', label: 'T', start: '2024-06-06', end: '2024-06-07', source: 'observed'}]);
const d = (iso) => Date.parse(iso + 'T00:00:00Z') / 864e5;
out([iv[0].d0 === d('2024-06-06'), X.intervalsAt(iv, d('2024-06-05')).length, X.intervalsAt(iv, d('2024-06-07')).length, X.intervalsAt(iv, d('2024-06-08')).length]);
""", X="sensors.js")
    assert got == [True, 0, 1, 0]
