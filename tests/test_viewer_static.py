# tests/test_viewer_static.py
"""The page and its ES modules are served; nothing comes from a CDN; pure helpers behave under Node."""
import hashlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.jsharness import STATIC, run_js
from viewer.app import create_app

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
VENDOR = {"force-graph.min.js": 50_000}
REMOVED = ["three.min.js", "three-spritetext.min.js", "3d-force-graph.min.js"]
MODULES = ["api.js", "state.js", "graph.js", "panel.js", "main.js", "analysis.js", "tree.js"]


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "PKG viewer" in r.text
    assert "cdn." not in r.text and "unpkg.com" not in r.text


@pytest.mark.parametrize("name", MODULES)
def test_modules_served(client, name):
    r = client.get(f"/static/{name}")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]


def test_old_bundle_gone(client):
    assert client.get("/static/app.js").status_code == 404 and not (STATIC / "app.js").exists()


def test_white_background(client):
    assert '"#ffffff"' in client.get("/static/graph.js").text, "white background is a requirement"


@pytest.mark.parametrize("name,min_size", VENDOR.items())
def test_vendor_files_served(client, name, min_size):
    r = client.get(f"/static/vendor/{name}")
    assert r.status_code == 200 and len(r.content) > min_size


@pytest.mark.parametrize("name", REMOVED)
def test_old_vendor_files_gone(client, name):
    assert client.get(f"/static/vendor/{name}").status_code == 404


def test_page_loads_main_module_versioned(client):
    html = client.get("/").text
    digest = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(STATIC.glob("*.js")))).hexdigest()[:12]
    assert f'<script type="module" src="/static/main.js?v={digest}"></script>' in html
    assert client.get(f"/static/main.js?v={digest}").status_code == 200


def test_graph_controls_in_index(client):
    html = client.get("/").text
    for needle in ('id="search"', 'id="reset-layout"', 'id="persona-chips"', 'id="run-path"',
                   'id="stats"', 'id="help"', "Solid line"):
        assert needle in html
    for gone in ('id="trail"', 'id="back"', 'id="clear-unpinned"', "Clear unpinned", "Blue pin", 'id="expand"', 'id="expand-domain"',
                 'id="collapse-all"', 'id="expanding"', 'id="legend"', 'id="detail-help"', 'id="stats-per-persona"', " multiple"):
        assert gone not in html


def test_client_uses_focus_only():
    assert "/focus?" in (STATIC / "api.js").read_text()
    js = "".join((STATIC / m).read_text() for m in MODULES)
    for gone in ("/expand", "/detail", "/graph?", "expandAll", "mergeExpanded", "collapseDomain", "isExpandable",
                 "ringsForce", "layoutFanOuts", "ForceGraph3D", "SpriteText", "replaceChildren"):
        assert gone not in js


def test_all_none_controls_wired(client):
    html = client.get("/").text
    dom = html.split('<fieldset id="domains">')[1].split("</fieldset>")[0]
    assert 'data-select="all"' in dom and 'data-select="none"' in dom
    assert "label.row[hidden] { display:none; }" in html
    assert "data-select" not in html.split('<fieldset id="sources">')[1].split("</fieldset>")[0]
    assert "#domains [data-select]" in (STATIC / "main.js").read_text()
    panel = (STATIC / "panel.js").read_text()
    assert 'querySelectorAll("label.row")' in panel and "applyLegend" in panel


def test_modules_have_no_import_side_effects():
    got = run_js("out([A, S, G, P, T, F].map(m => Object.keys(m).length > 0))", A="api.js", S="state.js", G="graph.js", P="panel.js", T="tree.js", F="preferences.js")
    assert got == [True] * 6


def test_empty_domain_labels_filtered():
    got = run_js("""
const s = {domains: ['health','work','unknown'], personas: {p1: {observed: {health: 2}, private: {work: 1}}, p2: {observed: {health: 0}}}};
out([P.nonEmptyLabels(s, new Set(['observed','private'])), P.nonEmptyLabels(s, new Set(['observed']))]);
""", P="panel.js")
    assert got == [["health", "work"], ["health"]]


