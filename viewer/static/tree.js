// Pure tree layout: hubs split 360 degrees at the root, every other node fans its children out locally.
export const LEVEL = 140;
export const RING_GAP = 40;
export const MIN_ARC = 40;
export const MIN_SPACING = 30; // guaranteed distance between siblings of the base layout

const idOf = (e) => (e && typeof e === "object" ? e.id : e);

export function buildTree(rootId, edges) {
  const parent = new Map();
  const children = new Map([[rootId, []]]);
  const add = (p, c) => { parent.set(c, p); children.get(p).push(c); children.set(c, []); };
  const sweep = () => {
    let added = false;
    for (const [p, c] of edges) {
      if (c !== p && children.has(p) && !children.has(c)) { add(p, c); added = true; }
    }
    return added;
  };
  for (;;) {
    while (sweep());
    const orphan = edges.find(([p, c]) => c !== p && !children.has(p) && !children.has(c));
    if (!orphan) break;
    add(rootId, orphan[0]);
  }
  return { root: rootId, parent, children };
}

export function subtree(tree, id) {
  if (!tree.children.has(id)) return [];
  const out = [];
  const walk = (v) => { out.push(v); for (const c of tree.children.get(v)) walk(c); };
  walk(id);
  return out;
}

// A non-root node's children fan out around the outward direction at a fixed step from THEIR PARENT,
// so distance to the parent never grows with the size of the tree. Big fan-outs add rows close behind.
export const STEP = LEVEL; // first-row distance parent -> child
export const ROW_GAP = 32; // distance between rows of one fan (>= MIN_SPACING)
export const PITCH = 32; // arc distance between neighbours of one row (>= MIN_SPACING)
export const FAN_MAX = Math.PI; // widest fan; more children go to extra rows instead

// Rows of a fan: [{radius, count}], filled from the nearest row outwards. fan = total angle used.
export function fanRows(k) {
  const fan = Math.min(FAN_MAX, ((k - 1) * PITCH) / STEP);
  const rows = [];
  for (let left = k, j = 0; left > 0; j++) {
    const radius = STEP + j * ROW_GAP;
    const count = Math.min(left, Math.floor(fan / (PITCH / radius)) + 1);
    rows.push({ radius, count });
    left -= count;
  }
  return { fan, rows };
}

export function baseLayout(tree) {
  const base = new Map([[tree.root, { x: 0, y: 0, angle: 0, a0: -Math.PI, a1: Math.PI }]]);
  // Root: the hubs split 360 degrees once (sectors a0..a1), on m staggered rings when crowded.
  // Everywhere else: local fan (see fanRows) around the node's own direction from its parent. A node's
  // children depend only on that node's position and direction, i.e. on its ancestors and its own kids.
  const fanOut = (v) => {
    const kids = tree.children.get(v);
    const { x, y, angle } = base.get(v);
    const { rows } = fanRows(kids.length);
    let i = 0;
    for (const { radius, count } of rows) {
      const pitch = PITCH / radius;
      for (let n = 0; n < count; n++, i++) {
        const a = angle + (n - (count - 1) / 2) * pitch;
        const c = kids[i];
        base.set(c, { x: x + radius * Math.cos(a), y: y + radius * Math.sin(a), angle: a });
        fanOut(c);
      }
    }
  };
  const kids = tree.children.get(tree.root);
  const k = kids.length;
  if (!k) return base;
  const R = LEVEL;
  let s = (2 * Math.PI) / k;
  let m = Math.max(1, Math.ceil(MIN_ARC / (s * R)));
  for (;;) {
    // The root sector wraps around, so pad the slot count to a multiple of the ring count: the last
    // kids then never share a ring with the first ones across the seam.
    const slots = Math.ceil(k / m) * m;
    s = (2 * Math.PI) / slots;
    const m2 = Math.max(1, Math.ceil(MIN_ARC / (s * R)));
    if (m2 <= m) break;
    m = m2;
  }
  m = Math.min(m, k);
  kids.forEach((c, i) => {
    const lo = -Math.PI + i * s;
    const mid = lo + s / 2;
    const rc = R + (i % m) * RING_GAP;
    base.set(c, { x: rc * Math.cos(mid), y: rc * Math.sin(mid), angle: mid, a0: lo, a1: lo + s });
    fanOut(c);
  });
  return base;
}

