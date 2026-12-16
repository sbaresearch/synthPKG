/* Map tab: visited places, the visit path and commute routes over OpenStreetMap tiles (Leaflet, vendored as window.L),
   with a replay slider. Tiles are the only runtime fetch; when they fail, markers and paths stay on a blank layer. */
import { COLORS, esc } from "./graph.js";
import { DAY, parseTime } from "./timeline.js";

export const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
export const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
export const PLACE_COLORS = {
  restaurant: "#e41a1c", cafe: "#a65628", doctor: "#377eb8", pharmacy: "#4daf4a", park: "#66c2a5", supermarket: "#ff7f00",
  bakery: "#b5a600", gym: "#984ea3", post_office: "#17becf", bank: "#8e7cc3", home: "#333333", church: "#f781bf", coworking: "#2563eb",
};
export const SPEEDS = [{ label: "1 day/s", ms: DAY }, { label: "1 week/s", ms: 7 * DAY }, { label: "1 month/s", ms: 30 * DAY }];
export const placeColor = (type) => PLACE_COLORS[type] || "#888888";
/* marker radius in px: grows with the square root of the visit count, capped at 18 */
export const markerRadius = (visits) => Math.min(18, 4 + 2 * Math.sqrt(Math.max(0, visits || 0)));

/* visits with a numeric time t and their place's coordinates, sorted by t; visits of unknown places are dropped */
export function joinVisits(data) {
  const at = new Map(data.places.map((p) => [p.id, p]));
  return data.visits.map((v) => ({ ...v, t: parseTime(v.time), lat: at.get(v.place)?.lat, lon: at.get(v.place)?.lon }))
    .filter((v) => Number.isFinite(v.t) && Number.isFinite(v.lat) && Number.isFinite(v.lon))
    .sort((a, b) => a.t - b.t);
}
/* the replay at time t: places first visited by t (first-visit order), the path so far, the latest visit (or null) */
export function replayState(visits, t) {
  const seen = new Set(), visiblePlaces = [], pathPoints = [];
  let current = null;
  for (const v of visits) {
    if (v.t > t) break;
    if (!seen.has(v.place)) { seen.add(v.place); visiblePlaces.push(v.place); }
    pathPoints.push([v.lat, v.lon]);
    current = v;
  }
  return { visiblePlaces, pathPoints, current };
}
/* replay range in ms: from the first day to the end of the last day; null without visits */
export function spanRange(span) {
  const t0 = parseTime(span && span.start), t1 = parseTime(span && span.end);
  return Number.isFinite(t0) && Number.isFinite(t1) ? { t0, t1: t1 + DAY - 1 } : null;
}
export const dayText = (t) => new Date(t).toISOString().slice(0, 10);
export function placeHtml(p, popup = false) {
  const when = p.first ? `${esc(p.first.slice(0, 10))} – ${esc(p.last.slice(0, 10))}` : "no visits";
  return `<b>${esc(p.name)}</b><br>${esc(p.type || "place")}${p.private ? " · private" : ""}<br>${p.visits} visits · ${when}`
    + (popup && p.visits ? '<br><button type="button" class="link map-show-visits">Show visits</button>' : "");
}
/* "2024-06-02T08:15:30+02:00" -> "2024-06-02 08:15"; date-only values stay "YYYY-MM-DD" (no time is invented, no Date parsing) */
export function formatVisitTime(raw) {
  const s = String(raw);
  return s.length > 10 ? `${s.slice(0, 10)} ${s.slice(11, 16)}` : s;
}
/* visits (from joinVisits) up to replay time t, grouped by place: most visits first, then name; newest visit first inside */
export function visitGroups(places, joined, t) {
  const by = new Map(places.map((p) => [p.id, { place: p, visits: [] }]));
  for (const v of joined) if (v.t <= t && by.has(v.place)) by.get(v.place).visits.push(v);
  return [...by.values()].filter((g) => g.visits.length)
    .map((g) => ({ ...g, visits: g.visits.reverse() }))   // joinVisits sorts ascending
    .sort((a, b) => b.visits.length - a.visits.length || a.place.name.localeCompare(b.place.name));
}
/* the Visits section: every group collapsed, or only the selected place's group expanded with a way back */
export function visitsHtml(groups, selected) {
  const shown = selected ? groups.filter((g) => g.place.id === selected) : groups;
  const rows = (g) => g.visits.map((v) => `<div>${esc(formatVisitTime(v.time))}${v.purpose ? ` · ${esc(v.purpose)}` : ""}</div>`).join("");
  const body = shown.length ? shown.map((g) =>
    `<details${selected ? " open" : ""}><summary>${esc(g.place.name)} · ${g.visits.length} visits</summary>${rows(g)}</details>`).join("")
    : '<p class="odd-empty">No visits.</p>';
  return '<h3 class="sec-title">Visits</h3>' + (selected ? '<button type="button" class="link map-all-visits">All places</button>' : "") + body;
}
export function unplacedHtml(list) {
  if (!list.length) return "";
  return '<h3 class="sec-title">Not on map</h3>' + list.map((u, i) =>
    `<button type="button" class="link map-unplaced" data-i="${i}">${esc(u.name)} (${esc(u.type || "place")}, ${u.visits} visits)</button>`).join("<br>");
}
export function legendHtml(places) {
  const types = [...new Set(places.map((p) => p.type || "place"))].sort();
  return '<h3 class="sec-title">Place types</h3>' + types.map((t) =>
    `<div><span class="swatch" style="background:${placeColor(t)}"></span> ${esc(t)}</div>`).join("")
    + (places.some((p) => p.private) ? `<div><span class="swatch" style="background:${COLORS.private}"></span> private</div>` : "");
}