def test_node_fill_private():
    got = run_js("out([G.nodeFill({source: ['observed','private']}) === G.COLORS.private, G.nodeFill({source: ['observed']}), G.nodeFill({})])", G="graph.js")
    assert got == [True, "#f4f4f4", "#f4f4f4"]


def test_map_link():
    got = run_js("out([G.mapLink({latitude: 48.85, longitude: '2.35'}), G.mapLink({latitude: 1}), G.mapLink({}), "
                 "G.mapLink({latitude: 'x', longitude: 2}), G.mapLink({latitude: '', longitude: 2})])", G="graph.js")
    assert got == ["https://www.openstreetmap.org/?mlat=48.85&mlon=2.35#map=17/48.85/2.35", None, None, None, None]


def test_map_link_html_in_panel():
    got = run_js("out([G.mapLinkHtml({latitude: 1, longitude: 2}), G.mapLinkHtml({})])", G="graph.js")
    assert "openstreetmap.org/?mlat=1&amp;mlon=2" in got[0] and 'target="_blank" rel="noopener"' in got[0]
    assert got[1] == ""


def test_badge_hit_pin_at_top_left():
    place, plain = "{x: 0, y: 0, props: {latitude: 1, longitude: 2}}", "{x: 0, y: 0, props: {}}"
    got = run_js(f"out([G.badgeHit({place}, 20, -15, -15, 1), G.badgeHit({place}, 20, -12, -13, 1), G.badgeHit({place}, 20, 0, 0, 1), "
                 f"G.badgeHit({place}, 20, 15, -15, 1), G.badgeHit({plain}, 20, -15, -15, 1)])", G="graph.js")
    assert got == [True, True, False, False, False]


def test_match_node():
    n = "{label:'Alice Wien', type:'Person', props:{city:'Vienna', n:3}}"
    got = run_js(f"out([G.matchNode({n},'alice'), G.matchNode({n},'PERSON'), G.matchNode({n},'vienna'), G.matchNode({n},'  ALICE '), "
                 f"G.matchNode({n},''), G.matchNode({n},'  '), G.matchNode({n},'zzz'), G.matchNode({n},'3')])", G="graph.js")
    assert got == [True, True, True, True, False, False, False, True]


def test_sum_stats_and_total_row():
    got = run_js("""
const s = {domains: ['health','work'], personas: {
  p1: {observed: {health: 2}, private: {work: 1}, background: {health: 5}},
  p2: {observed: {health: 3, work: 4}}, p3: {observed: {health: 100}}}};
const t = P.sumStats(s, ['p1','p2']);
out([t, P.totalRow(Object.values(t))]);
""", P="panel.js")
    assert got[0] == {"health": {"obs": 5, "priv": 0, "bg": 5}, "work": {"obs": 4, "priv": 1, "bg": 0}}
    assert got[1] == {"obs": 9, "priv": 1, "bg": 5}


def test_focus_url():
    got = run_js("out([A.focusUrl({node: 'http://x/a b', domain: 'work', sources: new Set(['observed','private']), offset: 50, limit: 50}), "
                 "A.focusUrl({node: 'n', domain: null, sources: ['observed']})])", A="api.js")
    assert got == ["/focus?node=http%3A%2F%2Fx%2Fa+b&sources=observed%2Cprivate&offset=50&limit=50&domain=work",
                   "/focus?node=n&sources=observed&offset=0&limit=50"]


def test_reload_sources_invalidates_in_flight_pages():
    js = (STATIC / "main.js").read_text()
    body = js.split("async function reloadSources() {")[1].split("\n}\n")[0]
    assert body.index("epoch++") < body.index("S.resetPages(st)")


