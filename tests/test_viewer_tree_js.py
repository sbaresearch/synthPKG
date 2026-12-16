"""Radial tree layout (viewer/static/tree.js): stable sectors, extra rings, placements."""
from tests.jsharness import run_js

FAN = "const fan = (p, n, pre) => Array.from({length: n}, (_, i) => [p, pre + i]);\n"


def test_build_tree_first_parent_wins_and_orphans_hang_from_root():
    got = run_js("""const t = T.buildTree('R', [['R','A'],['R','B'],['A','X'],['B','X'],['Q','Z'],['A','A']]);
out({p: Object.fromEntries(t.parent), kids: Object.fromEntries(t.children)})""", T="tree.js")
    assert got["p"] == {"A": "R", "B": "R", "X": "A", "Q": "R", "Z": "Q"}
    assert got["kids"]["R"] == ["A", "B", "Q"] and got["kids"]["B"] == [] and got["kids"]["A"] == ["X"]


def test_two_parents_first_wins():
    got = run_js("""const t = T.buildTree('R', [['R','A'],['R','B'],['B','X'],['A','X']]);
out({parent: t.parent.get('X'), ax: T.isTreeLink(t, {source: 'A', target: 'X'}),
     bx: T.isTreeLink(t, {source: {id: 'X'}, target: {id: 'B'}})})""", T="tree.js")
    assert got == {"parent": "B", "ax": False, "bx": True}


def test_layout_is_deterministic_and_children_farther_than_parent():
    got = run_js(FAN + """const e = [...fan('R', 9, 'h'), ...fan('h3', 12, 'c'), ...fan('c4', 5, 'g')];
const t = T.buildTree('R', e);
const a = T.baseLayout(t), b = T.baseLayout(t);
const rad = (id) => Math.hypot(a.get(id).x, a.get(id).y);
let outward = true;
for (const [c, p] of t.parent) if (!(rad(c) > rad(p))) outward = false;
out({same: JSON.stringify([...a]) === JSON.stringify([...b]), outward})""", T="tree.js")
    assert got["same"] is True and got["outward"] is True


def test_root_sectors_equal_and_disjoint():
    # Changed (fan fix): only the hubs under the root keep sectors; deeper nodes fan out locally and
    # have no sector, so the old "children nested in the parent's sector" check no longer applies.
    got = run_js(FAN + """const e = [['R','A'],['R','B'],['R','C'], ...fan('B', 3, 'b'), ...fan('C', 1, 'c')];
const t = T.buildTree('R', e), L = T.baseLayout(t), P = Math.PI, eps = 1e-9;
const s = ['A','B','C'].map((i) => L.get(i));
const disjoint = Math.abs(s[0].a0 + P) < eps && Math.abs(s[0].a1 - s[1].a0) < eps &&
  Math.abs(s[1].a1 - s[2].a0) < eps && Math.abs(s[2].a1 - P) < eps;
out({disjoint, widths: s.map((x) => Math.round((x.a1 - x.a0) / (2 * P / 3)))})""", T="tree.js")
    assert got["disjoint"] and got["widths"] == [1, 1, 1]


def test_opening_a_node_leaves_everything_outside_its_subtree_in_place():
    got = run_js(FAN + """const e0 = [...fan('R', 9, 'h'), ...fan('h2', 6, 'a'), ...fan('h5', 4, 'k')];
const e1 = [...e0, ...fan('k3', 40, 'n')];
const t0 = T.buildTree('R', e0), t1 = T.buildTree('R', e1);
const l0 = T.baseLayout(t0), l1 = T.baseLayout(t1), again = T.baseLayout(T.buildTree('R', e0));
const re = T.baseLayout(T.buildTree('R', [...e0, ...fan('k3', 40, 'n')]));
out({outsideUnchanged: [...l0.keys()].every((id) => JSON.stringify(l0.get(id)) === JSON.stringify(l1.get(id))),
     collapseRestores: JSON.stringify([...l0]) === JSON.stringify([...again]),
     reopenSame: JSON.stringify([...l1]) === JSON.stringify([...re])})""", T="tree.js")
    assert got == {"outsideUnchanged": True, "collapseRestores": True, "reopenSame": True}


