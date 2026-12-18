// Browser port of viewer/detail.py (DetailView.focus / path_to) over the graph.json written by viewer/static_graph.py.
// Mirrors the Python line by line so ordering (and therefore pagination) is identical.
export const FOCUS_LIMIT = 50;
export const MAX_FOCUS_LIMIT = 200;
export const PATH_MAX_DEPTH = 6;

// Python compares str by code point; JS `<` compares UTF-16 units, which differs for astral characters.
function cmp(a, b) {
  if (a === b) return 0;
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const x = a.charCodeAt(i), y = b.charCodeAt(i);
    if (x === y) continue;
    const xs = x >= 0xd800 && x <= 0xdfff, ys = y >= 0xd800 && y <= 0xdfff;
    if (xs !== ys) return xs ? 1 : -1;   // a surrogate (code point > 0xFFFF) sorts after any BMP unit
    return x < y ? -1 : 1;
  }
  return a.length < b.length ? -1 : 1;
}

const local = (iri) => iri.replace(/[/#]+$/, '').split('/').pop().split('#').pop();

const indexes = new WeakMap();
function indexOf(graph) {
  let idx = indexes.get(graph);
  if (!idx) {
    idx = new Map(graph.nodes.map((n, i) => [n[0], i]));
    indexes.set(graph, idx);
  }
  return idx;
}

const [IRI, LABEL, MASK, PID, DOMAIN, PERS, CLASSES, LL, OUT, INC] = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9];

// Source indexes in the order given (the client's order for /focus, SOURCES order for /path).
const srcIndexes = (graph, sources) => sources.map((s) => {
  const i = graph.sources.indexOf(s);
  if (i < 0) throw new Error(`unknown source: ${s}`);
  return i;
});

function relations(graph, i, srcs, wanted) {
  const node = graph.nodes[i];
  const rels = new Map();
  const props = {};
  const setdefault = (k, v) => { if (!(k in props)) props[k] = v; };
  const add = (p, o, incoming, dom, src) => {
    const key = `${p}|${o}|${incoming}`;
    let rec = rels.get(key);
    if (!rec) {
      rec = { p, o, incoming, domain: graph.domains[dom], sources: [] };
      rels.set(key, rec);
    }
    const name = graph.sources[src];
    if (!rec.sources.includes(name)) rec.sources.push(name);
  };
  const inlineCoordinates = (geo) => {
    const found = {};
    for (const s of srcs) {
      const ll = graph.nodes[geo][LL] && graph.nodes[geo][LL][s];
      if (!ll) continue;
      if (ll[0] !== null && !('latitude' in found)) found.latitude = ll[0];
      if (ll[1] !== null && !('longitude' in found)) found.longitude = ll[1];
    }
    if (!('latitude' in found && 'longitude' in found)) return false;
    Object.assign(props, found);
    return true;
  };
  for (const s of srcs) {
    for (const item of node[OUT][s]) {
      if (item.length === 2) { setdefault(item[0], item[1]); continue; }
      const [p, o, dom] = item;
      if (p === graph.geoPred && inlineCoordinates(o)) continue;
      if (wanted !== null && graph.domains[dom] !== wanted) continue;
      add(p, o, false, dom, s);
    }
    for (const [p, o, dom] of node[INC][s]) {
      if (wanted !== null && graph.domains[dom] !== wanted) continue;
      add(p, o, true, dom, s);
    }
  }
  return { rels, props };
}

function typeOf(graph, i, srcs) {
  const node = graph.nodes[i];
  let best = null;
  for (const s of srcs) {
    if (node[PERS] & (1 << s)) return 'Persona';
    for (const c of node[CLASSES][s]) {
      const name = graph.classes[c];
      if (best === null || cmp(name, best) < 0) best = name;
    }
  }
  return best;
}

function nodeRecord(graph, i, srcs, domain, wanted, relInfo) {
  const node = graph.nodes[i];
  const { rels, props } = relInfo || relations(graph, i, srcs, wanted);
  return {
    id: node[IRI], kind: 'node', label: node[LABEL], type: typeOf(graph, i, srcs), domain,
    source: srcs.filter((s) => node[MASK] & (1 << s)).map((s) => graph.sources[s]),
    props, degree: rels.size,
  };
}

const link = (graph, parent, rel) => {
  const other = graph.nodes[rel.o][IRI];
  const [source, target] = rel.incoming ? [other, parent] : [parent, other];
  return { source, target, predicate: graph.predLocal[rel.p], domain: rel.domain, source_graph: [...rel.sources], count: 1 };
};

// Placeholder for an IRI the export does not hold: no relations, no label, no source.
function unknownNode(node) {
  return { id: node, kind: 'node', label: local(node), type: null, domain: 'unknown', source: [], props: {}, degree: 0 };
}

export function focus(graph, { node, domain = null, sources, offset = 0, limit = FOCUS_LIMIT }) {
  limit = Math.max(1, Math.min(limit, MAX_FOCUS_LIMIT));
  const srcs = srcIndexes(graph, sources);
  const i = indexOf(graph).get(node);
  if (i === undefined) return { node: unknownNode(node), nodes: [], links: [], total: 0, offset, limit };
  const relInfo = relations(graph, i, srcs, domain);
  const ordered = [...relInfo.rels.values()].sort((a, b) =>
    cmp(graph.predLocal[a.p], graph.predLocal[b.p]) ||
    cmp(graph.nodes[a.o][LABEL], graph.nodes[b.o][LABEL]) ||
    cmp(graph.nodes[a.o][IRI], graph.nodes[b.o][IRI]));
  const page = ordered.slice(offset, offset + limit);
  const pid = graph.nodes[i][PID];
  const head = nodeRecord(graph, i, srcs, graph.domains[graph.nodes[i][DOMAIN]], domain, relInfo);
  if (pid) Object.assign(head, { type: 'Persona', persona: pid });
  return {
    node: head,
    nodes: page.map((r) => nodeRecord(graph, r.o, srcs, r.domain, domain)),
    links: page.map((r) => link(graph, node, r)),
    total: ordered.length, offset, limit,
  };
}

export function pathTo(graph, node, sources, maxDepth = PATH_MAX_DEPTH) {
  const srcs = srcIndexes(graph, graph.sources.filter((s) => sources.includes(s)));
  const start = graph.root;
  const goal = indexOf(graph).get(node);
  const prev = new Map([[start, null]]);
  let frontier = [start];
  for (let d = 0; d < maxDepth; d++) {
    if (goal !== undefined && prev.has(goal)) break;
    const next = [];
    for (const n of frontier) {
      const { rels } = relations(graph, n, srcs, null);
      const sorted = [...rels.values()].sort((a, b) => cmp(graph.nodes[a.o][IRI], graph.nodes[b.o][IRI]));
      for (const rel of sorted) {
        if (!prev.has(rel.o)) { prev.set(rel.o, [n, rel]); next.push(rel.o); }
      }
    }
    frontier = next;
  }
  if (goal === undefined || !prev.has(goal)) return { nodes: [], links: [] };
  const chain = [];
  for (let cur = goal; ;) {
    const step = prev.get(cur);
    chain.push([cur, step ? step[1] : null]);
    if (!step) break;
    cur = step[0];
  }
  chain.reverse();
  const nodes = [], links = [];
  chain.forEach(([n, rel], k) => {
    if (rel === null) {
      nodes.push(Object.assign(nodeRecord(graph, n, srcs, 'core', null), { type: 'Persona', persona: graph.persona }));
    } else {
      nodes.push(nodeRecord(graph, n, srcs, rel.domain, null));
      links.push(link(graph, graph.nodes[chain[k - 1][0]][IRI], rel));
    }
  });
  return { nodes, links };
}