def test_profile_html_escapes_and_hides_private():
    got = run_js("""
out([P.profileHtml({name: 'Eda <b>', sex: 'female', archetype: 'student', birth: '--08-19', home: {city: 'Villach', country: 'AT', private_address: true}, private_fields: ['jobTitle', 'nationality'], hubs: []}),
     P.profileHtml({name: 'Carol', sex: null, archetype: null, birth: null, home: null, private_fields: [], hubs: []})]);
""", P="panel.js")
    assert "Eda &lt;b&gt;" in got[0] and "<dd>08-19</dd>" in got[0] and "Villach, AT" in got[0]
    assert "Private" not in got[0] and "jobTitle" not in got[0] and "address" not in got[0]
    assert "undefined" not in got[1] and "null" not in got[1] and "<dl></dl>" in got[1]


def test_profile_card_in_index(client):
    html = client.get("/").text
    assert 'id="profile"' in html and 'id="profile-body"' in html
    assert html.index('id="profile"') < html.index('id="graph-actions"')


def test_tabs_and_timeline_in_index(client):
    html = client.get("/").text
    assert 'id="tabs"' in html and 'data-tab="graph"' in html and 'data-tab="timeline"' in html
    assert 'id="timeline"' in html and 'id="timeline-count"' in html and 'id="views"' in html
    assert client.get("/static/timeline.js").status_code == 200


def test_timeline_popover_container_and_script(client):
    assert 'class="pop"' in client.get("/").text
    js = client.get("/static/timeline.js").text
    assert "export function splittable" in js and '".pop"' in js


def test_tabs_in_order_with_map_and_analysis(client):
    html = client.get("/").text
    assert "oddities" not in html
    assert re.findall(r'data-tab="(\w+)"', html) == ["persona", "graph", "timeline", "map", "analysis", "help"]
    assert 'id="map"' in html and 'id="map-canvas"' in html and 'id="map-side"' in html
    assert '<select id="analysis-view"' in html and 'id="analysis-body"' in html
    assert client.get("/static/analysis.js").status_code == 200


def test_analysis_selector_lists_available_views_in_order():
    got = run_js("""
const mods = {social: './social.js', sensors: './sensors.js'};
out({none: A.availableViews({}), some: A.availableViews(mods),
     html: A.optionsHtml(['sensors', 'social'], 'social', {sensors: 'Sensors (3)'}),
     key: A.showKey('rhythm', 'p1', new Set(['private', 'observed']))});
""", A="analysis.js")
    assert got["none"] == [] and got["some"] == ["sensors", "social"]
    assert got["html"] == '<option value="sensors">Sensors (3)</option><option value="social" selected>Social</option>'
    assert got["key"] == "rhythm|p1|observed,private"


def test_open_node_recentres_without_refit():
    js = (STATIC / "main.js").read_text()
    body = js.split("async function openNode(")[1].split("\n}\n")[0]
    assert "look.fit" not in body and "centreOn(" in body
    assert "graph.centerAt(n.x, n.y, 500)" in js


def test_view_url():
    got = run_js("out([A.viewUrl('map', 'persona_001', new Set(['observed', 'private'])), A.viewUrl('exposure', 'p 1')])", A="api.js")
    assert got == ["/map?persona=persona_001&sources=observed%2Cprivate", "/exposure?persona=p+1"]


@pytest.mark.parametrize("name,min_size", [("leaflet/leaflet.js", 100_000), ("leaflet/leaflet.css", 10_000),
                                           ("leaflet/LICENSE", 1_000), ("leaflet/images/marker-icon.png", 1_000),
                                           ("leaflet/images/layers.png", 500)])
def test_leaflet_vendored(client, name, min_size):
    r = client.get(f"/static/vendor/{name}")
    assert r.status_code == 200 and len(r.content) > min_size


def test_leaflet_loaded_before_main_and_tiles_only_in_map_js(client):
    html = client.get("/").text
    assert '<link rel="stylesheet" href="/static/vendor/leaflet/leaflet.css">' in html
    assert html.index('src="/static/vendor/leaflet/leaflet.js"') < html.index('src="/static/main.js')
    assert "tile.openstreetmap.org" not in html
    assert "https://tile.openstreetmap.org/{z}/{x}/{y}.png" in (STATIC / "map.js").read_text()
    assert "leaflet 1.9.4" in (STATIC / "vendor" / "VERSIONS.txt").read_text()