export function createMap(root, { pick }) {
  const el = root.querySelector("#map-canvas"), side = root.querySelector("#map-side");
  let map = null, layer = null, segments = null, path = null, pulse = null, tileState = "pending";   // "ok" | "failed"
  let data = null, visits = [], selected = null, shownKey = null, range = null, t = 0, speed = SPEEDS[0].ms, playing = false, lastFrame = 0;
  const markers = new Map();

  function init() {
    const L = window.L;
    map = L.map(el, { preferCanvas: true, zoomControl: true }).setView([47.5, 14], 6);
    const tiles = L.tileLayer(TILE_URL, { attribution: ATTRIBUTION, maxZoom: 19 }).addTo(map);
    tiles.on("tileload", () => { tileState = "ok"; syncNotice(); });
    tiles.on("tileerror", () => { if (tileState !== "ok") { tileState = "failed"; syncNotice(); } });
    layer = L.layerGroup().addTo(map);
  }
  function draw() {
    const L = window.L;
    layer.clearLayers(); markers.clear();
    selected = null; shownKey = null;
    visits = joinVisits(data); range = spanRange(data.span); t = range ? range.t1 : 0;
    for (const r of data.routes) L.polyline(r.points, { color: "#555555", weight: 2, dashArray: "6 6", opacity: 0.8 }).bindTooltip(esc(r.name)).addTo(layer);
    segments = L.layerGroup().addTo(layer);
    const byId = new Map(data.places.map((p) => [p.id, p]));
    for (let i = 1; i < visits.length; i++) {
      const a = visits[i - 1], b = visits[i];
      L.polyline([[a.lat, a.lon], [b.lat, b.lon]], { color: "#2563eb", weight: 1.5, opacity: 0.35 })
        .bindTooltip(`${esc(byId.get(a.place).name)} (${esc(a.time)}) → ${esc(byId.get(b.place).name)} (${esc(b.time)})`).addTo(segments);
    }
    path = L.polyline([], { color: "#2563eb", weight: 2, opacity: 0.7 }).addTo(layer);
    for (const p of data.places) {
      const colour = placeColor(p.type);
      const m = L.circleMarker([p.lat, p.lon], { radius: markerRadius(p.visits), color: p.private ? "#9f1239" : colour, weight: 2,
        dashArray: p.private ? "3 3" : null, fillColor: p.private ? COLORS.private : colour, fillOpacity: 0.55 })
        .bindTooltip(placeHtml(p))
        .bindPopup(`${placeHtml(p, true)}<br><button type="button" class="link map-focus">Focus in graph</button>`)
        .on("popupopen", (e) => {
          const el = e.popup.getElement();
          el.querySelector(".map-focus").onclick = () => pick({ id: p.id, label: p.name });
          const sv = el.querySelector(".map-show-visits");
          if (sv) sv.onclick = () => { selected = p.id; renderVisits(); };
        })
        .addTo(layer);
      markers.set(p.id, m);
    }
    pulse = L.circleMarker([0, 0], { radius: 10, color: "#dc2626", weight: 3, fill: false, interactive: false });
    const pts = [...data.places.map((p) => [p.lat, p.lon]), ...data.routes.flatMap((r) => r.points)];
    if (pts.length) map.fitBounds(L.latLngBounds(pts), { padding: [24, 24], maxZoom: 15 });
    renderSide();
    apply();
  }
  function syncNotice() { const n = root.querySelector(".map-notice"); if (n) n.hidden = tileState !== "failed"; }
  function renderSide() {
    const controls = range ? `<h3 class="sec-title">Replay</h3>
      <div class="btn-row"><button type="button" class="btn map-play">Play</button><select class="input map-speed">${SPEEDS.map((s, i) => `<option value="${i}">${s.label}</option>`).join("")}</select></div>
      <input type="range" class="map-time" min="${range.t0}" max="${range.t1}" step="any" value="${t}" style="width:100%">
      <div class="map-date hint"></div>` : '<p class="odd-empty">No placed visits.</p>';
    side.innerHTML = '<p class="notice map-notice" hidden>Map tiles could not be loaded (offline?). Places and paths are drawn on a blank background.</p>'
      + controls + legendHtml(data.places) + unplacedHtml(data.unplaced) + '<div class="map-visits"></div>';
    side.querySelectorAll(".map-unplaced").forEach((b) => { const u = data.unplaced[Number(b.dataset.i)]; b.onclick = () => pick({ id: u.place, label: u.name }); });
    syncNotice();
    renderVisits();
    if (!range) return;
    side.querySelector(".map-play").onclick = () => (playing ? stop() : play());
    side.querySelector(".map-speed").onchange = (e) => { speed = SPEEDS[Number(e.target.value)].ms; };
    side.querySelector(".map-time").oninput = (e) => { stop(); t = Number(e.target.value); apply(); };
  }
  /* the Visits section follows the replay day like the markers; rebuilt only when its content can change */
  function renderVisits(force = true) {
    const box = side.querySelector(".map-visits"), cut = range ? t : Infinity;
    if (!box) return;
    const key = `${selected}|${visits.filter((v) => v.t <= cut).length}`;
    if (!force && key === shownKey) return;
    box.innerHTML = visitsHtml(visitGroups(data.places, visits, cut), selected);
    shownKey = key;
    const back = box.querySelector(".map-all-visits");
    if (back) back.onclick = () => { selected = null; renderVisits(); };
  }
  function apply() {
    const full = !range || t >= range.t1;
    const s = replayState(visits, range ? t : Infinity);
    const shown = new Set(s.visiblePlaces);
    for (const p of data.places) {
      const on = full || shown.has(p.id) || p.visits === 0;
      markers.get(p.id).setStyle({ opacity: on ? 1 : 0, fillOpacity: on ? 0.55 : 0 });
    }
    if (full) { if (!layer.hasLayer(segments)) layer.addLayer(segments); path.setLatLngs([]); }
    else { layer.removeLayer(segments); path.setLatLngs(s.pathPoints); }
    if (s.current && !full) pulse.setLatLng([s.current.lat, s.current.lon]).addTo(layer); else pulse.remove();
    if (!range) return;
    renderVisits(false);
    side.querySelector(".map-time").value = String(t);
    side.querySelector(".map-date").textContent = s.current ? `${dayText(t)} · ${s.current.time}` : dayText(t);
  }
  function frame(now) {
    if (!playing) return;
    t = Math.min(range.t1, t + (speed * (now - lastFrame)) / 1000);
    lastFrame = now;
    pulse.setRadius(8 + 4 * Math.abs(Math.sin(now / 200)));
    apply();
    if (t >= range.t1) stop(); else requestAnimationFrame(frame);
  }
  function play() {
    if (!range) return;
    if (t >= range.t1) t = range.t0;
    playing = true; lastFrame = performance.now();
    side.querySelector(".map-play").textContent = "Pause";
    requestAnimationFrame(frame);
  }
  function stop() {
    playing = false;
    const b = side.querySelector(".map-play");
    if (b) b.textContent = "Play";
  }
  return {
    /* call when the tab becomes visible: Leaflet measures its container */
    show() { if (!map) init(); map.invalidateSize(); },
    /* no persona: drop markers, routes and the side panel */
    clear() {
      stop(); data = null; visits = []; selected = null; shownKey = null; range = null;
      if (layer) layer.clearLayers();
      markers.clear(); side.innerHTML = "";
    },
    setData(body) { stop(); data = body; if (!map) init(); draw(); },
    markerCount: () => markers.size,
    get tiles() { return tileState; },
    get t() { return t; },
    play, stop,
  };
}