def test_fanout_300_stays_close_to_parent():
    # Replaces the old global-radius test: children are spaced from THEIR parent, never pushed out by
    # the sector width. 300 children stay within 500 px of the parent.
    got = run_js(FAN + MIN_DIST_JS + """const hubs = fan('R', 9, 'h'), leaves = fan('h4', 300, 'l');
const base = T.baseLayout(T.buildTree('R', hubs));
const t = T.buildTree('R', [...hubs, ...leaves]), L = T.baseLayout(t);
const h = L.get('h4');
const ls = [...L.keys()].filter((i) => i.startsWith('l'));
const d = ls.map((i) => Math.hypot(L.get(i).x - h.x, L.get(i).y - h.y));
const sib = new Map(ls.map((i) => [i, L.get(i)]));
out({maxD: Math.max(...d), minD: Math.min(...d), sibMin: minDist(sib),
     hubsUnmoved: [...base.keys()].every((i) => JSON.stringify(base.get(i)) === JSON.stringify(L.get(i)))})""", T="tree.js")
    assert got["maxD"] <= 500 and got["minD"] >= 140 - 1e-9
    assert got["sibMin"] >= 30 and got["hubsUnmoved"]


def test_every_child_within_step_plus_rows_of_parent():
    got = run_js(FAN + """const e = [...fan('R', 5, 'h'), ...fan('h1', 50, 'a'), ...fan('a7', 120, 'b'), ...fan('b3', 3, 'c')];
const t = T.buildTree('R', e), L = T.baseLayout(t);
let bad = 0;
for (const [c, p] of t.parent) {
  if (p === 'R') continue;
  const { rows } = T.fanRows(t.children.get(p).length);
  const bound = T.STEP + (rows.length - 1) * T.ROW_GAP;
  const d = Math.hypot(L.get(c).x - L.get(p).x, L.get(c).y - L.get(p).y);
  if (d > bound + 1e-9 || d < T.STEP - 1e-9) bad++;
}
out({bad})""", T="tree.js")
    assert got["bad"] == 0


def test_local_fan_points_away_from_the_grandparent():
    got = run_js(FAN + """const t = T.buildTree('R', [...fan('R', 4, 'h'), ...fan('h1', 3, 'c')]), L = T.baseLayout(t);
const h = L.get('h1'), a = Math.atan2(h.y, h.x);
let sx = 0, sy = 0;
for (const c of ['c0','c1','c2']) { sx += L.get(c).x - h.x; sy += L.get(c).y - h.y; }
let err = Math.atan2(sy, sx) - a; err = Math.atan2(Math.sin(err), Math.cos(err));
out({err})""", T="tree.js")
    assert abs(got["err"]) < 1e-9


def test_positions_without_placements_equal_base_layout():
    got = run_js(FAN + """const t = T.buildTree('R', [...fan('R', 5, 'h'), ...fan('h1', 7, 'c')]);
const b = T.baseLayout(t), p = T.positions(t, new Map());
out({equal: [...b.keys()].every((i) => Math.abs(b.get(i).x - p.get(i).x) < 1e-9 && Math.abs(b.get(i).y - p.get(i).y) < 1e-9)})""", T="tree.js")
    assert got["equal"] is True


