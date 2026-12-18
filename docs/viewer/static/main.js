/* Wiring between api, state, map and panel. The only module with top-level side effects. */
import * as api from "./api.js";
import * as S from "./state.js";
import * as T from "./tree.js";
import { SOURCES, BIG, look, buildMap, markFans, matchNode, displayLabel, radiusOf } from "./graph.js";
import * as P from "./panel.js";
import { createTimeline } from "./timeline.js";
import { createAnalysis } from "./analysis.js";
import { createMap } from "./map.js";
import { createLoader } from "./loader.js";
import { createCard } from "./card.js";

const $ = (s) => document.querySelector(s);
const st = S.createState(SOURCES, []);
let LABELS = [], graph = null, epoch = 0, layoutTree = null, layoutPos = new Map();   // layoutTree: last buildTree result (drag handlers use it)
let drag = null;   // {start: Map id -> drawn position at drag start} while a branch is being dragged
let timeline = null, timelineFor = null;
let selectedId = null, analysis = null, mapView = null, mapFor = null, loader = null, card = null;

let provenance = true, personaOpen = false;
/* the missing-projection notice concerns a persona, so it shows only while one is open */
function syncBanner() { $("#provenance-banner").hidden = provenance || !personaOpen; }
async function loadLabels() {
  const status = await api.getStatus();
  provenance = status.provenance; syncBanner();
  $("#domains").hidden = !status.provenance;   // without provenance there are no domain hubs to filter
  if (status.labels.join() !== LABELS.join()) {
    LABELS = status.labels;
    st.domains = new Set(LABELS);
    P.resetDomainRows(LABELS, st.domains, onDomains);
  }
}
async function loadPage(key) {
  const req = S.pageRequest(st, key);
  if (!req) return;
  const my = epoch;
  try {
    const part = await api.getFocus({ ...req, sources: st.sources });
    if (my !== epoch) return;
    S.nextPage(st, key, part);
    redraw();
    const h = st.hoods.get(key);
    if (h && h.domain && part.offset === 0 && part.total === 0) {
      S.collapse(st, [key]);   // an empty domain hub has nothing to show: close it and say why
      redraw();
      P.renderNote(S.emptyDomainNote(h.domain));
    }
  } catch (e) { P.showError(e); }
}
async function refreshStats() {
  if (!st.persona) return;
  const my = epoch;
  try {
    const stats = await api.getStats(st.persona);
    if (my !== epoch) return;
    P.renderStats(stats, st.persona, st.sources);
    P.applyLegend(stats, st.sources);
  } catch (e) { if (my === epoch) P.showError(e); }   // a reply for a superseded persona/run is not an error to show
}
/* no persona: every tab, the sidebar card and the drawing go back to their empty state */
function clearPersona() {
  epoch++;
  personaOpen = false; syncBanner();
  timeline.setItems([], LABELS); timelineFor = null; $("#timeline-count").textContent = "";
  look.highlight = new Set();
  analysis.reset();
  mapView.clear(); mapFor = null;
  card.clear();
  S.clearPersona(st);
  $("#profile").hidden = true; $("#profile-body").innerHTML = ""; $("#stats").innerHTML = "";
  P.renderNodeInfo(null);
  redraw();
}
let openToken = 0;
/* skipLoad: the server already holds this persona (restore); otherwise POST unless the loader knows it does */
async function openPersona(pid, { skipLoad = false } = {}) {
  const previous = st.persona, token = ++openToken;
  let warnings = null;
  if (!skipLoad && loader.loadedPersona() !== pid) {
    try { warnings = (await loader.postPersona(pid)).warnings || []; }
    catch (e) { if (token === openToken) { loader.setSelected(previous); P.showError(e); } return; }
    if (token !== openToken) return;   // a newer click superseded this one
  }
  if (warnings) loader.setPersonaWarnings(warnings);
  clearPersona();
  const my = epoch;
  try {
    await loadLabels();   // provenance may differ per run: hides the domain hubs when absent
    if (my !== epoch) return;   // a newer run reset the server meanwhile: do not ask it for this persona
    const [cardBody, profile] = await Promise.all([api.getCard(pid), api.getProfile(pid, st.sources)]);
    if (my !== epoch) return;
    card.show(cardBody);
    personaOpen = true; syncBanner();
    S.openProfile(st, profile);
    P.renderProfile(profile);
    loader.setSelected(pid);
    look.fit = true;
    redraw();
    showView("persona");
    refreshStats();
  } catch (e) {   // a newer run/persona reset the server: this open is obsolete
    if (my !== epoch) return;
    P.showError(e);
    await loader.recover(e);   // 409: the page's idea of the persona is stale, resync with the server
  }
}
/* a newly loaded run: drop the previous persona's views until one is picked */
function onRun() {
  clearPersona();
  loader.setPersonaWarnings([]);
  loader.setSelected(null);
}
/* open in place: the new neighbourhood hangs from its circle; the view fits it if it falls outside, else re-centres on it */
async function openNode(entry) {
  S.openHood(st, entry);
  redraw();
  await loadPage(S.hoodKey(entry.id, entry.domain));
  if (!fitIfOutside()) centreOn(entry.id);
}
/* zoom to the whole drawing only when part of it lies outside the view (avoids jumpiness) */
function fitIfOutside() {
  const nodes = graph ? graph.graphData().nodes.filter((n) => Number.isFinite(n.x)) : [];
  if (!nodes.length) return false;
  const a = graph.screen2GraphCoords(0, 0), b = graph.screen2GraphCoords(graph.width(), graph.height());
  const r = 30;
  const outside = nodes.some((n) => n.x - r < a.x || n.x + r > b.x || n.y - r < a.y || n.y + r > b.y);
  if (outside) graph.fitView(400, 60);
  return outside;
}
function centreOn(id) {
  const n = graph && graph.graphData().nodes.find((m) => m.id === id);
  if (n && Number.isFinite(n.x)) graph.centerAt(n.x, n.y, 500);
}
async function reloadSources() {
  epoch++;   // replies in flight for the old sources must not merge into the reset hoods
  S.resetPages(st);
  analysis.reset(); if (st.view === "analysis") analysis.show(st.analysisView, st.persona, st.sources);
  mapFor = null; if (st.view === "map") loadMap();
  redraw();
  refreshStats();
  refreshProfile();
  await Promise.all([...st.hoods.keys()].map(loadPage));
}
async function refreshProfile() {
  const pid = st.persona, my = epoch;
  try {
    const profile = await api.getProfile(pid, st.sources);
    if (my !== epoch || pid !== st.persona) return;
    st.profile = profile; P.renderProfile(profile);
  } catch (e) { if (my === epoch && pid === st.persona) P.showError(e); }
}
/* a domain filter change also drops chains, so filters hide things everywhere */
function onDomains() { st.chains.clear(); redraw(); }
function redraw() {
  if (!graph) return;
  const { data, tree, pos } = S.layout(st);
  layoutTree = tree; layoutPos = pos;
  if (layoutTree) {
    for (const n of data.nodes) { const p = pos.get(n.id); if (p) { n.x = n.fx = p.x; n.y = n.fy = p.y; } }
    for (const l of data.links) l.tree = T.isTreeLink(layoutTree, l);
  }
  const deg = new Map();
  for (const l of data.links) for (const k of [l.source, l.target]) deg.set(k, (deg.get(k) || 0) + 1);
  for (const n of data.nodes) n.deg = deg.get(n.id) || 0;
  markFans(data.links);
  look.big = data.nodes.length > BIG;
  look.matches = new Set(look.query ? data.nodes.filter((n) => matchNode(n, look.query)).map((n) => n.id) : []);
  $("#search-count").textContent = look.query ? `${look.matches.size} matches` : "";
  graph.graphData(data);
  P.setCount(data.nodes.length, data.links.length, look.big);
  updateCloseBranch();
}
function applySearch(raw) {
  look.query = raw.trim().toLowerCase();
  look.highlight = new Set();
  const nodes = graph.graphData().nodes;
  look.matches = new Set(look.query ? nodes.filter((n) => matchNode(n, look.query)).map((n) => n.id) : []);
  $("#search-count").textContent = look.query ? `${look.matches.size} matches` : "";
  graph.graphData(graph.graphData());   // re-render with halo/dim
}
function centreOnFirstMatch() {
  const n = graph.graphData().nodes.find((m) => look.matches.has(m.id));
  if (!n) return;
  graph.centerAt(n.x, n.y, 500);
  graph.zoom(Math.max(graph.zoom(), 2), 500);
}
function closeBranchOf(n) {
  S.closeBranch(st, T.subtree(layoutTree, n.id), graph.graphData().nodes, n.kind === "hub" ? S.hoodKey(st.profile.iri, n.domain) : null);
  redraw();
  fitIfOutside();
}
/* the Close branch button shows while the selected node is drawn, open and not the persona root */
function updateCloseBranch() {
  const n = selectedId && layoutTree && graph.graphData().nodes.find((m) => m.id === selectedId);
  P.showCloseBranch(S.canCloseBranch(st, n, layoutTree?.root));
}
function closeAll() {
  S.closeAll(st);
  redraw();
  look.fit = true;
}
/* click: select (Selected node panel), then open or close the branch */
function onNodeClick(n) {
  selectedId = n.id;
  P.renderNodeInfo(n);
  onNodeToggle(n);
  updateCloseBranch();
}
function onNodeToggle(n) {
  if (layoutTree && n.id === layoutTree.root) return;   // the persona root is never collapsed
  if (n.kind === "group" && !n.open) { st.groups.set(n.id, true); redraw(); fitIfOutside(); return; }
  if (S.isOpen(st, n)) {
    closeBranchOf(n);
    return;
  }
  if (n.kind === "hub") { openNode({ id: st.profile.iri, domain: n.domain, label: n.domain }); return; }
  if (S.canOpen(n)) openNode({ id: n.id, domain: null, label: displayLabel(n) });
}
async function loadTimeline() {
  if (!st.persona || timelineFor === st.persona) return;
  const pid = st.persona;
  $("#timeline-count").textContent = "…";
  try {
    const body = await api.getTimeline(pid);
    if (pid !== st.persona) return;
    timelineFor = pid;
    timeline.setItems(body.items, LABELS);
    $("#timeline-count").textContent = `${body.items.length} dated`;
  } catch (e) { if (pid === st.persona) P.showError(e); }
}
async function showView(v) {
  S.setView(st, v);
  document.querySelectorAll("#tabs [data-tab]").forEach((b) => b.classList.toggle("active", b.dataset.tab === st.view));
  $("#persona").hidden = st.view !== "persona";
  $("#canvas").hidden = st.view !== "graph";
  $("#graph-toolbar").hidden = st.view !== "graph";
  $("#filters-panel").hidden = st.view !== "graph";
  $("#timeline").hidden = st.view !== "timeline";
  $("#map").hidden = st.view !== "map";
  $("#analysis").hidden = st.view !== "analysis";
  $("#help").hidden = st.view !== "help";
  if (st.view === "graph") {
    graph.width($("#canvas").clientWidth).height($("#canvas").clientHeight);
    if (look.fit) { look.fit = false; graph.fitView(0); }   // a fit requested while the tab was hidden
  }
  if (st.view === "timeline") { timeline.resize(); await loadTimeline(); }
  if (st.view === "analysis" && st.persona) await analysis.show(st.analysisView, st.persona, st.sources);
  if (st.view === "map") { mapView.show(); await loadMap(); }
}
async function loadMap() {
  const key = `${st.persona}|${[...st.sources].join(",")}`;
  if (!st.persona || mapFor === key) return;
  mapFor = key;
  try {
    const body = await api.getMap(st.persona, st.sources);
    if (mapFor === key) mapView.setData(body);
  } catch (e) { mapFor = null; P.showError(e); }
}

