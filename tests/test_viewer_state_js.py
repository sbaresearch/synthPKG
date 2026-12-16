"""Pure exploration state (viewer/static/state.js) under Node."""
from tests.jsharness import run_js

PAGE = """
const page = (id, n, offset, total, domain = 'work') => ({
  node: {id, label: id, type: 'T', domain: 'core', source: ['observed'], props: {}, degree: total},
  nodes: Array.from({length: n}, (_, i) => ({id: `${id}/c${offset + i}`, label: `c${offset + i}`, domain, source: ['observed'], props: {}, degree: 0})),
  links: Array.from({length: n}, (_, i) => ({source: id, target: `${id}/c${offset + i}`, predicate: 'p', domain, source_graph: ['observed']})),
  total, offset, limit: 50});
const fresh = (domains = ['work', 'core']) => { const st = S.createState(['observed'], domains);
  S.openPersona(st, 'p1', {id: 'P', domain: null, label: 'Eda'}); return st; };
"""


def test_open_hood_accumulates_and_is_idempotent():
    got = run_js(PAGE + """
const st = fresh();
S.nextPage(st, '*|P', page('P', 3, 0, 3));
const ret = [S.openHood(st, {id: 'A', domain: 'work', label: 'work'}), S.openHood(st, {id: 'A', domain: 'work', label: 'work'})];
out({keys: [...st.hoods.keys()], ret, loaded: st.hoods.get('*|P').loaded});
""", S="state.js")
    assert got == {"keys": ["*|P", "work|A"], "ret": ["work|A", "work|A"], "loaded": True}


def test_collapse_drops_keys_but_never_the_hubs_hood():
    got = run_js("""
const st = S.createState(['observed'], ['work', 'core']);
S.openProfile(st, {id: 'persona_001', iri: 'P', name: 'Eda', hubs: [{domain: 'work', triples: 3}]});
S.openHood(st, {id: 'A', domain: null, label: 'A'}); S.openHood(st, {id: 'B', domain: null, label: 'B'});
st.groups.set('group:x', true);
S.collapse(st, ['*|A', '*|P'], ['group:x']);
out({keys: [...st.hoods.keys()], groupClosed: !st.groups.has('group:x')});
""", S="state.js")
    assert got["keys"] == ["*|P", "*|B"] and got["groupClosed"] is True


TREE_PROFILE = """
const profile = {id: 'persona_001', iri: 'P', name: 'Eda', hubs: [{domain: 'work', triples: 5}, {domain: 'health', triples: 4}]};
const mk = (id, domain = 'work', type = 'T') => ({id, label: id, type, domain, source: [], props: {}, degree: 1});
const part = (id, kids, domain = 'work', hd = 'core') => ({node: {...mk(id, hd), degree: kids.length}, nodes: kids.map(k => mk(k, domain)),
  links: kids.map(k => ({source: id, target: k, predicate: 'p', domain, source_graph: ['observed']})), total: kids.length, offset: 0, limit: 50});
const prof = () => { const st = S.createState(['observed'], ['work', 'health', 'core']); S.openProfile(st, profile); return st; };
"""


def test_view_data_tree_edges_in_opening_order():
    got = run_js(TREE_PROFILE + """
const st = prof();
S.nextPage(st, S.openHood(st, {id: 'P', domain: 'work', label: 'work'}), part('P', ['A', 'B']));
S.nextPage(st, S.openHood(st, {id: 'A', domain: null, label: 'A'}), part('A', ['X']));
const v = S.viewData(st);
out({root: v.root, tree: v.tree});
""", S="state.js")
    assert got["root"] == "P"
    assert got["tree"] == [["P", "hub:work"], ["P", "hub:health"], ["hub:work", "A"], ["hub:work", "B"], ["A", "X"]]


def test_view_data_tree_edges_two_parents():
    got = run_js(TREE_PROFILE + """
const st = S.createState(['observed'], ['work', 'core']);
S.openPersona(st, 'p1', {id: 'P', domain: null, label: 'Eda'});
S.nextPage(st, '*|P', part('P', ['A', 'B']));
S.nextPage(st, S.openHood(st, {id: 'A', domain: null, label: 'A'}), part('A', ['X']));
S.nextPage(st, S.openHood(st, {id: 'B', domain: null, label: 'B'}), part('B', ['X']));
const v = S.viewData(st);
out({xCount: v.nodes.filter(n => n.id === 'X').length, firstX: v.tree.find(e => e[1] === 'X'),
     links: v.links.filter(l => l.target === 'X').length, order: v.tree.filter(e => e[1] === 'X')});
""", S="state.js")
    assert got["xCount"] == 1 and got["firstX"] == ["A", "X"] and got["links"] == 2
    assert got["order"] == [["A", "X"], ["B", "X"]]