def test_placement_carries_subtree_rigidly():
    got = run_js(FAN + """const t = T.buildTree('R', [...fan('R', 4, 'h'), ...fan('h1', 3, 'c')]);
const b = T.baseLayout(t);
const pl = new Map([['h1', {x: 500, y: -200, rot: Math.PI / 2}]]);
const p = T.positions(t, pl);
const d0 = Math.hypot(b.get('c0').x - b.get('h1').x, b.get('c0').y - b.get('h1').y);
const d1 = Math.hypot(p.get('c0').x - p.get('h1').x, p.get('c0').y - p.get('h1').y);
out({at: [p.get('h1').x, p.get('h1').y], rigid: Math.abs(d0 - d1) < 1e-9,
     rot: T.worldRotation(t, pl, 'c0'), other: p.get('h0').x === b.get('h0').x})""", T="tree.js")
    assert got["at"] == [500, -200] and got["rigid"] and got["other"]
    assert abs(got["rot"] - 1.5707963267948966) < 1e-12


def test_prune_drops_placements_outside_tree():
    got = run_js("""const t = T.buildTree('R', [['R','A']]);
const pl = new Map([['A', {x: 1, y: 2, rot: 0}], ['gone', {x: 3, y: 4, rot: 0}]]);
const q = T.prune(pl, t);
out({kept: [...q.keys()], inputSize: pl.size})""", T="tree.js")
    assert got == {"kept": ["A"], "inputSize": 2}


def test_subtree_preorder():
    got = run_js("""const t = T.buildTree('R', [['R','A'],['R','B'],['A','X'],['A','Y'],['Y','Y1']]);
out({sub: T.subtree(t, 'A'), missing: T.subtree(t, 'nope')})""", T="tree.js")
    assert got == {"sub": ["A", "X", "Y", "Y1"], "missing": []}


MIN_DIST_JS = """const minDist = (L) => {
  const pts = [...L.values()];
  let m = Infinity;
  for (let i = 0; i < pts.length; i++) for (let j = i + 1; j < pts.length; j++)
    m = Math.min(m, Math.hypot(pts[i].x - pts[j].x, pts[i].y - pts[j].y));
  return m;
};\n"""


SIB_JS = MIN_DIST_JS + """const sibMin = (t, L) => {   // closest pair among siblings of one parent
  let m = Infinity;
  for (const kids of t.children.values()) m = Math.min(m, minDist(new Map(kids.map((k) => [k, L.get(k)]))));
  return m;
};\n"""


def test_siblings_keep_spacing_next_to_expanded_hub():
    # Changed (fan fix): local fans may overlap a neighbouring branch (distance to the parent wins),
    # so only the sibling guarantee is asserted instead of the old global one.
    got = run_js(FAN + SIB_JS + """const e = [...fan('R', 6, 'h'), ...fan('h1', 100, 'a'), ...fan('h2', 100, 'b')];
const t = T.buildTree('R', e);
out({d: sibMin(t, T.baseLayout(t)), min: T.MIN_SPACING})""", T="tree.js")
    assert got["d"] >= got["min"]


def test_random_trees_keep_sibling_spacing():                   # seeded fuzz, siblings only (see above)
    got = run_js(SIB_JS + """let seed = 12345;
const rnd = () => (seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296;
let worst = Infinity;
for (let n = 0; n < 50; n++) {
  const edges = [], ids = ['R'];
  const total = 20 + Math.floor(rnd() * 180);
  for (let i = 0; i < total; i++) {
    const p = rnd() < 0.3 ? ids[Math.floor(rnd() * Math.min(ids.length, 5))] : ids[Math.floor(rnd() * ids.length)];
    const c = 'n' + n + '_' + i;
    edges.push([p, c]); ids.push(c);
  }
  const t = T.buildTree('R', edges);
  worst = Math.min(worst, sibMin(t, T.baseLayout(t)));
}
out({worst, min: T.MIN_SPACING})""", T="tree.js")
    assert got["worst"] >= got["min"]


def test_wide_root_seam_keeps_spacing():                        # the root sector wraps
    got = run_js(FAN + MIN_DIST_JS + """out({d: minDist(T.baseLayout(T.buildTree('R', fan('R', 275, 'n')))), min: T.MIN_SPACING})""",
                 T="tree.js")
    assert got["d"] >= got["min"]


