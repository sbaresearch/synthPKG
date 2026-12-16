import { buildTree, positions, resolveOverlaps, radiusOf } from "./tree.js";
/* Pure exploration state: no DOM, no fetch. Transitions mutate the state object and return it. */
export const hoodKey = (id, domain) => `${domain || "*"}|${id}`;
/* sub-views of the Analysis tab, in selector order */
export const ANALYSIS_VIEWS = ["sensors", "rhythm", "finance", "social", "exposure", "preferences"];

export function createState(sources, domains) {
  return { persona: null, profile: null, hoods: new Map(), hubRelations: new Map(), groups: new Map(), placements: new Map(), chains: new Map(),
           sources: new Set(sources), domains: new Set(domains), view: "graph", analysisView: ANALYSIS_VIEWS[0] };
}

function ensureHood(st, entry) {
  const key = hoodKey(entry.id, entry.domain);
  if (!st.hoods.has(key)) {
    st.hoods.set(key, { key, id: entry.id, domain: entry.domain || null, kind: entry.kind || "focus", head: null,
                        nodes: new Map(), links: new Map(), total: 0, offset: 0, loaded: false });
    if (entry.kind === "hubs" && st.profile) nextPage(st, key, hubPage(st.profile));   // hubs come from /profile, not /focus
  }
  return st.hoods.get(key);
}

const resetExploration = (st) => { st.hoods = new Map(); st.hubRelations = new Map(); st.groups = new Map(); st.placements = new Map(); st.chains = new Map(); };
/* a new persona: no expansion yet except the neighbourhood for `entry` */
export function openPersona(st, persona, entry) {
  st.persona = persona; resetExploration(st);
  openHood(st, entry);
  return st;
}
/* no persona: an empty drawing, as before the first pick */
export function clearPersona(st) {
  st.persona = null; st.profile = null; resetExploration(st);
  return st;
}
/* remember the path persona -> ... -> target (a /path result with 2+ nodes) so viewData draws it as ordinary links */
export function openChain(st, chain) {
  if (chain && chain.nodes.length >= 2) st.chains.set(chain.nodes[chain.nodes.length - 1].id, chain);
  return st;
}
/* add the neighbourhood of `entry` in place (no-op when already open); returns its key */
export function openHood(st, entry) { return ensureHood(st, entry).key; }
/* drop the neighbourhoods `keys` (never the persona's own "hubs" one) and close the groups `groupIds` */
export function collapse(st, keys, groupIds = []) {
  for (const k of keys) if (st.hoods.get(k)?.kind !== "hubs") st.hoods.delete(k);
  for (const g of groupIds) st.groups.delete(g);
  return st;
}
/* what closing a branch must drop: the hood keys owned by the drawn nodes among `ids` (a subtree) and its group ids */
export function branchKeys(ids, nodes) {
  const set = new Set(ids), keys = [];
  for (const n of nodes) if (set.has(n.id) && n.owner && n.kind !== "hub") keys.push(n.ownerKey);
  return { keys, groups: ids.filter((id) => String(id).startsWith("group:")) };
}
/* a circle is open when it owns a loaded neighbourhood, is an open group, or is a hub whose domain hood exists */
export function isOpen(st, n) {
  if (n.kind === "group") return !!n.open;
  if (n.kind === "hub") return st.hoods.has(hoodKey(st.profile.iri, n.domain));
  return !!n.owner;
}
/* Close branch applies to any open circle except the persona root */
export const canCloseBranch = (st, n, rootId) => !!n && n.id !== rootId && isOpen(st, n);
/* close one branch: its subtree ids (drawn nodes) lose their neighbourhoods and open groups; `hubKey` adds a hub's own hood */
export function closeBranch(st, ids, nodes, hubKey = null) {
  const { keys, groups } = branchKeys(ids, nodes);
  if (hubKey) keys.push(hubKey);
  for (const id of ids) if (!String(id).startsWith(HUB_PREFIX)) st.placements.delete(id);   // placements die only with their node's branch
  for (const id of ids) st.chains.delete(id);   // a chain lives as long as its target's branch
  return collapse(st, keys, groups);
}
/* close everything back to the persona and its domain hubs (the persona's "hubs" hood is the one kept) */
export function closeAll(st) {
  for (const id of [...st.placements.keys()]) if (!String(id).startsWith(HUB_PREFIX)) st.placements.delete(id);
  st.chains.clear();
  return collapse(st, [...st.hoods.keys()], [...st.groups.keys()]);
}
/* next /focus request for a neighbourhood, or null when every page is in */
export function pageRequest(st, key) {
  const h = st.hoods.get(key);
  if (!h || (h.loaded && h.offset >= h.total)) return null;
  return { node: h.id, domain: h.domain, offset: h.offset };
}
/* merge one /focus page; a page for a dropped neighbourhood or at a stale offset is ignored */
export function nextPage(st, key, part) {
  const h = st.hoods.get(key);
  if (!h || part.offset !== h.offset) return st;
  h.head = part.node; h.total = part.total; h.loaded = true;
  if (h.kind !== "hubs" && h.domain && st.profile && h.id === st.profile.iri) st.hubRelations.set(h.domain, part.total);   // hub caption
  for (const n of part.nodes) if (!h.nodes.has(n.id)) h.nodes.set(n.id, n);
  for (const l of part.links) h.links.set(`${l.source}|${l.predicate}|${l.target}`, l);
  h.offset = part.offset + part.links.length;
  return st;
}
/* sources changed: every neighbourhood reloads from its first page */
export function resetPages(st) {
  st.chains.clear();   // a chain is a path found under the old source filter
  st.hubRelations = new Map();
  for (const h of st.hoods.values()) {
    if (h.kind === "hubs") continue;
    Object.assign(h, { head: null, nodes: new Map(), links: new Map(), total: 0, offset: 0, loaded: false });
  }
  return st;
}
/* what the map draws: links of the selected domains, their targets, every neighbourhood head, and the tree edges
   (parent -> child, first opener wins) that the radial layout follows */
