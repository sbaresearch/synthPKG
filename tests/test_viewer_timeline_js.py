"""Timeline helpers (viewer/static/timeline.js) under Node: parsing, lanes, extent, zoom, buckets, axis."""
from tests.jsharness import run_js


def test_parse_time_and_prepare():
    got = run_js("""
out([T.parseTime('2024-06-01') === Date.UTC(2024, 5, 1), T.parseTime('2024-06-14T10:30:00') === Date.UTC(2024, 5, 14, 10, 30),
     T.parseTime('2024-06-01T00:00:00+02:00') === Date.UTC(2024, 4, 31, 22), Number.isNaN(T.parseTime('--08-19')),
     T.prepare([{id: 'a', start: '2024-06-01', end: '2024-06-10'}, {id: 'b', start: '--08-19', end: null}, {id: 'c', start: '2024-06-05', end: null}])
       .map(i => [i.id, i.bar, i.t1 >= i.t0])]);
""", T="timeline.js")
    assert got == [True, True, True, True, [["a", True, True], ["c", False, True]]]


def test_extent_zero_span_and_parse():
    got = run_js("""
const one = T.prepare([{id: 'a', start: '2024-06-01T12:00:00', end: null}, {id: 'b', start: '2024-06-01T12:00:00', end: null}]);
const e = T.extent(one), empty = T.extent([]);
const b = T.bucketize(one, e, 400);
out([e.t1 - e.t0 === T.DAY, (e.t0 + e.t1) / 2 === Date.UTC(2024, 5, 1, 12), empty.t1 - empty.t0 === T.DAY,
     b.length, b[0].count, Number.isFinite(b[0].x)]);
""", T="timeline.js")
    assert got == [True, True, True, 1, 2, True]


def test_lanes_follow_domain_order_and_drop_empty():
    got = run_js("""
out(T.lanes([{domain: 'finance'}, {domain: 'work'}, {domain: 'finance'}, {domain: 'zzz'}], ['health', 'work', 'finance'])
  .map(l => [l.domain, l.items.length]));
""", T="timeline.js")
    assert got == [["work", 1], ["finance", 2], ["zzz", 1]]


def test_bucketize_merges_then_splits_on_zoom():
    got = run_js("""
const items = T.prepare(['08:00', '12:00', '18:00'].map((h, i) => ({id: 'i' + i, start: `2024-06-01T${h}:00`, end: null})));
const year = {t0: Date.UTC(2024, 0, 1), t1: Date.UTC(2025, 0, 1)}, day = {t0: Date.UTC(2024, 5, 1), t1: Date.UTC(2024, 5, 2)};
out([T.bucketize(items, year, 400).map(b => b.count), T.bucketize(items, day, 400).map(b => [b.count, Math.round(b.x)])]);
""", T="timeline.js")
    assert got == [[3], [[1, 133], [1, 200], [1, 300]]]


def test_zoom_is_bounded_by_one_day_and_full_span():
    got = run_js("""
const full = {t0: Date.UTC(2024, 0, 1), t1: Date.UTC(2025, 0, 1)};
const tiny = T.zoomAt(full, 1e-6, 0.5, full), wide = T.zoomAt(tiny, 1e9, 0.5, full), panned = T.panBy(full, 0.5, full);
out([tiny.t1 - tiny.t0 === T.DAY, wide.t0 === full.t0 && wide.t1 === full.t1, panned.t0 === full.t0 && panned.t1 === full.t1]);
""", T="timeline.js")
    assert got == [True, True, True]


def test_axis_ticks_pick_readable_unit():
    got = run_js("""
out([T.axisTicks({t0: Date.UTC(2024, 0, 1), t1: Date.UTC(2025, 0, 1)}, 800).map(t => t.label),
     T.axisTicks({t0: Date.UTC(2024, 5, 1), t1: Date.UTC(2024, 5, 2)}, 800).map(t => t.label)]);
""", T="timeline.js")
    assert got == [["2024-01", "2024-04", "2024-07", "2024-10", "2025-01"], ["2024-06-01", "2024-06-02"]]