@pytest.mark.parametrize("name,min_size", [("uplot/uPlot.iife.min.js", 40_000), ("uplot/uPlot.min.css", 1_000), ("uplot/LICENSE", 500)])
def test_uplot_vendored(client, name, min_size):
    r = client.get(f"/static/vendor/{name}")
    assert r.status_code == 200 and len(r.content) > min_size


def test_uplot_loaded_before_main(client):
    html = client.get("/").text
    assert '<link rel="stylesheet" href="/static/vendor/uplot/uPlot.min.css">' in html
    assert html.index('src="/static/vendor/uplot/uPlot.iife.min.js"') < html.index('src="/static/main.js')
    assert "uplot 1.6.31" in (STATIC / "vendor" / "VERSIONS.txt").read_text()


def test_sensors_view_registered(client):
    assert run_js("out([A.MODULES.sensors, A.availableViews().includes('sensors')])", A="analysis.js") == ["./sensors.js", True]
    assert client.get("/static/sensors.js").status_code == 200


def test_group_click_toggles_open_or_collapses_members():
    js = (STATIC / "main.js").read_text()
    body = js.split("function onNodeToggle(")[1].split("\n}\n")[0]
    line = next(l for l in body.splitlines() if 'n.kind === "group"' in l)
    assert "st.groups.set(n.id, true)" in line and "redraw()" in line
    assert "focusOn" not in line and "openNode" not in line
    assert "closeBranchOf(n)" in body   # an open group collapses its member branches



def test_profile_html_ignores_private_values():
    got = run_js("""
out(P.profileHtml({name: 'Eda', sex: null, archetype: null, birth: null, hubs: [], private_fields: ['x'],
       home: {city: 'Graz', country: 'AT', private_address: true, address: {street: 'Main <b>1', postal_code: '8010', locality: 'Graz'}},
       private_values: [{predicate: 'hasCondition', label: 'Flu <b>', id: 'http://x/c"1'}, {predicate: 'jobTitle', label: 'Clerk', id: null}]}));
""", P="panel.js")
    assert "Main" not in got and "Home address" not in got and "Private only" not in got
    assert "<button" not in got and "Flu" not in got and "Clerk" not in got


def test_private_value_listener_gone():
    assert "private-value" not in (STATIC / "main.js").read_text()


def test_profile_get_url_and_reload_refetches_profile():
    got = run_js("out([A.profileUrl('p 1', new Set(['observed','private'])), A.profileUrl('p')])", A="api.js")
    assert got == ["/profile?persona=p+1&sources=observed%2Cprivate", "/profile?persona=p"]
    body = (STATIC / "main.js").read_text().split("async function reloadSources() {")[1].split("\n}\n")[0]
    assert "refreshProfile()" in body
    fn = (STATIC / "main.js").read_text().split("async function refreshProfile() {")[1].split("\n}\n")[0]
    assert "my = epoch" in fn and "my !== epoch" in fn
    assert fn.index("my !== epoch") > fn.index("await api.getProfile")


def test_rhythm_view_registered(client):
    assert run_js("out([A.MODULES.rhythm, A.availableViews().includes('rhythm')])", A="analysis.js") == ["./rhythm.js", True]
    assert client.get("/static/rhythm.js").status_code == 200


def test_finance_view_registered(client):
    assert run_js("out([A.MODULES.finance, A.availableViews().includes('finance')])", A="analysis.js") == ["./finance.js", True]
    assert client.get("/static/finance.js").status_code == 200


def test_social_view_registered(client):
    assert run_js("out([A.MODULES.social, A.availableViews().includes('social')])", A="analysis.js") == ["./social.js", True]
    assert client.get("/static/social.js").status_code == 200