async function pickItem(item) {
  showView("graph");
  const my = epoch, pid = st.persona;
  try {   // reveal persona -> ... -> item as drawn links; any failure keeps the plain neighbourhood jump
    const chain = await api.getPath(item.id, st.sources);
    if (my !== epoch || pid !== st.persona) return;
    if (chain.nodes.length >= 2) S.openChain(st, chain);
  } catch { /* no path: today's behaviour */ }
  openNode({ id: item.id, domain: null, label: item.label });
}
/* drag a branch: the dragged node follows the pointer; its descendants (fixed fx/fy) are moved by hand */
function onDrag(n) {
  if (!layoutTree || !layoutTree.children.has(n.id)) return;
  if (!drag) {
    const pos = layoutPos;
    drag = { id: n.id, start: new Map(T.subtree(layoutTree, n.id).map((v) => [v, pos.get(v)])) };
  }
  const moved = T.followDrag(layoutTree, drag.start, n.id, n.x, n.y);
  for (const m of graph.graphData().nodes) {
    const p = moved.get(m.id);
    if (p) { m.x = m.fx = p.x; m.y = m.fy = p.y; }
  }
}
function onDragEnd(n) {
  if (!drag || drag.id !== n.id) { drag = null; return; }
  const s = drag.start.get(n.id);
  const moved = n.x !== s.x || n.y !== s.y;
  if (moved) st.placements = T.drop(layoutTree, st.placements, n.id, n.x - s.x, n.y - s.y);
  drag = null;
  redraw();
}
function resetLayout() {
  st.placements = new Map();
  redraw();
  look.fit = true;
}
/* width at the right of the canvas covered by the (visible) toolbar/filters overlays */
function overlayInset() {
  const panel = $("#filters-panel");
  if (panel.hidden) return 0;
  return Math.max($("#canvas").getBoundingClientRect().right - panel.getBoundingClientRect().left + 8, 0);
}
function makeGraph() {
  const el = $("#canvas");
  graph = buildMap(el, { click: onNodeClick, inset: overlayInset, more: async (n) => { await loadPage(n.ownerKey); fitIfOutside(); }, drag: onDrag, dragEnd: onDragEnd });
  const resize = () => graph.width(el.clientWidth).height(el.clientHeight);
  window.addEventListener("resize", resize); resize();
  timeline = createTimeline($("#timeline"), { pick: pickItem });
  window.addEventListener("resize", () => { if (st.view === "timeline") timeline.resize(); });
  analysis = createAnalysis($("#analysis"), { pick: pickItem, onError: P.showError });
  analysis.select.onchange = (e) => { S.setAnalysisView(st, e.target.value); if (st.persona) analysis.show(st.analysisView, st.persona, st.sources); };
  mapView = createMap($("#map"), { pick: pickItem });
  card = createCard($("#persona"));
  card.clear();
  window.addEventListener("resize", () => { if (st.view === "map") mapView.show(); });
}
function wire() {
  document.querySelectorAll("#tabs [data-tab]").forEach((b) => { b.onclick = () => showView(b.dataset.tab); });
  let open = true;
  try { open = localStorage.getItem("filters-open") !== "0"; } catch { /* storage unavailable */ }
  const setOpen = (v) => { $("#filters-panel").classList.toggle("collapsed", !v); $("#filters-toggle").setAttribute("aria-expanded", String(v)); };
  setOpen(open);
  $("#filters-toggle").onclick = () => {
    open = !open; setOpen(open);
    try { localStorage.setItem("filters-open", open ? "1" : "0"); } catch { /* storage unavailable */ }
  };
  P.checkboxes("#sources", SOURCES, st.sources, reloadSources);
  document.querySelectorAll("#domains [data-select]").forEach((b) => {
    b.onclick = () => {
      const on = b.dataset.select === "all";
      st.domains.clear(); if (on) LABELS.forEach((d) => st.domains.add(d));
      P.setAllDomains(on);
      onDomains();
    };
  });
  let t = null;
  $("#search").addEventListener("input", (e) => { clearTimeout(t); t = setTimeout(() => applySearch(e.target.value), 150); });
  $("#search").addEventListener("keydown", (e) => { if (e.key === "Enter") { clearTimeout(t); applySearch(e.target.value); centreOnFirstMatch(); } });
  $("#reset-layout").onclick = resetLayout;
  $("#fit-view").onclick = () => graph.fitView(400, 60);
  $("#close-all").onclick = closeAll;
  $("#close-branch").onclick = () => { const n = graph.graphData().nodes.find((m) => m.id === selectedId); if (n) closeBranchOf(n); };
  $("#reload").onclick = async () => {
    try { await api.postReload(); await loadLabels(); await loader.restore(); } catch (e) { P.showError(e); }
  };
}

(async function main() {
  if (await api.initMode() === "static") document.body.classList.add("static-mode");   // CSS hides the run controls
  makeGraph();
  loader = createLoader(document, { api, onRun, onPersona: openPersona, onError: P.showError });
  wire();
  try {
    await loadLabels();
    await loader.restore({ initial: true, requested: new URLSearchParams(location.search).get("persona") });   // ?persona=<id> picks one, else the first opens
  } catch (e) { P.showError(e); }
})();

/* debug/test hook for the smoke checks */
if (location.search.includes("debug=1") || location.hostname === "127.0.0.1" || location.hostname === "localhost")
  window.__viewer = { state: st, look, get graph() { return graph; }, radiusOf, openPersona, openNode, get tree() { return layoutTree; }, more: loadPage, get timeline() { return timeline; }, showView, get analysis() { return analysis; }, get map() { return mapView; } };