def test_group_by_type_reports_tree_edges():
    got = run_js(GROUPS + """
const a = kids('P', 'Visit', 5), c = kids('P', 'Call', 1, 'work', 'c');
const items = [...a, ...c], links = lk('P', items);
const closed = S.groupByType(items, links, 'P').tree;
const open = S.groupByType(items, links, 'P', 4, new Map([['group:P|Visit', true]])).tree;
out({closed, open});
""", S="state.js")
    assert got["closed"] == [["P", "group:P|Visit"], ["P", "c0"]]
    assert len(got["open"]) == 7 and got["open"].count(["group:P|Visit", "Visit0"]) == 1


def test_orphan_hood_hangs_from_its_domain_hub():
    got = run_js(TREE_PROFILE + """
const st = prof();
S.nextPage(st, S.openHood(st, {id: 'P', domain: 'work', label: 'work'}), part('P', ['A']));
S.nextPage(st, S.openHood(st, {id: 'A', domain: null, label: 'A'}), part('A', ['X']));   // A is an item of the work hood
S.nextPage(st, S.openHood(st, {id: 'Z', domain: null, label: 'Z'}), part('Z', [], 'health', 'health'));   // Z is on no hood
const tree = S.viewData(st).tree;
out({orphan: tree[tree.length - 1], notOrphan: tree.filter(e => e[1] === 'A').length > 1});
""", S="state.js")
    assert got == {"orphan": ["hub:health", "Z"], "notOrphan": False}


def test_orphan_without_a_hub_hangs_from_the_root():
    got = run_js(TREE_PROFILE + """
const st = prof();
S.nextPage(st, S.openHood(st, {id: 'Z', domain: null, label: 'Z'}), part('Z', [], 'finance', 'finance'));
out(S.viewData(st).tree);
""", S="state.js")
    assert got == [["P", "hub:work"], ["P", "hub:health"], ["P", "Z"]]


def test_owner_flags_without_pin_or_focus():
    got = run_js(PAGE + """
const st = fresh();
S.nextPage(st, '*|P', page('P', 3, 0, 50));
const head = S.viewData(st).nodes.find(n => n.id === 'P');
out({owner: head.owner, ownerKey: head.ownerKey, more: head.more, hasPinned: 'pinned' in head, hasFocus: 'focus' in head});
""", S="state.js")
    assert got == {"owner": True, "ownerKey": "*|P", "more": 47, "hasPinned": False, "hasFocus": False}


def test_can_open():
    got = run_js("""out([S.canOpen({type: 'Persona', degree: 0}), S.canOpen({degree: 3}), S.canOpen({degree: 0}), S.canOpen({kind: 'group', degree: 6})]);""", S="state.js")
    assert got == [True, True, False, False]


def test_next_page_pages_and_rejects_stale():
    got = run_js(PAGE + """
const st = fresh(); const key = '*|P';
const r0 = S.pageRequest(st, key);
S.nextPage(st, key, page('P', 50, 0, 51));
const r1 = S.pageRequest(st, key);
S.nextPage(st, key, page('P', 50, 0, 51));
const dup = [st.hoods.get(key).nodes.size, st.hoods.get(key).offset];
S.nextPage(st, key, page('P', 1, 50, 51));
const head = S.viewData(st).nodes.find(n => n.id === 'P');
out({r0, r1, dup, end: [st.hoods.get(key).nodes.size, S.pageRequest(st, key), head.more]});
""", S="state.js")
    assert got["r0"] == {"node": "P", "domain": None, "offset": 0}
    assert got["r1"] == {"node": "P", "domain": None, "offset": 50}
    assert got["dup"] == [50, 50], "a page delivered twice is ignored"
    assert got["end"] == [51, None, 0]