def test_exposure_view_registered(client):
    assert run_js("out([A.MODULES.exposure, A.availableViews()])", A="analysis.js") == [
        "./exposure.js", ["sensors", "rhythm", "finance", "social", "exposure", "preferences"]]
    assert client.get("/static/exposure.js").status_code == 200


def test_hidden_attribute_always_wins(client):
    assert "[hidden] { display: none !important; }" in client.get("/").text


def test_redraw_uses_tree_positions_and_no_forces():
    js = (STATIC / "main.js").read_text()
    body = js.split("function redraw() {")[1].split("\n}\n")[0]
    assert "S.layout(" in body and "T.prune(" not in body and ".fx =" in body and ".fy =" in body   # placements are pruned only on close
    assert "carryPositions" not in js and "chargeStrength" not in js and "renderTrail" not in js
    g = (STATIC / "graph.js").read_text()
    assert 'd3Force("charge", null)' in g and 'd3Force("collide", null)' in g and 'd3Force("link", null)' not in g
    assert 'd3Force("link").strength(0)' in g   # the link force resolves ids to node objects; it must stay, neutralised


def test_open_node_click_collapses_open_branch():
    js = (STATIC / "main.js").read_text()
    body = js.split("function onNodeToggle(")[1].split("\n}\n")[0]
    assert "closeBranchOf(n)" in body and "S.canOpen(n)" in body
    shared = js.split("function closeBranchOf(")[1].split("\n}\n")[0]   # click and the Close branch button share it
    assert "S.closeBranch(" in shared and "T.subtree(" in shared
    assert "hoodKey(" in shared   # an open hub collapses through its own hood key


def test_collapse_prunes_placements_in_redraw():
    got = run_js("""
const st = S.createState(['observed'], ['work']);
S.openPersona(st, 'p1', {id: 'P', domain: null, label: 'Eda'});
const mk = (id) => ({id, label: id, type: 'T', domain: 'work', source: ['observed'], props: {}, degree: 1});
const part = (id, kids) => ({node: mk(id), nodes: kids.map(mk), total: kids.length, offset: 0, limit: 50,
  links: kids.map((k) => ({source: id, target: k, predicate: 'p', domain: 'work', source_graph: ['observed']}))});
S.nextPage(st, '*|P', part('P', ['A']));
S.nextPage(st, S.openHood(st, {id: 'A', domain: null, label: 'A'}), part('A', ['X']));
st.placements.set('X', {x: 5, y: 5, rot: 0});
st.placements.set('A', {x: 9, y: 9, rot: 0});
const before = S.viewData(st);
const tree0 = T.buildTree(before.root, before.tree);
const ids = T.subtree(tree0, 'A');
const owners = S.branchKeys(ids, before.nodes);
S.collapse(st, owners.keys, owners.groups);
const after = S.viewData(st);
const pruned = T.prune(st.placements, T.buildTree(after.root, after.tree));
out({keys: owners.keys, kept: [...pruned.keys()].sort(), hoods: [...st.hoods.keys()]});""", S="state.js", T="tree.js")
    assert got == {"keys": ["*|A"], "kept": ["A"], "hoods": ["*|P"]}


def test_collapse_closes_nested_hoods_and_does_not_rehang_them():
    got = run_js("""
const st = S.createState(['observed'], ['work']);
S.openPersona(st, 'p1', {id: 'P', domain: null, label: 'Eda'});
const mk = (id) => ({id, label: id, type: 'T', domain: 'work', source: ['observed'], props: {}, degree: 1});
const part = (id, kids) => ({node: mk(id), nodes: kids.map(mk), total: kids.length, offset: 0, limit: 50,
  links: kids.map((k) => ({source: id, target: k, predicate: 'p', domain: 'work', source_graph: ['observed']}))});
S.nextPage(st, '*|P', part('P', ['A']));
S.nextPage(st, S.openHood(st, {id: 'A', domain: null, label: 'A'}), part('A', ['B']));
S.nextPage(st, S.openHood(st, {id: 'B', domain: null, label: 'B'}), part('B', ['C']));
const d = S.viewData(st);
const owners = S.branchKeys(T.subtree(T.buildTree(d.root, d.tree), 'A'), d.nodes);
S.collapse(st, owners.keys, owners.groups);
const after = S.viewData(st);
out({keys: owners.keys.sort(), hoods: [...st.hoods.keys()], tree: after.tree, ids: after.nodes.map((n) => n.id).sort()});""", S="state.js", T="tree.js")
    assert got["keys"] == ["*|A", "*|B"] and got["hoods"] == ["*|P"]
    assert got["tree"] == [["P", "A"]] and got["ids"] == ["A", "P"]