export function viewData(st) {
  const nodes = new Map(), links = new Map(), tree = [];
  const hoods = [...st.hoods.values()];   // opening order: the first opener is the tree parent
  const expanded = new Set(hoods.filter((h) => h.loaded).map((h) => h.id));
  for (const h of hoods) {
    const items = []; let hl = [];
    for (const l of h.links.values()) {
      if (!st.domains.has(l.domain)) continue;
      hl.push(l);
      for (const end of [l.target, l.source]) {   // the page's circle is the end that is not the head (incoming links point at it)
        const n = end !== h.id && h.nodes.get(end);
        if (n && !items.some((m) => m.id === n.id)) items.push(n);
      }
    }
    let parent = h.id;
    if (st.profile && h.id === st.profile.iri && h.domain) {   // a hub's neighbourhood branches from the hub circle, not the persona
      parent = HUB_PREFIX + h.domain;
      hl = hl.map((l) => ({ ...l, source: l.source === h.id ? parent : l.source, target: l.target === h.id ? parent : l.target }));
    }
    const g = groupByType(items, hl, parent, GROUP_MIN, st.groups, expanded);
    for (const l of g.links) links.set(`${l.source}|${l.predicate}|${l.target}`, { ...l });
    for (const n of g.nodes) if (!nodes.has(n.id)) nodes.set(n.id, { ...n });
    tree.push(...g.tree);
  }
  for (const n of nodes.values()) if (n.kind === "hub" && st.hubRelations.has(n.domain)) n.relations = st.hubRelations.get(n.domain);
  const children = new Set(tree.map((e) => e[1]));
  // a chain (persona -> ... -> target) is drawn with ordinary links; its first node hangs from its domain hub when drawn, else from the root
  if (hoods.length) for (const chain of st.chains.values()) {
    const [, ...rest] = chain.nodes;
    // chain edges are authoritative: drop every other tree edge that gives a chain node a parent
    const ids = new Set(rest.map((n) => n.id));
    for (let i = tree.length - 1; i >= 0; i--) if (ids.has(tree[i][1])) tree.splice(i, 1);
    children.clear(); for (const e of tree) children.add(e[1]);
    for (const n of rest) if (!nodes.has(n.id)) nodes.set(n.id, { ...n });
    for (const l of chain.links) { const k = `${l.source}|${l.predicate}|${l.target}`; if (!links.has(k)) links.set(k, { ...l }); }
    rest.forEach((n, i) => {
      const hubId = HUB_PREFIX + n.domain;
      const parent = i === 0 ? (nodes.has(hubId) ? hubId : hoods[0].id) : rest[i - 1].id;
      if (n.id !== hoods[0].id) { tree.push([parent, n.id]); children.add(n.id); }
    });
  }
  for (const [i, h] of hoods.entries()) {
    if (st.profile && h.id === st.profile.iri && h.domain) {   // an open hub carries its own paging, not the persona
      const hub = nodes.get(HUB_PREFIX + h.domain);
      if (hub) Object.assign(hub, { ownerKey: h.key, more: Math.max(0, h.total - h.offset) });
      continue;
    }
    const head = h.head || nodes.get(h.id);   // a neighbourhood not loaded yet is marked on the circle that opened it
    if (!head) continue;
    nodes.set(head.id, { ...(nodes.get(head.id) || {}), ...head, owner: true, ownerKey: h.key, more: Math.max(0, h.total - h.offset) });
    // D5: an orphan hood (opened from Timeline/Analysis/Oddities, not a child of anything drawn) hangs from its domain hub
    // with no hub drawn (domain unchecked, or an orphan of core/cross_domain) it hangs from the root so it still has a position
    const hubId = HUB_PREFIX + head.domain;
    if (i > 0 && head.id !== hoods[0].id && h.kind !== "hubs" && !(st.profile && h.id === st.profile.iri) && !children.has(head.id)) {
      tree.push([nodes.has(hubId) ? hubId : hoods[0].id, head.id]); children.add(head.id);
    }
  }
  const ids = new Set(nodes.keys());
  return { nodes: [...nodes.values()], links: [...links.values()].filter((l) => ids.has(l.source) && ids.has(l.target)),
           tree: tree.filter(([a, b]) => ids.has(a) && ids.has(b)), root: hoods.length ? hoods[0].id : null };
}

