/* One fetch wrapper per endpoint; URL builders are pure and exported for tests. */
import { SOURCES } from "./graph.js";
import { focus, pathTo } from "./static_graph.js";

/* File key of a source subset in the static build: SOURCES order joined with "+"; empty or missing means all sources. */
export function staticKey(sources) {
  const wanted = new Set(sources ? String(sources).split(",").filter(Boolean) : []);
  const picked = wanted.size ? SOURCES.filter((s) => wanted.has(s)) : SOURCES;
  return picked.join("+");
}

/* Static mode (GitHub Pages build): every getter reads data/... files; server mode keeps the absolute API URLs. */
let staticIndex = null, currentPersona = null;
const graphs = new Map();   // persona -> parsed graph.json
const notStatic = () => { throw new Error("not available in the static viewer"); };

async function get(url, init) {
  const r = await fetch(url, init);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

/* static iff data/index.json exists beside the page; called once before any other call */
export async function initMode() {
  try {
    const r = await fetch("data/index.json");
    if (r.ok) { staticIndex = await r.json(); return "static"; }
  } catch { /* no data folder (or unreachable): server mode */ }
  staticIndex = null;
  return "server";
}
const dataUrl = (persona, name) => `data/${persona}/${name}.json`;
const keyOf = (sources) => staticKey(sources ? [...sources].join(",") : "");
async function graphOf() {
  const pid = currentPersona;   // captured: the persona may switch while the graph loads
  if (!pid) throw new Error("no persona loaded");
  if (!graphs.has(pid)) graphs.set(pid, await get(dataUrl(pid, "graph")));
  return graphs.get(pid);
}

export function focusUrl({ node, domain, sources, offset = 0, limit = 50 }) {
  const q = new URLSearchParams({ node, sources: [...sources].join(","), offset: String(offset), limit: String(limit) });
  if (domain) q.set("domain", domain);
  return "/focus?" + q;
}
export const statsUrl = (persona) => "/stats?" + new URLSearchParams({ personas: persona, depth: "1" });
export const getPersonaOrder = () => (staticIndex && staticIndex.order) || null;   // static export only
export const getStatus = () => staticIndex ? staticIndex.status : get("/status");
export const getPersonas = () => staticIndex ? staticIndex.personas : get("/personas");
export const getStats = (persona) => get(staticIndex ? dataUrl(persona, "stats") : statsUrl(persona));
export const pathUrl = (node, sources) => "/path?" + new URLSearchParams(sources ? { node, sources: [...sources].join(",") } : { node });
export const getPath = async (node, sources) =>
  staticIndex ? pathTo(await graphOf(), node, sources ? [...sources] : SOURCES) : get(pathUrl(node, sources));
export const getFocus = async (params) =>
  staticIndex ? focus(await graphOf(), { ...params, sources: [...params.sources] }) : get(focusUrl(params));
export const postReload = () => staticIndex ? notStatic() : get("/reload", { method: "POST" });
export const profileUrl = (pid, sources) =>
  "/profile?" + new URLSearchParams(sources ? { persona: pid, sources: [...sources].join(",") } : { persona: pid });
export const getProfile = (pid, sources) => get(staticIndex ? dataUrl(pid, "profile-" + keyOf(sources)) : profileUrl(pid, sources));

export function timelineUrl({ persona, from, to }) {
  const q = new URLSearchParams({ persona });
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  return "/timeline?" + q;
}
export const getTimeline = (persona) => get(staticIndex ? dataUrl(persona, "timeline") : timelineUrl({ persona }));
export const portraitUrl = (id) => staticIndex ? `data/${id}/portrait.png` : `portrait/${id}`;

/* the analysis endpoints share one shape: ?persona=&sources= */
export function viewUrl(path, persona, sources) {
  const q = new URLSearchParams({ persona });
  if (sources) q.set("sources", [...sources].join(","));
  return `/${path}?` + q;
}
const view = (path) => (persona, sources) => get(staticIndex ? dataUrl(persona, `${path}-${keyOf(sources)}`) : viewUrl(path, persona, sources));
export const getMap = view("map");
export const getSensors = view("sensors");
export const getRhythm = view("rhythm");
export const getFinance = view("finance");
export const getSocial = view("social");
export const getExposure = (persona) => get(staticIndex ? dataUrl(persona, "exposure") : viewUrl("exposure", persona));
export const getPolicy = view("policy");

/* run loading: the server starts empty and opens one run folder at a time; the static build is one fixed, loaded run */
export const getSession = () => staticIndex ? Promise.resolve({ flat: true, persona: null, picker: false, suggested_path: "" }) : get("/session");
export const postPick = (start) => staticIndex ? notStatic() : get("/pick", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ start }) });
export const postRun = (path) => staticIndex ? notStatic() : get("/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) });
export async function postPersona(pid) {
  if (!staticIndex) return get("/run/persona/" + encodeURIComponent(pid), { method: "POST" });
  if (!(pid in staticIndex.warnings)) throw new Error(`404 unknown persona ${pid}`);
  currentPersona = pid;
  return { warnings: staticIndex.warnings[pid] };
}
export const getCard = (pid) => get(staticIndex ? dataUrl(pid, "card") : "/persona/" + encodeURIComponent(pid) + "/card");