def test_view_data_filters_domains_and_marks_owner():
    got = run_js(PAGE + """
const st = fresh(['work']);
const part = page('P', 2, 0, 5);
part.nodes.push({id: 'H', label: 'H', domain: 'health', source: ['private'], props: {}, degree: 0});
part.links.push({source: 'P', target: 'H', predicate: 'q', domain: 'health', source_graph: ['private']});
S.nextPage(st, '*|P', part);
const v = S.viewData(st); const head = v.nodes.find(n => n.id === 'P');
out({ids: v.nodes.map(n => n.id).sort(), links: v.links.length, head: [head.owner, head.more, head.ownerKey]});
""", S="state.js")
    assert got == {"ids": ["P", "P/c0", "P/c1"], "links": 2, "head": [True, 2, "*|P"]}


def test_reset_pages_keeps_hoods_and_reloads():
    got = run_js(PAGE + """
const st = fresh(); const key = '*|P';
S.nextPage(st, key, page('P', 2, 0, 2)); S.resetPages(st);
out([st.hoods.get(key).loaded, st.hoods.get(key).nodes.size, S.pageRequest(st, key)]);
""", S="state.js")
    assert got == [False, 0, {"node": "P", "domain": None, "offset": 0}]


def test_page_after_reset_is_accepted_once():
    """State contract: after resetPages a page at offset 0 merges once; main.js bumps its epoch so stale replies never get here."""
    got = run_js(PAGE + """
const st = fresh(); const key = '*|P';
S.resetPages(st);
S.nextPage(st, key, page('P', 2, 0, 2)); S.nextPage(st, key, page('P', 2, 0, 2));
out([st.hoods.get(key).nodes.size, st.hoods.get(key).offset]);
""", S="state.js")
    assert got == [2, 2]


def test_hub_page_and_open_profile():
    got = run_js("""
const profile = {id: 'persona_001', iri: 'P', name: 'Eda', hubs: [{domain: 'health', triples: 8}, {domain: 'work', triples: 47}]};
const st = S.createState(['observed'], ['health', 'work', 'core']);
S.openProfile(st, profile);
const v = S.viewData(st);
const wk = S.openHood(st, {id: 'P', domain: 'work', label: 'work'}), req = S.pageRequest(st, wk);
const hub = v.nodes.find(n => n.id === 'hub:work');
out({ids: v.nodes.map(n => n.id).sort(), hub: [hub.kind, hub.label, hub.domain, hub.triples, hub.degree],
     links: v.links.map(l => [l.target, l.domain]), req,
     root: [[...st.hoods.values()][0].kind, S.pageRequest(st, '*|P'), S.viewData(st).nodes.length]});
""", S="state.js")
    assert got["ids"] == ["P", "hub:health", "hub:work"]
    assert got["hub"] == ["hub", "work", "work", 47, 0]
    assert got["links"] == [["hub:health", "health"], ["hub:work", "work"]]
    assert got["req"] == {"node": "P", "domain": "work", "offset": 0}
    assert got["root"] == ["hubs", None, 3], "the root hood draws the hubs without a request"


def test_empty_domain_note():
    got = run_js("out(S.emptyDomainNote('network'))", S="state.js")
    assert got == "No direct relations in network; see the Timeline tab"


def test_hub_relations_fill_after_first_page_and_survive_navigation():
    got = run_js("""
const profile = {id: 'persona_001', iri: 'P', name: 'Eda', hubs: [{domain: 'calendar', triples: 4114}, {domain: 'network', triples: 9}]};
const st = S.createState(['observed'], ['calendar', 'network', 'core']);
S.openProfile(st, profile);
const hub = () => S.viewData(st).nodes.find(n => n.id === 'hub:calendar');
const before = hub().relations;
const key = S.openHood(st, {id: 'P', domain: 'calendar', label: 'calendar'});
S.nextPage(st, key, {node: {id: 'P', degree: 12}, nodes: [], links: [], total: 12, offset: 0, limit: 50});
out([before, hub().relations, S.viewData(st).nodes.find(n => n.id === 'hub:network').relations]);
""", S="state.js")
    assert got == [None, 12, None]


def test_incoming_links_draw_the_far_end():
    got = run_js("""
const st = S.createState(['observed'], ['calendar', 'core']);
S.openPersona(st, 'persona_001', {id: 'P', domain: 'calendar', label: 'calendar'});
S.nextPage(st, 'calendar|P', {node: {id: 'P', label: 'P', domain: 'core', degree: 1}, offset: 0, limit: 50, total: 1,
  nodes: [{id: 'E', label: 'E', domain: 'calendar', degree: 1}],
  links: [{source: 'E', target: 'P', predicate: 'attendee', domain: 'calendar'}]});
const v = S.viewData(st);
out([v.nodes.map(n => n.id).sort(), v.links.map(l => [l.source, l.target])]);
""", S="state.js")
    assert got == [["E", "P"], [["E", "P"]]]


