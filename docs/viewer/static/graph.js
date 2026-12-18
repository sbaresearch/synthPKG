/* Canvas map (force-graph). Ring colour = domain, pink fill = private, dashed link = private only, grey link = background. */
import { radiusOf } from "./tree.js";
export const SOURCES = ["observed", "private", "background"];
export const COLORS = {
  health:"#e41a1c", contacts:"#377eb8", calendar:"#4daf4a", work:"#984ea3", finance:"#ff7f00",
  sensors:"#a65628", travel:"#f781bf", commute:"#17becf", communication:"#b5a600", lifestyle:"#66c2a5", network:"#8e7cc3",
  private:"#ffd6d6", core:"#888888", cross_domain:"#333333", unknown:"#bbbbbb",
};
export const BG = "#ffffff";
export const BIG = 1500;
/* render-time look, mutated by main.js: search matches, highlighted flag entities, hovered id, big view, pending fit */
export const look = { query: "", matches: new Set(), highlight: new Set(), hover: null, big: false, fit: false };

export const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const colorOf = (domain) => COLORS[domain] || COLORS.unknown;
export const nodeFill = (n) => ((n.source || []).includes("private") ? COLORS.private : "#f4f4f4");
export const privateOnly = (l) => l.source_graph.includes("private") && !l.source_graph.includes("observed");
export const backgroundOnly = (l) => l.source_graph.length === 1 && l.source_graph[0] === "background";
const idOf = (e) => (e && typeof e === "object" ? e.id : e);
const linkColor = (l) => (backgroundOnly(l) ? "#cccccc" : colorOf(l.domain));
const linkDim = (l) => !!look.query && !look.matches.has(idOf(l.source)) && !look.matches.has(idOf(l.target));