def test_set_view_accepts_known_views_only():
    got = run_js("const st = S.createState([], []); S.setView(st, 'timeline'); const a = st.view; S.setView(st, 'bogus'); out([a, st.view]);", S="state.js")
    assert got == ["timeline", "timeline"]


def test_splittable_false_when_zoom_cannot_separate():
    got = run_js("""
const mk = (...hs) => ({items: hs.map(h => ({t0: Date.UTC(2024, 5, 1, h)}))});
const year = {t0: Date.UTC(2024, 0, 1), t1: Date.UTC(2025, 0, 1)}, day = {t0: Date.UTC(2024, 5, 1), t1: Date.UTC(2024, 5, 2)};
out([T.splittable(mk(0, 0, 0), year), T.splittable(mk(1, 5), year), T.splittable(mk(1, 5), day)]);
""", T="timeline.js")
    assert got == [False, True, False]


HARNESS = """
const noop = () => {}, listeners = {}, wl = {};
const ctx = new Proxy({}, {get: () => noop, set: () => true});
const canvas = {clientWidth: 800, clientHeight: 200, style: {}, getContext: () => ctx, addEventListener: (t, f) => { listeners[t] = f; }};
const mk = () => ({hidden: true, style: {}, children: [], innerHTML: '', replaceChildren() { this.children = []; }, appendChild(c) { this.children.push(c); }});
const tip = mk(), pop = mk();
globalThis.window = {addEventListener: (t, f) => { wl[t] = f; }, devicePixelRatio: 1};
globalThis.document = {createElement: () => ({textContent: ''})};
const root = {querySelector: (s) => ({canvas, '.tip': tip, '.pop': pop})[s], getBoundingClientRect: () => ({width: 800, height: 200})};
const picked = [];
const tl = T.createTimeline(root, {pick: (it) => picked.push(it.id)});
const crowd = (n) => Array.from({length: n}, (_, i) => ({id: 'i' + i, label: 'item ' + String(i).padStart(2, '0'), start: '2024-06-01', end: null, domain: 'contacts', source: ['observed']}));
const click = () => {   // the single same-day bubble sits mid-plot on the first lane
  const x = T.LABEL_W + (800 - T.LABEL_W - 8) / 2, y = T.AXIS_H + T.LANE_H / 2;
  listeners.mousedown({offsetX: x, offsetY: y}); wl.mouseup({target: canvas, offsetX: x, offsetY: y});
};
"""


def test_popover_lists_every_item_of_a_crowded_bubble():
    got = run_js(HARNESS + """
tl.setItems(crowd(46), ['contacts']); click();
const all = tl.popItems();
out([all.length, all[0], all[45], pop.hidden]);
""", T="timeline.js")
    assert got == [46, "item 00 · 2024-06-01", "item 45 · 2024-06-01", False]


def test_hover_tip_stays_capped_at_eight_and_pop_scrolls_via_css():
    got = run_js(HARNESS + """
tl.setItems(crowd(46), ['contacts']);
listeners.mousemove({offsetX: T.LABEL_W + (800 - T.LABEL_W - 8) / 2, offsetY: T.AXIS_H + T.LANE_H / 2});
out([tip.innerHTML.split('<br>').filter(s => s.startsWith('item')).length, tip.innerHTML.includes('+38 more')]);
""", T="timeline.js")
    assert got == [8, True]
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "viewer" / "static" / "index.html").read_text()
    pop_rule = next(l for l in html.splitlines() if "#timeline .pop {" in l or "#timeline .pop{" in l)
    assert "max-height:240px" in html and "overflow:auto" in html and pop_rule


def test_set_items_closes_a_stale_popover():
    got = run_js(HARNESS + """
tl.setItems(crowd(46), ['contacts']); click();
const before = tl.popItems().length;
tl.setItems(crowd(3), ['contacts']);
out([before, tl.popItems().length, pop.hidden]);
""", T="timeline.js")
    assert got == [46, 0, True]