def test_deep_fanout_stays_compact_and_spaced():
    # 6 hubs x 30 kids x 10 grandkids. Changed (fan fix): the old test bounded the global radius at
    # 2200 px because sectors narrowed; now the guarantee is distance from the parent: every kid of a
    # hub is within its fan rows, every grandkid within 200 px (one row of 10), siblings >= MIN_SPACING.
    got = run_js(FAN + SIB_JS + """const e = [];
for (let h = 0; h < 6; h++) {
  e.push(['R', 'h' + h]);
  for (let k = 0; k < 30; k++) { e.push(['h' + h, `k${h}_${k}`]); for (let g = 0; g < 10; g++) e.push([`k${h}_${k}`, `g${h}_${k}_${g}`]); }
}
const t = T.buildTree('R', e), L = T.baseLayout(t);
let maxFromParent = 0;
for (const [c, p] of t.parent) if (p !== 'R') maxFromParent = Math.max(maxFromParent, Math.hypot(L.get(c).x - L.get(p).x, L.get(c).y - L.get(p).y));
out({d: sibMin(t, L), min: T.MIN_SPACING, maxFromParent})""", T="tree.js")
    assert got["d"] >= got["min"] and got["maxFromParent"] <= 300


DRAG_TREE = FAN + "const mk = () => T.buildTree('R', [['R','A'],['R','B'],['A','X'],['A','Y']]);\n"


def test_follow_drag_moves_whole_subtree_by_same_offset():
    got = run_js(DRAG_TREE + """const t = mk(), start = T.positions(t, new Map());
const a = start.get('A');
const m = T.followDrag(t, start, 'A', a.x + 50, a.y - 20);
const ids = [...m.keys()];
out({ids, deltas: ids.map((i) => [Math.round(m.get(i).x - start.get(i).x), Math.round(m.get(i).y - start.get(i).y)])})""", T="tree.js")
    assert got == {"ids": ["A", "X", "Y"], "deltas": [[50, -20]] * 3}


def test_drop_branch_is_pure_translation():
    got = run_js(DRAG_TREE + """const t = mk(), p0 = T.positions(t, new Map());
const near = (a, b) => Math.abs(a - b) < 1e-9;
let pl = T.drop(t, new Map(), 'A', 50, -20);
const p1 = T.positions(t, pl), a = pl.get('A');
const moved = ['A','X','Y'].every((i) => near(p1.get(i).x, p0.get(i).x + 50) && near(p1.get(i).y, p0.get(i).y - 20));
const bStill = near(p1.get('B').x, p0.get('B').x) && near(p1.get('B').y, p0.get('B').y);
pl = T.drop(t, pl, 'X', 10, 10);
const px = T.positions(t, pl);
pl = T.drop(t, pl, 'A', 5, 5);
const p2 = T.positions(t, pl);
out({rot: a.rot, anchor: near(a.x, p0.get('A').x + 50) && near(a.y, p0.get('A').y - 20), moved, bStill,
     xFollows: near(p2.get('X').x, px.get('X').x + 5) && near(p2.get('X').y, px.get('X').y + 5)})""", T="tree.js")
    assert got["rot"] == 0 and got["anchor"] and got["moved"] and got["bStill"] and got["xFollows"]


def test_drop_leaf_then_expand_points_away_from_parent():
    got = run_js(DRAG_TREE + """const t = mk(), pl = T.drop(t, new Map(), 'B', -300, 400);
const t2 = T.buildTree('R', [['R','A'],['R','B'],['A','X'],['A','Y'], ...fan('B', 3, 'c')]);
const pos = T.positions(t2, pl), b = pos.get('B'), r = pos.get('R');
let sx = 0, sy = 0;
for (const c of ['c0','c1','c2']) { sx += pos.get(c).x - b.x; sy += pos.get(c).y - b.y; }
let err = Math.atan2(sy, sx) - Math.atan2(b.y - r.y, b.x - r.x);
err = Math.atan2(Math.sin(err), Math.cos(err));
out({err})""", T="tree.js")
    assert abs(got["err"]) < 1e-6