def test_views_and_analysis_view():
    got = run_js("""
const st = S.createState(['observed'], ['work']);
const start = st.analysisView;
S.setAnalysisView(st, 'finance'); S.setAnalysisView(st, 'nope');
S.setView(st, 'map'); const map = st.view; S.setView(st, 'analysis'); S.setView(st, 'bogus');
out({start, analysis: st.analysisView, map, view: st.view, views: S.VIEWS, all: S.ANALYSIS_VIEWS});
""", S="state.js")
    assert got["start"] == "sensors" and got["analysis"] == "finance"
    assert got["map"] == "map" and got["view"] == "analysis"
    assert got["views"] == ["persona", "graph", "timeline", "map", "analysis", "help"]
    assert got["all"] == ["sensors", "rhythm", "finance", "social", "exposure", "preferences"]


GROUPS = """
const kids = (parent, type, n, domain = 'work', pre = type) => Array.from({length: n}, (_, i) => ({id: `${pre}${i}`, label: `${pre}${i}`, type, domain, source: ['observed'], props: {}, degree: 0}));
const lk = (parent, ns, p = 'has') => ns.map(n => ({source: parent, target: n.id, predicate: p, domain: n.domain, source_graph: ['observed']}));
"""


def test_group_by_type_folds_only_large_types():
    got = run_js(GROUPS + """
const a = kids('P', 'Visit', 5), b = kids('P', 'Note', 3), c = kids('P', 'Doc', 4, 'finance');
const items = [...a, ...b, ...c], links = lk('P', items);
const r = S.groupByType(items, links, 'P');
const open = S.groupByType(items, links, 'P', 4, new Map([['group:P|Visit', true]]));
const g = r.nodes.find(n => n.id === 'group:P|Visit');
out({ids: r.nodes.map(n => n.id).sort(), g: [g.kind, g.label, g.degree, g.open, g.domain, g.members.length],
     links: r.links.map(l => `${l.source}>${l.target}`).sort(),
     openLinks: open.links.filter(l => l.source === 'group:P|Visit').length, openIds: open.nodes.length,
     min: S.groupByType(b, lk('P', b), 'P', 3).nodes.map(n => n.id)});
""", S="state.js")
    assert got["ids"] == ["Note0", "Note1", "Note2", "group:P|Doc", "group:P|Visit"]
    assert got["g"] == ["group", "Visit · 5", 5, False, "work", 5]
    assert "P>group:P|Visit" in got["links"] and "P>Visit0" not in got["links"] and "P>Note1" in got["links"]
    assert got["openLinks"] == 5 and got["openIds"] == 5 + 3 + 2
    assert got["min"] == ["group:P|Note"]


def test_group_per_parent_and_majority_domain():
    got = run_js(GROUPS + """
const x = kids('A', 'Visit', 4, 'work', 'x'), y = kids('B', 'Visit', 4, 'work', 'y');
y[0].domain = 'health'; y[1].domain = 'health'; y[2].domain = 'health';
const ra = S.groupByType(x, lk('A', x), 'A'), rb = S.groupByType(y, lk('B', y), 'B');
out([ra.nodes[0].id, rb.nodes[0].id, rb.nodes[0].domain, ra.nodes[0].domain]);
""", S="state.js")
    assert got == ["group:A|Visit", "group:B|Visit", "health", "work"]


def test_view_data_groups_per_hood_and_persists_open():
    got = run_js(GROUPS + """
const st = S.createState(['observed'], ['work', 'core']);
S.openPersona(st, 'p1', {id: 'P', domain: 'work', label: 'work'});
const ms = kids('P', 'Visit', 6);
S.nextPage(st, 'work|P', {node: {id: 'P', label: 'P', type: 'Persona', domain: 'core', source: [], props: {}, degree: 6}, nodes: ms, links: lk('P', ms), total: 6, offset: 0, limit: 50});
const closed = S.viewData(st);
st.groups.set('group:P|Visit', true);
const open = S.viewData(st);
out([closed.nodes.map(n => n.id).sort(), open.nodes.length, open.links.filter(l => l.source === 'group:P|Visit').length, S.canOpen({kind: 'group', degree: 6})]);
""", S="state.js")
    assert got == [["P", "group:P|Visit"], 8, 6, False]