// Rigid transform per node: T(p) = o + Rot(th)(p - b); placed nodes start a new transform.
function transforms(tree, placements) {
  const base = baseLayout(tree);
  const tf = new Map();
  const walk = (v, up) => {
    const pl = placements.get(v);
    const b = base.get(v);
    const cur = pl ? { ox: pl.x, oy: pl.y, bx: b.x, by: b.y, th: up.th + (pl.rot || 0) } : up;
    tf.set(v, cur);
    for (const c of tree.children.get(v)) walk(c, cur);
  };
  walk(tree.root, { ox: 0, oy: 0, bx: 0, by: 0, th: 0 });
  return { base, tf };
}

export function positions(tree, placements) {
  const { base, tf } = transforms(tree, placements);
  const out = new Map();
  for (const [v, b] of base) {
    const t = tf.get(v);
    const dx = b.x - t.bx;
    const dy = b.y - t.by;
    const c = Math.cos(t.th);
    const s = Math.sin(t.th);
    out.set(v, { x: t.ox + c * dx - s * dy, y: t.oy + s * dx + c * dy });
  }
  return out;
}

export function worldRotation(tree, placements, id) {
  return transforms(tree, placements).tf.get(id)?.th ?? 0;
}

export function prune(placements, tree) {
  return new Map([...placements].filter(([id]) => tree.children.has(id)));
}

export function isTreeLink(tree, l) {
  const a = idOf(l.source);
  const b = idOf(l.target);
  return tree.parent.get(a) === b || tree.parent.get(b) === a;
}

// Live drag: every node of id's branch moves by the same offset as the dragged node.
export function followDrag(tree, start, id, x, y) {
  const dx = x - start.get(id).x;
  const dy = y - start.get(id).y;
  return new Map(subtree(tree, id).map((v) => [v, { x: start.get(v).x + dx, y: start.get(v).y + dy }]));
}

// Drop: the branch moves by (dx, dy). A dropped leaf also turns so its future children point away from its parent (D8).
export function drop(tree, placements, id, dx, dy) {
  const cur = positions(tree, placements);
  const out = new Map(placements);
  for (const d of subtree(tree, id)) {
    const pl = placements.get(d);
    if (d !== id && pl) out.set(d, { ...pl, x: pl.x + dx, y: pl.y + dy });
  }
  const x = cur.get(id).x + dx;
  const y = cur.get(id).y + dy;
  let rot = placements.get(id)?.rot ?? 0;
  const par = tree.parent.get(id);
  if (par !== undefined && tree.children.get(id).length === 0) {
    const p = cur.get(par);
    rot = Math.atan2(y - p.y, x - p.x) - baseLayout(tree).get(id).angle - worldRotation(tree, placements, par);
  }
  out.set(id, { x, y, rot });
  return out;
}

export function radiusOf(n) {
  if (n.kind === "hub") return 18;
  return n.type === "Persona" ? 22 : 15;
}

// Push overlapping nodes apart along their centre line. Fixed nodes never move; returns a new Map.
export function resolveOverlaps(pos, radius, fixed, pad = 6, iters = 30) {
  const ids = [...pos.keys()].sort();
  const p = new Map(ids.map((id) => [id, { ...pos.get(id) }]));
  const n = ids.length;
  for (let it = 0; it < iters; it++) {
    let moved = false;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const fa = fixed.has(ids[i]);
        const fb = fixed.has(ids[j]);
        if (fa && fb) continue;
        const a = p.get(ids[i]);
        const b = p.get(ids[j]);
        const min = radius(ids[i]) + radius(ids[j]) + pad;
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let d = Math.hypot(dx, dy);
        if (d >= min) continue;
        if (d === 0) { const th = (2 * Math.PI * i) / n; dx = Math.cos(th); dy = Math.sin(th); d = 1; }
        const push = min - d;
        const ux = dx / d;
        const uy = dy / d;
        const wa = fa ? 0 : fb ? 1 : 0.5;
        const wb = fb ? 0 : fa ? 1 : 0.5;
        a.x -= ux * push * wa; a.y -= uy * push * wa;
        b.x += ux * push * wb; b.y += uy * push * wb;
        moved = true;
      }
    }
    if (!moved) break;
  }
  return p;
}