/* what the map draws plus its layout; pure: placements are never pruned here (a reload briefly draws fewer nodes) */
export function layout(st) {
  const data = viewData(st);
  const tree = data.root == null ? null : buildTree(data.root, data.tree);
  if (!tree) return { data, tree, pos: new Map() };
  const rad = new Map(data.nodes.map((n) => [n.id, radiusOf(n)]));
  const fixed = new Set([data.root, ...st.placements.keys()]);
  const pos = resolveOverlaps(positions(tree, st.placements), (id) => rad.get(id) ?? 15, fixed);
  return { data, tree, pos };
}

export const GROUP_MIN = 4;
const mostCommon = (xs) => { const c = new Map(); for (const x of xs) c.set(x, (c.get(x) || 0) + 1); return [...c].sort((a, b) => b[1] - a[1])[0][0]; };
/* Fold the children of `parentId` that share a type (count >= min) into one group node each. `open` is a Map id -> bool:
   an open group emits its members linked from the group node; a closed one hides them, except that a group stays open while a
   member in `expanded` (ids owning a loaded neighbourhood) lives in it. Returns {nodes, links, tree}: tree is [parent, child] pairs (parent -> group -> open member, parent -> unfolded item). */
export function groupByType(items, links, parentId, min = GROUP_MIN, open = new Map(), expanded = new Set()) {
  const childOf = (l) => (l.source === parentId ? l.target : l.target === parentId ? l.source : null);
  const byType = new Map();
  for (const n of items) {
    if (n.kind === "hub" || n.kind === "group" || !n.type || !links.some((l) => childOf(l) === n.id)) continue;
    if (!byType.has(n.type)) byType.set(n.type, []);
    byType.get(n.type).push(n);
  }
  const folded = new Map();   // member id -> group id
  const nodes = [], out = [], tree = [];
  const isOpen = new Map();
  for (const [type, ms] of byType) {
    if (ms.length < min) continue;
    const id = `group:${parentId}|${type}`;
    for (const m of ms) folded.set(m.id, id);
    const mine = links.filter((l) => folded.get(childOf(l)) === id);
    const sg = new Set(); for (const l of mine) for (const x of l.source_graph || []) sg.add(x);
    const domain = mostCommon(ms.map((m) => m.domain));
    isOpen.set(id, !!open.get(id) || ms.some((m) => expanded.has(m.id)));
    nodes.push({ id, kind: "group", label: `${type} · ${ms.length}`, type, domain, source: [...new Set(ms.flatMap((m) => m.source || []))],
                 members: ms.map((m) => m.id), open: isOpen.get(id), degree: ms.length, props: {} });
    out.push({ source: parentId, target: id, predicate: mostCommon(mine.map((l) => l.predicate)), domain, source_graph: [...sg] });
    tree.push([parentId, id]);
  }
  const linked = new Set(links.map(childOf));
  for (const n of items) {
    const gid = folded.get(n.id);
    if (gid === undefined || isOpen.get(gid)) nodes.push(n);
    if (gid !== undefined) { if (isOpen.get(gid)) tree.push([gid, n.id]); }
    else if (linked.has(n.id)) tree.push([parentId, n.id]);
  }
  for (const l of links) {
    const gid = folded.get(childOf(l));
    if (gid === undefined) out.push(l);
    else if (isOpen.get(gid)) out.push({ ...l, source: gid, target: childOf(l) });
  }
  return { nodes, links: out, tree };
}