def test_hub_links_in_view_data():
    got = run_js("""
const st = S.createState(['observed'], ['health', 'work', 'core']);
S.openProfile(st, {id: 'persona_001', iri: 'P', name: 'Eda', hubs: [{domain: 'health', triples: 8}, {domain: 'work', triples: 47}]});
out(S.viewData(st).links.map(l => [l.source, l.target, l.predicate, l.domain, l.source_graph]));
""", S="state.js")
    assert got == [["P", "hub:health", "health", "health", ["observed"]], ["P", "hub:work", "work", "work", ["observed"]]]


def test_expanded_member_keeps_its_group_open():
    got = run_js(GROUPS + """
const st = S.createState(['observed'], ['work', 'core']);
S.openPersona(st, 'p1', {id: 'P', domain: 'work', label: 'work'});
const ms = kids('P', 'Visit', 6);
const head = (id) => ({id, label: id, type: 'T', domain: 'core', source: [], props: {}, degree: 1});
S.nextPage(st, 'work|P', {node: head('P'), nodes: ms, links: lk('P', ms), total: 6, offset: 0, limit: 50});
st.groups.set('group:P|Visit', true);
S.openHood(st, {id: 'Visit2', domain: null, label: 'Visit2'});
const kid = {id: 'k', label: 'k', type: 'Other', domain: 'work', source: [], props: {}, degree: 0};
S.nextPage(st, '*|Visit2', {node: head('Visit2'), nodes: [kid], links: lk('Visit2', [kid]), total: 1, offset: 0, limit: 50});
st.groups.set('group:P|Visit', false);   // close the group
const v = S.viewData(st);
out([v.nodes.some(n => n.id === 'Visit2'), v.links.filter(l => l.target === 'Visit2').map(l => l.source), v.nodes.some(n => n.id === 'Visit3')]);
""", S="state.js")
    assert got == [True, ["group:P|Visit"], True]


def test_hub_neighbourhood_branches_from_the_hub():
    got = run_js("""
const st = S.createState(['observed'], ['health', 'work', 'core']);
S.openProfile(st, {id: 'persona_001', iri: 'P', name: 'Eda', hubs: [{domain: 'health', triples: 8}, {domain: 'work', triples: 47}]});
S.openHood(st, {id: 'P', domain: 'work', label: 'work'});
const it = (id) => ({id, label: id, type: 'Job', domain: 'work', source: [], props: {}, degree: 1});
const head = {id: 'P', label: 'Eda', type: 'Persona', domain: 'core', source: [], props: {}, degree: 3};
const lk = (id) => ({source: 'P', target: id, predicate: 'hasJob', domain: 'work', source_graph: ['observed']});
S.nextPage(st, 'work|P', {node: head, nodes: [it('j1'), it('j2')], links: [lk('j1'), lk('j2')], total: 2, offset: 0, limit: 50});
const v = S.viewData(st);
out(v.links.filter(l => l.target === 'j1' || l.target === 'j2').map(l => l.source));
""", S="state.js")
    assert got == ["hub:work", "hub:work"]


def test_hood_without_domain_keeps_the_persona_as_parent():
    got = run_js("""
const st = S.createState(['observed'], ['work', 'core']);
S.openProfile(st, {id: 'persona_001', iri: 'P', name: 'Eda', hubs: [{domain: 'work', triples: 47}]});
S.openPersona(st, 'persona_001', {id: 'P', domain: null, label: 'Eda'});
const it = (id) => ({id, label: id, type: 'Job', domain: 'work', source: [], props: {}, degree: 1});
const head = {id: 'P', label: 'Eda', type: 'Persona', domain: 'core', source: [], props: {}, degree: 3};
const lk = (id) => ({source: 'P', target: id, predicate: 'hasJob', domain: 'work', source_graph: ['observed']});
S.nextPage(st, '*|P', {node: head, nodes: [it('j1'), it('j2')], links: [lk('j1'), lk('j2')], total: 2, offset: 0, limit: 50});
out(S.viewData(st).links.filter(l => l.target === 'j1' || l.target === 'j2').map(l => l.source));
""", S="state.js")
    assert got == ["P", "P"]