/* IRI local name, same rule as the server's _local */
export function localName(id) { return String(id).replace(/[\/#]+$/, "").split("/").pop().split("#").pop(); }
/* caption of a circle: its name, or its type when the name is only the IRI's local part */
export function displayLabel(n) {
  const l = n.label == null ? "" : String(n.label);
  if (l && l !== localName(n.id)) return l;
  return n.type || l || localName(n.id);
}
export function withAlpha(hex, a) {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  return m ? `rgba(${parseInt(m[1], 16)},${parseInt(m[2], 16)},${parseInt(m[3], 16)},${a})` : hex;
}
/* OpenStreetMap link for numeric latitude and longitude props, else null */
export function mapLink(props) {
  const num = (v) => (typeof v === "number" || (typeof v === "string" && v.trim() !== "")) ? Number(v) : NaN;
  const lat = num((props || {}).latitude), lon = num((props || {}).longitude);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
  return `https://www.openstreetmap.org/?mlat=${lat}&mlon=${lon}#map=17/${lat}/${lon}`;
}
export function mapLinkHtml(props) {
  const url = mapLink(props);
  return url ? `<a href="${esc(url)}" target="_blank" rel="noopener">Open map</a>` : "";
}
/* map-pin badge (top-left), only with coordinates */
export function pinBadge(n, r, scale) {
  if (!mapLink(n.props)) return null;
  return { x: n.x - r * 0.75, y: n.y - r * 0.75, br: Math.max(4, 6 / scale) };
}
export function badgeHit(n, r, gx, gy, scale) {
  const p = pinBadge(n, r, scale);
  return !!p && Math.hypot(gx - p.x, gy - p.y) <= p.br;
}
/* "show more" badge at the bottom-right while pages remain */
export function moreBadge(n, r, scale) { return (n.owner || n.kind === "hub") && n.more > 0 ? { x: n.x + r * 0.8, y: n.y + r * 0.8, br: Math.max(6, 8 / scale) } : null; }
export function hitBadge(b, gx, gy) { return !!b && Math.hypot(gx - b.x, gy - b.y) <= b.br; }
/* case-insensitive substring over label, type and prop values; empty query matches nothing */
export function matchNode(node, query) {
  const q = String(query || "").trim().toLowerCase();
  if (!q) return false;
  return [node.label, node.type, ...Object.values(node.props || {})].some((v) => String(v ?? "").toLowerCase().includes(q));
}
export { radiusOf };
/* a hub shows its domain, its direct relations once the first page is in, and its subgraph size */
export function hubCaption(n) {
  return [n.label, ...(n.relations == null ? [] : [`${n.relations} relations`]), `${n.triples} triples`].join(" · ");
}
/* on the circle a hub shows only its domain; the full caption is in the tooltip */
export function caption(n) { return n.kind === "hub" ? String(n.label) : displayLabel(n); }
/* text and badges only when readable: personas, owners, hovered, matched and highlighted always */
export function showText(n, scale, lk) {
  if (n.type === "Persona" || n.owner || n.id === lk.hover || lk.matches.has(n.id) || (lk.highlight && lk.highlight.has(n.id))) return true;
  return scale >= (lk.big ? 1.5 : 0.9);
}
/* a predicate repeated on more than `max` arrows from or into one circle loses its per-arrow label */
export function markFans(links, max = 6) {
  const fan = new Map();
  for (const l of links) for (const k of [`${idOf(l.source)}|${l.predicate}`, `${idOf(l.target)}|${l.predicate}`]) fan.set(k, (fan.get(k) || 0) + 1);
  for (const l of links) l.hideLabel = fan.get(`${idOf(l.source)}|${l.predicate}`) > max || fan.get(`${idOf(l.target)}|${l.predicate}`) > max;
  return links;
}

function splitWords(s) { return String(s).replace(/([a-z])([A-Z])/g, "$1 $2").replace(/[_\n]/g, " "); }
function drawWrapped(ctx, text, x, y, maxWidth, fontSize) {
  const words = splitWords(text).split(" "), lines = [];
  let line = "";
  for (const w of words) {
    const probe = line ? line + " " + w : w;
    if (ctx.measureText(probe).width > maxWidth && line) { lines.push(line); line = w; } else { line = probe; }
  }
  if (line) lines.push(line);
  const shown = lines.slice(0, 3);
  if (lines.length > 3) shown[2] = shown[2].replace(/.?$/, "…");
  const widest = Math.max(...shown.map((ln) => ctx.measureText(ln).width));
  if (widest > maxWidth) { fontSize = fontSize * maxWidth / widest; ctx.font = `${fontSize}px sans-serif`; }
  const top = y - ((shown.length - 1) * fontSize) / 2;
  shown.forEach((ln, i) => ctx.fillText(ln, x, top + i * fontSize));
}
function nodeTooltip(n) {
  const box = (inner) => `<div style="background:#fff;color:#222;border:1px solid #ccc;padding:4px 6px;max-width:320px">${inner}</div>`;
  const props = Object.entries(n.props || {}).map(([k, v]) => `${esc(k)}: ${esc(v)}`).join("<br>");
  const hint = (n.owner ? `${n.more > 0 ? `<br>${n.more} more: click the orange badge` : ""}<br>Click to close this branch`
    : n.degree > 0 ? "<br>Click to open" : "") + "<br>Drag to move it with its branch";
  if (n.kind === "group") return box(`<b>${esc(n.label)}</b><br>Click to ${n.open ? "close" : "open"} ${n.members.length} ${esc(n.type)} items`);
  if (n.kind === "hub") return box(`<b>${esc(hubCaption(n))}</b><br>Click to open or close this domain<br>Drag to move it with its branch`);
  return box(`<b>${esc(displayLabel(n))}</b><br>${esc(n.type || "")} · ${esc(n.domain)} · ${esc((n.source || []).join("+"))}`
    + `<br><span style="color:#777">${esc(n.id)}</span>${props ? "<br>" + props : ""}${mapLink(n.props) ? "<br>Open map: click the pin" : ""}${hint}`);
}
function drawBadges(n, ctx, r, scale) {
  const disc = (b, fill, stroke) => { ctx.beginPath(); ctx.arc(b.x, b.y, b.br, 0, 2 * Math.PI); ctx.fillStyle = fill; ctx.fill(); ctx.lineWidth = 0.8; ctx.strokeStyle = stroke; ctx.stroke(); };
  if (n.kind === "group") {
    if (!n.open) { const b = { x: n.x + r * 0.75, y: n.y - r * 0.75, br: Math.max(4, 6 / scale) };
      disc(b, "#ffffff", "#888"); ctx.font = `${b.br * 1.05}px sans-serif`; ctx.fillStyle = "#222"; ctx.fillText(`+${n.degree}`, b.x, b.y); }
    return;
  }
  if (!n.owner && n.degree > 0) {
    const b = { x: n.x + r * 0.75, y: n.y - r * 0.75, br: Math.max(4, 6 / scale) };
    disc(b, "#ffffff", "#888");
    ctx.font = `${b.br * 1.05}px sans-serif`; ctx.fillStyle = "#222"; ctx.fillText(`+${n.degree}`, b.x, b.y);
  }
  const more = moreBadge(n, r, scale);
  if (more) {
    disc(more, "#fff7e0", "#b45309");
    ctx.font = `${more.br * 0.8}px sans-serif`; ctx.fillStyle = "#7c2d12"; ctx.fillText(`+${n.more}`, more.x, more.y);
  }
  const pin = pinBadge(n, r, scale);
  if (pin) {
    const u = pin.br / 6;
    disc(pin, "#ffffff", "#888");
    ctx.beginPath(); ctx.arc(pin.x, pin.y - u, 2.6 * u, Math.PI * 0.8, Math.PI * 0.2);
    ctx.lineTo(pin.x, pin.y + 3.6 * u); ctx.closePath(); ctx.fillStyle = "#d33"; ctx.fill();
    ctx.beginPath(); ctx.arc(pin.x, pin.y - u, 1 * u, 0, 2 * Math.PI); ctx.fillStyle = "#ffffff"; ctx.fill();
  }
}
function drawNode(n, ctx, scale) {
  const r = radiusOf(n);
  const dim = !!look.query && !look.matches.has(n.id);
  if (dim) { ctx.save(); ctx.globalAlpha = 0.25; }
  if (look.matches.has(n.id) || look.highlight.has(n.id)) {
    ctx.beginPath(); ctx.arc(n.x, n.y, r + 5, 0, 2 * Math.PI);
    ctx.lineWidth = 4; ctx.strokeStyle = "rgba(255,170,0,0.55)"; ctx.stroke();
  }
  const detailed = showText(n, scale, look);
  ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, 2 * Math.PI);
  ctx.fillStyle = detailed || (n.source || []).includes("private") ? nodeFill(n) : colorOf(n.domain);
  ctx.fill();
  ctx.lineWidth = n.owner || n.type === "Persona" || n.kind === "hub" ? 3 : 1.5; ctx.strokeStyle = colorOf(n.domain);
  if (n.kind === "group") ctx.setLineDash([4, 3]);
  ctx.stroke(); ctx.setLineDash([]);
  if (detailed) {
    const fontSize = Math.max(3, Math.min(11, r / 2.0));
    ctx.font = `${fontSize}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = "#222";
    drawWrapped(ctx, caption(n), n.x, n.y, r * 1.55, fontSize);
    drawBadges(n, ctx, r, scale);
  }
  if (dim) ctx.restore();
}
function linkMidpoint(l) {
  const s = l.source, t = l.target;
  if (typeof s !== "object" || typeof t !== "object") return null;
  if (s === t) return { x: s.x + radiusOf(s) * 0.6, y: s.y - radiusOf(s) - 9, angle: 0 };
  const T = 0.62, u = 1 - T, cp = l.__controlPoints;
  if (cp) return { x: u * u * s.x + 2 * u * T * cp[0] + T * T * t.x, y: u * u * s.y + 2 * u * T * cp[1] + T * T * t.y, angle: Math.atan2(t.y - s.y, t.x - s.x) };
  return { x: u * s.x + T * t.x, y: u * s.y + T * t.y, angle: Math.atan2(t.y - s.y, t.x - s.x) };
}
function drawLinkLabel(l, ctx, scale) {
  if (scale < 1.5 || l.hideLabel || linkDim(l)) return;
  const m = linkMidpoint(l);
  if (!m) return;
  const fontSize = Math.max(2.5, Math.min(8, 9 / Math.sqrt(scale)));
  ctx.font = `${fontSize}px sans-serif`;
  const w = ctx.measureText(l.predicate).width + 4, h = fontSize + 2;
  let angle = m.angle;
  if (angle > Math.PI / 2) angle -= Math.PI; else if (angle < -Math.PI / 2) angle += Math.PI;
  ctx.save(); ctx.translate(m.x, m.y); ctx.rotate(angle);
  ctx.fillStyle = "rgba(255,255,255,0.85)"; ctx.fillRect(-w / 2, -h / 2, w, h);
  ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = backgroundOnly(l) ? "#555" : linkColor(l);
  ctx.fillText(l.predicate, 0, 0); ctx.restore();
}
/* tree link: full strength (faint in a big view); any other relation is a light line */
export function linkStyle(l, big) {
  if (!l.tree) return { width: 0.4, alpha: 0.25 };
  return { width: big ? 0.5 : 1.2, alpha: big ? 0.35 : 1 };
}
/* Double-click guard: a double click is two clicks and the second would close what the first opened, so the second click of a
   pair on the same node within `gap` ms is ignored. Returns {double, last}; after a double `last` is reset so a third click starts over. */
export const DOUBLE_MS = 300;
export function tap(last, id, now, gap = DOUBLE_MS) {
  if (last && last.id === id && now - last.t <= gap) return { double: true, last: null };
  return { double: false, last: { id, t: now } };
}
/* camera that fits `box` ({x:[min,max], y:[min,max]}) into a w*h view whose right `inset` px are covered by overlays */
export function fitCamera(box, w, h, inset = 0, pad = 40) {
  const bw = Math.max(box.x[1] - box.x[0], 1), bh = Math.max(box.y[1] - box.y[0], 1);
  const free = Math.max(w - inset, 1);
  const zoom = Math.max(Math.min((free - 2 * pad) / bw, (h - 2 * pad) / bh), 0.01);
  return { zoom, x: (box.x[0] + box.x[1]) / 2 + inset / (2 * zoom), y: (box.y[0] + box.y[1]) / 2 };
}
/* the force-graph instance with fixed positions (no forces); `on` = {click(n) selects and opens/closes, more(n), drag(n), dragEnd(n), inset() = px of the view covered by overlays} */
export function buildMap(el, on) {
  let lastTap = null;
  const g = ForceGraph()(el)
    .backgroundColor(BG).nodeId("id").nodeVal(radiusOf).nodeLabel(nodeTooltip)
    .nodeCanvasObject(drawNode)
    .nodePointerAreaPaint((n, color, ctx, scale) => {
      const r = radiusOf(n), s = scale || 1;
      ctx.fillStyle = color;
      ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, 2 * Math.PI); ctx.fill();
      for (const b of [pinBadge(n, r, s), moreBadge(n, r, s)]) if (b) { ctx.beginPath(); ctx.arc(b.x, b.y, b.br, 0, 2 * Math.PI); ctx.fill(); }
    })
    .linkColor((l) => (linkDim(l) ? "rgba(150,150,150,0.2)" : withAlpha(linkColor(l), linkStyle(l, look.big).alpha)))
    .linkWidth((l) => linkStyle(l, look.big).width)
    .linkDirectionalArrowLength(() => (look.big ? 0 : 6)).linkDirectionalArrowRelPos(1)
    .linkCurvature((l) => (l.source === l.target ? 0.7 : l.tree ? 0 : 0.2))
    .linkLineDash((l) => (privateOnly(l) ? [4, 2] : null))
    .linkLabel((l) => `${esc(l.predicate)} · ${esc(l.domain)}`)
    .linkCanvasObjectMode(() => "after")
    .linkCanvasObject(drawLinkLabel);
  g.onNodeClick((n, ev) => {
    const gc = ev && g.screen2GraphCoords(ev.offsetX, ev.offsetY), r = radiusOf(n), z = g.zoom();
    if (gc && badgeHit(n, r, gc.x, gc.y, z)) { window.open(mapLink(n.props), "_blank", "noopener"); return; }
    if (gc && hitBadge(moreBadge(n, r, z), gc.x, gc.y)) { on.more(n); return; }
    const t = tap(lastTap, n.id, Date.now());
    lastTap = t.last;
    if (!t.double) on.click(n);   // the second click of a double click is ignored: it would close the branch the first one opened
  });
  g.onNodeHover((n) => { look.hover = n ? n.id : null; });
  g.onNodeDrag((n) => { if (on.drag) on.drag(n); }).onNodeDragEnd((n) => { if (on.dragEnd) on.dragEnd(n); }).enableNodeDrag(!!on.drag);
  g.cooldownTicks(1).warmupTicks(0)   // positions are fixed; one tick still fires onEngineStop for the pending fit
    .onEngineStop(() => { if (look.fit && el.clientWidth > 0) { look.fit = false; g.fitView(300); } });   // a hidden canvas has no size: keep the fit pending
  g.d3Force("charge", null); g.d3Force("collide", null); g.d3Force("center", null);
  g.d3Force("link").strength(0);   // the link force also resolves link ids into node objects, so it stays, with no pull
  /* fit the drawing into the part of the view the overlays leave free */
  g.fitView = (ms = 400, pad = 40) => {
    const box = g.getGraphBbox();
    if (!box) return;
    const c = fitCamera(box, el.clientWidth, el.clientHeight, on.inset ? on.inset() : 0, pad);
    g.zoom(c.zoom, ms); g.centerAt(c.x, c.y, ms);
  };
  return g;
}