def test_reset_layout_clears_placements():
    js = (STATIC / "main.js").read_text()
    body = js.split("function resetLayout(")[1].split("\n}\n")[0]
    assert "st.placements = new Map()" in body and "redraw()" in body
    assert '$("#reset-layout").onclick = resetLayout' in js


def test_close_controls_exist_and_are_wired():
    html = (STATIC / "index.html").read_text()
    js = (STATIC / "main.js").read_text()
    assert 'id="close-all"' in html and html.index('id="reset-layout"') < html.index('id="close-all"')
    assert 'id="close-branch"' in html and 'id="close-branch" class="btn" hidden' in html
    assert '$("#close-all").onclick = closeAll' in js and "S.closeAll(st)" in js
    assert "S.closeBranch(" in js and "P.showCloseBranch(" in js


def test_preferences_view_registered(client):
    assert run_js("out([A.MODULES.preferences, A.TITLES.preferences, A.availableViews()])", A="analysis.js") == [
        "./preferences.js", "Preferences", ["sensors", "rhythm", "finance", "social", "exposure", "preferences"]]
    assert client.get("/static/preferences.js").status_code == 200
    assert "getPolicy" in (STATIC / "api.js").read_text()


def test_fit_camera_keeps_drawing_clear_of_right_overlay():
    got = run_js("""
const box = {x: [-100, 100], y: [-100, 100]};
const free = G.fitCamera(box, 1000, 800, 0), cov = G.fitCamera(box, 1000, 800, 300);
// screen x of the box's right edge: centre of view + (edge - camera x) * zoom
const right = (c) => 500 + (100 - c.x) * c.zoom;
out({freeX: free.x, covRight: right(cov) <= 1000 - 300, zoomSmaller: cov.zoom < free.zoom || cov.zoom === free.zoom});
""", G="graph.js")
    assert got == {"freeX": 0, "covRight": True, "zoomSmaller": True}


def test_tap_ignores_second_click_of_a_double_click():
    got = run_js("""
let r = G.tap(null, 'a', 1000);
const first = r.double;
r = G.tap(r.last, 'a', 1200);
const second = r.double;
r = G.tap(r.last, 'a', 1300);          // third click right after a double: starts over
const third = r.double;
const other = G.tap(G.tap(null, 'a', 0).last, 'b', 100).double;   // different node
const slow = G.tap(G.tap(null, 'a', 0).last, 'a', 301).double;    // too slow: two real clicks
out({first, second, third, other, slow});
""", G="graph.js")
    assert got == {"first": False, "second": True, "third": False, "other": False, "slow": False}


def test_single_click_selects_and_toggles_branch():
    js = (STATIC / "main.js").read_text()
    click = js.split("function onNodeClick(")[1].split("\n}\n")[0]
    assert "renderNodeInfo" in click and "onNodeToggle(n)" in click
    assert "click: onNodeClick" in js and "dblclick" not in js
    graph = (STATIC / "graph.js").read_text()
    assert "if (!t.double) on.click(n)" in graph   # a double click must not toggle twice (open, then close)