CLOSE_SETUP = """
const st = S.createState(['observed'], ['work', 'health', 'core']);
S.openProfile(st, {id: 'persona_001', iri: 'P', name: 'Eda', hubs: [{domain: 'work', triples: 5}, {domain: 'health', triples: 4}]});
const it = (id, domain) => ({id, label: id, type: 'T', domain, source: [], props: {}, degree: 1});
const head = (id) => ({id, label: id, type: 'T', domain: 'core', source: [], props: {}, degree: 2});
const lk = (s, t, domain) => ({source: s, target: t, predicate: 'p', domain, source_graph: ['observed']});
const page = (id, kids, domain) => ({node: head(id), nodes: kids.map((k) => it(k, domain)), links: kids.map((k) => lk(id, k, domain)), total: kids.length, offset: 0, limit: 50});
S.openHood(st, {id: 'P', domain: 'work', label: 'work'}); S.nextPage(st, 'work|P', page('P', ['j1', 'j2'], 'work'));
S.openHood(st, {id: 'j1', domain: null, label: 'j1'}); S.nextPage(st, '*|j1', page('j1', ['k1'], 'work'));
S.openHood(st, {id: 'P', domain: 'health', label: 'health'}); S.nextPage(st, 'health|P', page('P', ['h1'], 'health'));
const draw = () => { const d = S.viewData(st); return {d, tree: T.buildTree(d.root, d.tree)}; };
const pl = (x) => ({x, y: x, rot: 0});
st.placements = new Map([['hub:work', pl(1)], ['hub:health', pl(2)], ['j1', pl(3)], ['k1', pl(4)], ['h1', pl(5)]]);
"""


def test_close_branch_drops_subtree_keeps_outside_placements():
    got = run_js(CLOSE_SETUP + """
let {d, tree} = draw();
S.closeBranch(st, T.subtree(tree, 'j1'), d.nodes);          // a leaf-owning node inside the work branch
({d, tree} = draw());
const afterJ = {hoods: [...st.hoods.keys()].sort(), ids: d.nodes.map((n) => n.id).sort()};
({d, tree} = draw());
S.closeBranch(st, T.subtree(tree, 'hub:work'), d.nodes, S.hoodKey('P', 'work'));   // the whole work hub
({d, tree} = draw());
st.placements = T.prune(st.placements, tree);
out({afterJ, hoods: [...st.hoods.keys()].sort(), ids: d.nodes.map((n) => n.id).sort(), placed: [...st.placements.keys()].sort()});
""", S="state.js", T="tree.js")
    assert "*|j1" not in got["afterJ"]["hoods"] and "k1" not in got["afterJ"]["ids"] and "j2" in got["afterJ"]["ids"]
    assert got["hoods"] == ["*|P", "health|P"]
    assert "j1" not in got["ids"] and "j2" not in got["ids"] and "hub:work" in got["ids"] and "h1" in got["ids"]
    assert got["placed"] == ["h1", "hub:health", "hub:work"]


def test_close_all_back_to_hubs_and_prunes_placements():
    got = run_js(CLOSE_SETUP + """
st.groups.set('group:x', true);
S.closeAll(st);
const {d, tree} = draw();
st.placements = T.prune(st.placements, tree);
out({hoods: [...st.hoods.keys()], groups: st.groups.size, ids: d.nodes.map((n) => n.id).sort(), placed: [...st.placements.keys()].sort()});
""", S="state.js", T="tree.js")
    assert got["hoods"] == ["*|P"] and got["groups"] == 0
    assert got["ids"] == ["P", "hub:health", "hub:work"]
    assert got["placed"] == ["hub:health", "hub:work"]


def test_close_branch_visibility_by_selection():
    got = run_js(CLOSE_SETUP + """
const {d, tree} = draw();
const by = (id) => d.nodes.find((n) => n.id === id);
const hubOpen = by('hub:work'), hubClosed = {...by('hub:work'), domain: 'other'};
out({openHub: S.canCloseBranch(st, hubOpen, tree.root), closedHub: S.canCloseBranch(st, hubClosed, tree.root),
     openNode: S.canCloseBranch(st, by('j1'), tree.root), leaf: S.canCloseBranch(st, by('j2'), tree.root),
     root: S.canCloseBranch(st, by('P'), tree.root), none: S.canCloseBranch(st, undefined, tree.root)});
""", S="state.js", T="tree.js")
    assert got == {"openHub": True, "closedHub": False, "openNode": True, "leaf": False, "root": False, "none": False}



