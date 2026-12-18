/* One fetch wrapper per endpoint; URL builders are pure and exported for tests. */
import { SOURCES } from "./graph.js";

/* File key of a source subset in the static build: SOURCES order joined with "+"; empty or missing means all sources. */
export function staticKey(sources) {
  const wanted = new Set(sources ? String(sources).split(",").filter(Boolean) : []);
  const picked = wanted.size ? SOURCES.filter((s) => wanted.has(s)) : SOURCES;
  return picked.join("+");
}

async function get(url, init) {
  const r = await fetch(url, init);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}
export function focusUrl({ node, domain, sources, offset = 0, limit = 50 }) {
  const q = new URLSearchParams({ node, sources: [...sources].join(","), offset: String(offset), limit: String(limit) });
  if (domain) q.set("domain", domain);
  return "/focus?" + q;
}
export const statsUrl = (persona) => "/stats?" + new URLSearchParams({ personas: persona, depth: "1" });
export const getStatus = () => get("/status");
export const getPersonas = () => get("/personas");
export const getStats = (persona) => get(statsUrl(persona));
export const pathUrl = (node, sources) => "/path?" + new URLSearchParams(sources ? { node, sources: [...sources].join(",") } : { node });
export const getPath = (node, sources) => get(pathUrl(node, sources));
export const getFocus = (params) => get(focusUrl(params));
export const postReload = () => get("/reload", { method: "POST" });
export const profileUrl = (pid, sources) =>
  "/profile?" + new URLSearchParams(sources ? { persona: pid, sources: [...sources].join(",") } : { persona: pid });
export const getProfile = (pid, sources) => get(profileUrl(pid, sources));

export function timelineUrl({ persona, from, to }) {
  const q = new URLSearchParams({ persona });
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  return "/timeline?" + q;
}
export const getTimeline = (persona) => get(timelineUrl({ persona }));
export const portraitUrl = (id) => `portrait/${id}`;

/* the analysis endpoints share one shape: ?persona=&sources= */
export function viewUrl(path, persona, sources) {
  const q = new URLSearchParams({ persona });
  if (sources) q.set("sources", [...sources].join(","));
  return `/${path}?` + q;
}
export const getMap = (persona, sources) => get(viewUrl("map", persona, sources));
export const getSensors = (persona, sources) => get(viewUrl("sensors", persona, sources));
export const getRhythm = (persona, sources) => get(viewUrl("rhythm", persona, sources));
export const getFinance = (persona, sources) => get(viewUrl("finance", persona, sources));
export const getSocial = (persona, sources) => get(viewUrl("social", persona, sources));
export const getExposure = (persona) => get(viewUrl("exposure", persona));
export const getPolicy = (persona, sources) => get(viewUrl("policy", persona, sources));

/* run loading: the server starts empty and opens one run folder at a time */
export const getSession = () => get("/session");
export const postPick = (start) => get("/pick", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ start }) });
export const postRun = (path) => get("/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) });
export const postPersona = (pid) => get("/run/persona/" + encodeURIComponent(pid), { method: "POST" });
export const getCard = (pid) => get("/persona/" + encodeURIComponent(pid) + "/card");
