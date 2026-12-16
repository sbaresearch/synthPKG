"""Map helpers (viewer/static/map.js) under Node: visit join, replay state, span, marker size, side-panel HTML."""
import re
from tests.jsharness import STATIC
from tests.jsharness import run_js

MAPDATA = """const data = {
  places: [{id: 'H', name: 'Home', type: 'home', lat: 46.61, lon: 13.86, visits: 0, first: null, last: null, private: true},
           {id: 'C', name: 'Cafe', type: 'cafe', lat: 46.6, lon: 13.85, visits: 2, first: '2024-06-01', last: '2024-06-03', private: false},
           {id: 'P', name: 'Park', type: 'park', lat: 46.62, lon: 13.88, visits: 1, first: '2024-06-02T08:15:00', last: '2024-06-02T08:15:00', private: false}],
  visits: [{id: 'v2', place: 'C', time: '2024-06-03', purpose: 'cafe', source: 'observed'},
           {id: 'v0', place: 'C', time: '2024-06-01', purpose: 'cafe', source: 'observed'},
           {id: 'v1', place: 'P', time: '2024-06-02T08:15:00', purpose: 'leisure', source: 'observed'},
           {id: 'vx', place: 'NOPE', time: '2024-06-02', purpose: null, source: 'observed'}],
  routes: [], unplaced: [{place: 'G', name: 'City <Sports>', type: 'gym', visits: 133}],
  span: {start: '2024-06-01', end: '2024-06-03'}};
"""


def test_join_visits_and_replay_state():
    got = run_js(MAPDATA + """
const vs = M.joinVisits(data);
const at = (iso) => M.replayState(vs, Date.parse(iso));
const a = at('2024-05-31T00:00:00Z'), b = at('2024-06-02T09:00:00Z'), c = at('2024-06-03T00:00:00Z');
out({ids: vs.map(v => v.id), a, b: [b.visiblePlaces, b.pathPoints, b.current.id], c: [c.visiblePlaces, c.pathPoints.length, c.current.id]});
""", M="map.js")
    assert got["ids"] == ["v0", "v1", "v2"], "sorted by time; the visit of an unknown place is dropped"
    assert got["a"] == {"visiblePlaces": [], "pathPoints": [], "current": None}
    assert got["b"] == [["C", "P"], [[46.6, 13.85], [46.62, 13.88]], "v1"]
    assert got["c"] == [["C", "P"], 3, "v2"]


def test_replay_state_empty_and_span_range():
    got = run_js(MAPDATA + """
out([M.replayState([], 1e15), M.spanRange({start: null, end: null}), M.spanRange(data.span),
     M.markerRadius(0), M.markerRadius(133), M.markerRadius(10000)]);
""", M="map.js")
    assert got[0] == {"visiblePlaces": [], "pathPoints": [], "current": None}
    assert got[1] is None
    assert got[2] == {"t0": 1717200000000, "t1": 1717459199999}
    assert got[3] == 4 and round(got[4], 3) == 18 and got[5] == 18


def test_unplaced_and_legend_html_escape():
    got = run_js(MAPDATA + "out([M.unplacedHtml(data.unplaced), M.unplacedHtml([]), M.legendHtml(data.places)]);", M="map.js")
    assert "City &lt;Sports&gt; (gym, 133 visits)" in got[0] and 'data-i="0"' in got[0]
    assert got[1] == ""
    assert got[2].index("cafe") < got[2].index("home") < got[2].index("park") and "private" in got[2]


def test_replay_slider_is_continuous_and_the_pulse_is_visible():
    src = (STATIC / "map.js").read_text()
    assert 'step="any"' in src and 'step="${DAY}"' not in src, "step=DAY would snap max below t1"
    assert re.search(r"circleMarker\(\[0, 0\], \{ radius: 10,", src), "the scrubbing pulse needs a non-zero radius"


def test_format_visit_time_slices_strings_without_inventing_a_time():
    got = run_js("out(['2024-06-01', '2024-06-02T08:15:00', '2024-06-02T08:15:00Z', '2024-06-02T08:15:30+02:00', '2024-06-02T08:15:00.500-05:00'].map(M.formatVisitTime));", M="map.js")
    assert got == ["2024-06-01", "2024-06-02 08:15", "2024-06-02 08:15", "2024-06-02 08:15", "2024-06-02 08:15"]


def test_visit_groups_order_and_replay_filter():
    got = run_js(MAPDATA + """
const vs = M.joinVisits(data);
const all = M.visitGroups(data.places, vs, Infinity), cut = M.visitGroups(data.places, vs, Date.parse('2024-06-02T00:00:00Z'));
out({all: all.map(g => [g.place.id, g.visits.map(v => v.id)]), cut: cut.map(g => [g.place.id, g.visits.map(v => v.id)])});
""", M="map.js")
    assert got["all"] == [["C", ["v2", "v0"]], ["P", ["v1"]]], "count desc, newest first, places without visits omitted"
    assert got["cut"] == [["C", ["v0"]]], "visits after the replay day are excluded"


def test_visits_html_groups_and_selection():
    got = run_js(MAPDATA + """
const groups = M.visitGroups(data.places, M.joinVisits(data), Infinity);
out([M.visitsHtml(groups, null), M.visitsHtml(groups, 'P'), M.visitsHtml([], null)]);
""", M="map.js")
    default, picked, empty = got
    assert "Cafe · 2 visits" in default and "Park · 1 visits" in default and "<details" in default and " open" not in default
    assert "2024-06-03" in default and "2024-06-02 08:15" in default and "2024-06-02 08:15:00" not in default
    assert default.index("2024-06-03") < default.index("2024-06-01"), "most recent first"
    assert "Cafe" not in picked and "Park" in picked and "2024-06-02 08:15" in picked and "<details open" in picked
    assert "All places" in picked and "All places" not in default
    assert "No visits" in empty
    tip, pop = run_js(MAPDATA + "out([M.placeHtml(data.places[1]), M.placeHtml(data.places[1], true)]);", M="map.js")
    assert "Show visits" not in tip and "Show visits" in pop, "the button belongs to the click popup only"