def test_sources_reload_keeps_placements():
    got = run_js(CLOSE_SETUP + """
st.placements = new Map([['j1', pl(3)], ['k1', pl(4)]]);
S.resetPages(st);
const mid = S.layout(st);                       // the transient screen: only persona + hubs
const kept = [...st.placements.keys()].sort();
for (const k of st.hoods.keys()) if (st.hoods.get(k).kind !== 'hubs') {
  const h = st.hoods.get(k); S.nextPage(st, k, page(h.id, h.id === 'P' ? (h.domain === 'work' ? ['j1', 'j2'] : ['h1']) : ['k1'], h.domain || 'work'));
}
const after = S.layout(st);
out({kept, pos: after.pos.get('k1'), midHasJ1: mid.pos.has('j1')});
""", S="state.js")
    assert got["kept"] == ["j1", "k1"] and got["midHasJ1"] is False
    assert got["pos"] == {"x": 4, "y": 4}


def test_close_branch_and_close_all_drop_placements():
    got = run_js(CLOSE_SETUP + """
let {d, tree} = draw();
S.closeBranch(st, T.subtree(tree, 'j1'), d.nodes);
const a = [...st.placements.keys()].sort();
S.closeAll(st);
out({a, b: [...st.placements.keys()].sort()});
""", S="state.js", T="tree.js")
    assert got["a"] == ["h1", "hub:health", "hub:work"]
    assert got["b"] == ["hub:health", "hub:work"]



def test_every_drawn_node_has_a_tree_parent_when_domain_filtered_or_orphan():
    got = run_js(CLOSE_SETUP + """
const inTree = () => { const d = S.viewData(st); const t = T.buildTree(d.root, d.tree);
  return d.nodes.filter((n) => !t.children.has(n.id)).map((n) => n.id); };
const orphans = {};
st.domains.delete('work');                       // work unchecked: hub:work gone, j1 is still an open head
orphans.filtered = inTree();
st.domains.add('work');
S.openHood(st, {id: 'z', domain: null, label: 'z'}); S.nextPage(st, '*|z', page('z', [], 'core'));   // orphan, nothing links to it
orphans.orphan = inTree();
const d = S.viewData(st); const t = T.buildTree(d.root, d.tree);
orphans.z = t.parent.get('z');
out(orphans);
""", S="state.js", T="tree.js")
    assert got["filtered"] == [] and got["orphan"] == []
    assert got["z"] in ("P", "hub:work", "hub:health")



def test_each_open_hub_carries_its_own_load_more():
    got = run_js(TREE_PROFILE + """
const st = prof();
const big = (domain, total) => { const p = part('P', ['a1', 'a2'], domain); return {...p, total}; };
S.nextPage(st, S.openHood(st, {id: 'P', domain: 'work', label: 'work'}), big('work', 5));
S.nextPage(st, S.openHood(st, {id: 'P', domain: 'health', label: 'health'}), big('health', 4));
const v = S.viewData(st); const by = (id) => v.nodes.find((n) => n.id === id);
out({work: [by('hub:work').more, by('hub:work').ownerKey], health: [by('hub:health').more, by('hub:health').ownerKey],
     persona: [by('P').more, by('P').ownerKey], hubOwner: by('hub:work').owner});
""", S="state.js")
    assert got["work"] == [3, "work|P"] and got["health"] == [2, "health|P"]
    assert got["persona"] == [0, "*|P"]


def test_more_badge_on_hub():
    got = run_js("out([G.moreBadge({kind: 'hub', more: 2, x: 0, y: 0}, 10, 1) !== null, G.moreBadge({kind: 'hub', more: 0, x: 0, y: 0}, 10, 1)])", G="graph.js")
    assert got == [True, None]