export const HUB_PREFIX = "hub:";
/* the opening screen as a focus-shaped page: the persona and one hub circle per domain */
export function hubPage(profile) {
  const head = { id: profile.iri, label: profile.name, type: "Persona", persona: profile.id, domain: "core",
                 source: [], props: {}, degree: profile.hubs.length };
  const nodes = profile.hubs.map((h) => ({ id: HUB_PREFIX + h.domain, kind: "hub", label: h.domain, domain: h.domain,
                                          triples: h.triples, source: [], props: {}, degree: 0 }));
  const links = profile.hubs.map((h) => ({ source: profile.iri, target: HUB_PREFIX + h.domain, predicate: h.domain,
                                          domain: h.domain, source_graph: ["observed"] }));
  return { node: head, nodes, links, total: nodes.length, offset: 0, limit: nodes.length };
}
export function openProfile(st, profile) {
  st.profile = profile;
  return openPersona(st, profile.id, { id: profile.iri, domain: null, label: profile.name, kind: "hubs" });
}

export const VIEWS = ["persona", "graph", "timeline", "map", "analysis", "help"];
export function setView(st, v) { if (VIEWS.includes(v)) st.view = v; return st; }
export function setAnalysisView(st, v) { if (ANALYSIS_VIEWS.includes(v)) st.analysisView = v; return st; }

/* Selected node box text when a hub opens to nothing */
export const emptyDomainNote = (domain) => `No direct relations in ${domain}; see the Timeline tab`;
/* a click opens the neighbourhood of any circle that is not a group or a bare one (degree 0, not a persona) */
export const canOpen = (n) => n.kind !== "group" && (n.type === "Persona" || n.degree !== 0);