def test_drop_root_translates_everything():
    got = run_js(DRAG_TREE + """const t = mk(), p0 = T.positions(t, new Map());
const pl = T.drop(t, new Map(), 'R', 100, 100), p1 = T.positions(t, pl);
out({allMoved: [...p0.keys()].every((i) => Math.abs(p1.get(i).x - p0.get(i).x - 100) < 1e-9 && Math.abs(p1.get(i).y - p0.get(i).y - 100) < 1e-9),
     rot: pl.get('R').rot, nan: [...p1.values()].some((v) => Number.isNaN(v.x) || Number.isNaN(v.y))})""", T="tree.js")
    assert got == {"allMoved": True, "rot": 0, "nan": False}


def test_later_expansion_does_not_move_placed_branch():
    got = run_js(DRAG_TREE + """const t = mk(), pl = T.drop(t, new Map(), 'A', 80, 0), p1 = T.positions(t, pl);
const t2 = T.buildTree('R', [['R','A'],['R','B'],['A','X'],['A','Y'], ...fan('B', 20, 'b')]);
const p2 = T.positions(t2, pl);
out({unchanged: ['A','X','Y'].every((i) => Math.abs(p1.get(i).x - p2.get(i).x) < 1e-9 && Math.abs(p1.get(i).y - p2.get(i).y) < 1e-9)})""", T="tree.js")
    assert got["unchanged"] is True


OV = "const P = (o) => new Map(Object.entries(o).map(([k, [x, y]]) => [k, {x, y}])); const r15 = () => 15;\n"


def test_overlaps_separated():
    got = run_js(OV + """const o = T.resolveOverlaps(P({a: [0, 0], b: [5, 0], c: [10, 0]}), r15, new Set());
const ids = [...o.keys()]; const d = [];
for (let i = 0; i < ids.length; i++) for (let j = i + 1; j < ids.length; j++) d.push(Math.hypot(o.get(ids[i]).x - o.get(ids[j]).x, o.get(ids[i]).y - o.get(ids[j]).y));
out(d)""", T="tree.js")
    assert all(x >= 30 + 6 - 0.5 for x in got)


def test_overlaps_fixed_stay():
    got = run_js(OV + """const o = T.resolveOverlaps(P({R: [0, 0], a: [1, 0]}), r15, new Set(['R']));
out({R: o.get('R'), a: o.get('a')})""", T="tree.js")
    assert got["R"] == {"x": 0, "y": 0} and abs(got["a"]["x"]) >= 36 - 0.5


def test_overlaps_coincident_no_nan():
    got = run_js(OV + """const o = T.resolveOverlaps(P({a: [0, 0], b: [0, 0]}), r15, new Set());
const a = o.get('a'), b = o.get('b'); out([a.x, a.y, b.x, b.y, Math.hypot(a.x - b.x, a.y - b.y)])""", T="tree.js")
    assert all(abs(v) < 1e6 for v in got) and got[4] >= 35.5


def test_overlaps_deterministic():
    got = run_js(OV + """const i = () => P({a: [0, 0], b: [5, 0], c: [10, 3], d: [7, 7]});
out(JSON.stringify([...T.resolveOverlaps(i(), r15, new Set())]) === JSON.stringify([...T.resolveOverlaps(i(), r15, new Set())]))""", T="tree.js")
    assert got is True


def test_overlaps_no_change_when_clear_and_input_not_mutated():
    got = run_js(OV + """const i = P({a: [0, 0], b: [100, 0], c: [0, 100]}); const before = JSON.stringify([...i]);
const o = T.resolveOverlaps(i, r15, new Set());
out({same: JSON.stringify([...o]) === before, untouched: JSON.stringify([...i]) === before})""", T="tree.js")
    assert got == {"same": True, "untouched": True}