def test_chain_attaches_target():
    got = run_js(CLOSE_SETUP + """
const cn = (id, domain) => ({id, label: id, type: 'T', domain, source: [], props: {}, degree: 1});
const chain = {nodes: [head('P'), cn('c1', 'health'), cn('c2', 'health'), cn('tgt', 'health')],
               links: [lk('P', 'c1', 'health'), lk('c1', 'c2', 'health'), lk('c2', 'tgt', 'health')]};
S.openChain(st, chain);
S.openHood(st, {id: 'tgt', domain: null, label: 'tgt'}); S.nextPage(st, '*|tgt', page('tgt', ['leaf'], 'health'));
const {d, tree} = draw();
const L = S.layout(st);
out({missing: chain.nodes.filter((n) => !L.tree.children.has(n.id) && n.id !== 'P' && !L.tree.parent.has(n.id)).map((n) => n.id),
     laid: chain.nodes.every((n) => L.pos.has(n.id)),
     links: chain.links.map((l) => d.links.some((x) => x.source === l.source && x.target === l.target)),
     c1parent: L.tree.parent.get('c1'), orphanEdges: d.tree.filter((e) => e[1] === 'tgt')});
""", S="state.js", T="tree.js")
    assert got["missing"] == [] and got["laid"] is True and got["links"] == [True, True, True]
    assert got["c1parent"] == "hub:health" and got["orphanEdges"] == [["c2", "tgt"]]


def test_close_all_clears_chains():
    got = run_js(CLOSE_SETUP + """
const cn = (id) => ({id, label: id, type: 'T', domain: 'work', source: [], props: {}, degree: 1});
S.openChain(st, {nodes: [head('P'), cn('c1')], links: [lk('P', 'c1', 'work')]});
S.openChain(st, {nodes: [head('P'), cn('c9'), cn('k1')], links: [lk('P', 'c9', 'work'), lk('c9', 'k1', 'work')]});
const before = st.chains.size;
S.closeBranch(st, ['k1'], S.viewData(st).nodes);
const afterBranch = [...st.chains.keys()];
S.closeAll(st);
out({before, afterBranch, afterAll: st.chains.size});
""", S="state.js", T="tree.js")
    assert got == {"before": 2, "afterBranch": ["c1"], "afterAll": 0}


def test_chain_survives_target_page_containing_its_predecessor():
    got = run_js(CLOSE_SETUP + """
const cn = (id) => ({id, label: id, type: 'T', domain: 'health', source: [], props: {}, degree: 1});
S.openChain(st, {nodes: [head('P'), cn('c1'), cn('c2'), cn('tgt')],
                 links: [lk('P', 'c1', 'health'), lk('c1', 'c2', 'health'), lk('c2', 'tgt', 'health')]});
S.openHood(st, {id: 'tgt', domain: null, label: 'tgt'}); S.nextPage(st, '*|tgt', page('tgt', ['c2', 'leaf'], 'health'));   // target's own page lists c2
const {tree} = draw();
out({c1: tree.parent.get('c1'), c2: tree.parent.get('c2'), tgt: tree.parent.get('tgt'), leaf: tree.parent.get('leaf')});
""", S="state.js", T="tree.js")
    assert got == {"c1": "hub:health", "c2": "c1", "tgt": "c2", "leaf": "tgt"}


def test_filter_changes_clear_chains():
    got = run_js(CLOSE_SETUP + """
const cn = (id) => ({id, label: id, type: 'T', domain: 'work', source: [], props: {}, degree: 1});
S.openChain(st, {nodes: [head('P'), cn('c1')], links: [lk('P', 'c1', 'work')]});
const before = st.chains.size;
S.resetPages(st);
out({before, after: st.chains.size});
""", S="state.js")
    assert got == {"before": 1, "after": 0}


def test_chain_survives_open_type_group_on_target_page():
    got = run_js(CLOSE_SETUP + """
const cn = (id) => ({id, label: id, type: 'T', domain: 'health', source: [], props: {}, degree: 1});
S.openChain(st, {nodes: [head('P'), cn('c1'), cn('c2'), cn('tgt')],
                 links: [lk('P', 'c1', 'health'), lk('c1', 'c2', 'health'), lk('c2', 'tgt', 'health')]});
S.openHood(st, {id: 'tgt', domain: null, label: 'tgt'}); S.nextPage(st, '*|tgt', page('tgt', ['c2', 'a', 'b', 'd'], 'health'));
st.groups.set('group:tgt|T', true);
const {tree} = draw();
out({c1: tree.parent.get('c1'), c2: tree.parent.get('c2'), tgt: tree.parent.get('tgt')});
""", S="state.js", T="tree.js")
    assert got == {"c1": "hub:health", "c2": "c1", "tgt": "c2"}