def test_graph_fit_survives_a_hidden_canvas():
    js = (STATIC / "main.js").read_text()
    assert "look.fit) { look.fit = false; graph.fitView(0)" in js   # pending fit applied when the Graph tab shows
    assert "el.clientWidth > 0" in (STATIC / "graph.js").read_text()   # no fit while the canvas has no size


def test_help_tab_replaces_sidebar_legend(client):
    html = client.get("/").text
    assert 'data-tab="help"' in html and 'id="help"' in html
    assert 'id="legend"' not in html and 'id="detail-help"' not in html
    sidebar = html[html.index("<aside"):html.index("</aside>")]
    assert "How to read the graph" not in sidebar and "Solid line" not in sidebar
    assert html.index('id="help"') > html.index('id="analysis"')
    for tab in ("persona", "graph", "timeline", "map", "analysis"):
        assert f'href="#help-{tab}"' in html and f'id="help-{tab}"' in html
    for needle in ("Tidy up", "Fit to view", "Filter personas", "Close branch", "Selected node", "Triples per domain",
                   "Sensors", "Rhythm", "Finance", "Social", "Exposure", "Preferences", "What it shows", "How to read it", "How to use it"):
        assert needle in html


def test_graph_toolbar_is_floating_in_graph_view_not_sidebar():
    html = (STATIC / "index.html").read_text()
    js = (STATIC / "main.js").read_text()
    aside = html[html.index("<aside>"):html.index("</aside>")]
    views = html[html.index('<div id="views">'):]
    bar = views[views.index('id="graph-toolbar"'):]
    for i in ("reset-layout", "fit-view", "close-all", "close-branch"):
        assert f'id="{i}"' not in aside
        assert f'id="{i}"' in bar
    assert 'id="search"' in aside and "<h2 class=\"sec-title\">Search</h2>" in aside
    assert '<div id="canvas"></div>' in views   # toolbar is a sibling, force-graph never clears it
    assert '$("#graph-toolbar").hidden = st.view !== "graph"' in js
    graph_help = html[html.index('id="help-graph"'):html.index('id="help-timeline"')]
    side_help = html[html.index('id="help-sidebar"'):]
    assert "<h3>Graph toolbar</h3>" in graph_help and "toolbar in the upper right of the graph" in graph_help
    assert "<h3>Search</h3>" in side_help and "<h3>Graph actions</h3>" not in html


def test_filters_panel_floats_over_graph_not_sidebar():
    html = (STATIC / "index.html").read_text()
    js = (STATIC / "main.js").read_text()
    aside = html[html.index("<aside>"):html.index("</aside>")]
    views = html[html.index('<div id="views">'):]
    assert 'id="domains"' not in aside and 'id="sources"' not in aside and ">Filters<" not in aside
    panel = views[views.index('id="filters-panel"'):]
    assert 'id="domains"' in panel and 'id="sources"' in panel and 'data-select="all"' in panel
    assert 'id="filters-toggle"' in panel and 'id="filters-body"' in panel
    assert '$("#filters-panel").hidden = st.view !== "graph"' in js
    assert "localStorage" in js and "filters-open" in js
    graph_help = html[html.index('id="help-graph"'):html.index('id="help-timeline"')]
    side_help = html[html.index('id="help-sidebar"'):]
    assert "<h3>Filters panel</h3>" in graph_help
    assert "<h3>Filters</h3>" not in side_help and "Filters card" not in html


def test_overlays_share_one_right_column_toolbar_first():
    html = (STATIC / "index.html").read_text()
    views = html[html.index('<div id="views">'):]
    col = views[views.index('id="graph-overlays"'):views.index('id="timeline"')]
    assert col.index('id="graph-toolbar"') < col.index('id="filters-panel"')
    assert views.index('id="canvas"') < views.index('id="graph-overlays"')
    assert "#graph-overlays {" in html and "pointer-events:none" in html and "#graph-overlays > * { pointer-events:auto" in html
    graph_help = html[html.index('id="help-graph"'):html.index('id="help-timeline"')]
    assert "upper right" in graph_help and "on the right of the graph, below the toolbar" in graph_help
