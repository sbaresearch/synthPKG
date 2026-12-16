/* Timeline tab: one lane per domain, bars for intervals, ticks for instants, count bubbles where ticks crowd. */
import { colorOf, esc } from "./graph.js";

export const DAY = 864e5;
export const LANE_H = 28, LABEL_W = 110, AXIS_H = 24, CELL_PX = 4;

/* ISO date or datetime -> ms, read as UTC when no zone is given; NaN for anything else (e.g. --08-19) */
export function parseTime(s) {
  if (typeof s !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(s)) return NaN;
  const z = s.length === 10 ? s + "T00:00:00Z" : /([zZ]|[+-]\d\d:\d\d)$/.test(s) ? s : s + "Z";
  return Date.parse(z);
}
/* items with numeric t0/t1 (t1 = t0 for instants); unparsable ones dropped */
export function prepare(items) {
  const out = [];
  for (const it of items) {
    const t0 = parseTime(it.start);
    if (Number.isNaN(t0)) continue;
    const t1 = it.end ? parseTime(it.end) : t0;
    const ok = !Number.isNaN(t1) && t1 > t0;
    out.push({ ...it, t0, t1: ok ? t1 : t0, bar: !!it.end && ok });
  }
  return out;
}
/* lanes in the given domain order, empty lanes dropped; domains missing from the order go last, sorted */
export function lanes(items, order) {
  const by = new Map();
  for (const it of items) { if (!by.has(it.domain)) by.set(it.domain, []); by.get(it.domain).push(it); }
  const doms = [...order.filter((d) => by.has(d)), ...[...by.keys()].filter((d) => !order.includes(d)).sort()];
  return doms.map((d) => ({ domain: d, items: by.get(d) }));
}
/* whole span with a 2 % margin; never less than one day, centred on the items */
export function extent(items) {
  if (!items.length) { const t0 = Date.UTC(2024, 0, 1); return { t0, t1: t0 + DAY }; }
  let a = Infinity, b = -Infinity;
  for (const it of items) { a = Math.min(a, it.t0); b = Math.max(b, it.t1); }
  if (b - a < DAY) { const mid = (a + b) / 2; return { t0: mid - DAY / 2, t1: mid + DAY / 2 }; }
  const m = (b - a) * 0.02;
  return { t0: a - m, t1: b + m };
}
export function clampView(v, full) {
  const span = Math.min(v.t1 - v.t0, full.t1 - full.t0);
  let t0 = Math.max(v.t0, full.t0);
  if (t0 + span > full.t1) t0 = full.t1 - span;
  return { t0, t1: t0 + span };
}
/* zoom by factor around fraction f of the width; span stays between one day and the full extent */
export function zoomAt(view, factor, f, full) {
  const span = Math.min(full.t1 - full.t0, Math.max(DAY, (view.t1 - view.t0) * factor));
  const at = view.t0 + (view.t1 - view.t0) * f;
  return clampView({ t0: at - span * f, t1: at - span * f + span }, full);
}
export function zoomTo(a, b, full) {
  const pad = Math.max(DAY / 2, (b - a) * 0.1);
  return clampView({ t0: a - pad, t1: b + pad }, full);
}
export function panBy(view, frac, full) {
  const d = (view.t1 - view.t0) * frac;
  return clampView({ t0: view.t0 + d, t1: view.t1 + d }, full);
}
/* instants of one lane grouped per `cell`-pixel column: count 1 = tick, more = bubble */
export function bucketize(instants, view, width, cell = CELL_PX) {
  const span = view.t1 - view.t0, cells = new Map();
  for (const it of instants) {
    if (it.t0 < view.t0 || it.t0 > view.t1) continue;
    const x = (it.t0 - view.t0) / span * width, k = Math.floor(x / cell);
    if (!cells.has(k)) cells.set(k, { x: 0, count: 0, items: [] });
    const c = cells.get(k); c.items.push(it); c.count++; c.x += x;
  }
  return [...cells.values()].map((c) => ({ x: c.x / c.count, count: c.count, items: c.items })).sort((a, b) => a.x - b.x);
}
/* a bubble can be pulled apart by zooming only if its items differ in time and the view is wider than one day */
export function splittable(bucket, view) {
  return view.t1 - view.t0 > DAY && bucket.items.some((it) => it.t0 !== bucket.items[0].t0);
}
const LIST_MAX = 8;
const fmt = (c, unit) => { const s = new Date(c).toISOString(); return unit === "year" ? s.slice(0, 4) : unit === "month" || unit === "quarter" ? s.slice(0, 7) : s.slice(0, 10); };
/* axis labels at least 80 px apart: day, week, month, quarter or year */
export function axisTicks(view, width) {
  const span = view.t1 - view.t0, perPx = span / width;
  const units = [["day", DAY], ["week", 7 * DAY], ["month", 30.44 * DAY], ["quarter", 91.3 * DAY], ["year", 365.25 * DAY]];
  const [unit] = units.find(([, ms]) => ms / perPx >= 80) || units[units.length - 1];
  const d = new Date(view.t0);
  let c = unit === "year" ? Date.UTC(d.getUTCFullYear(), 0, 1)
    : unit === "day" || unit === "week" ? Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate())
    : Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1);
  const out = [];
  while (c <= view.t1 && out.length < 200) {
    if (c >= view.t0) out.push({ x: (c - view.t0) / span * width, label: fmt(c, unit) });
    const e = new Date(c);
    c = unit === "day" ? c + DAY : unit === "week" ? c + 7 * DAY
      : unit === "month" ? Date.UTC(e.getUTCFullYear(), e.getUTCMonth() + 1, 1)
      : unit === "quarter" ? Date.UTC(e.getUTCFullYear(), e.getUTCMonth() + 3, 1)
      : Date.UTC(e.getUTCFullYear() + 1, 0, 1);
  }
  return out;
}
const isPrivate = (it) => !(it.source || []).includes("observed");

/* the lane canvas inside `root` (a <canvas> and a .tip); on.pick(item) on click */
export function createTimeline(root, on) {
  const canvas = root.querySelector("canvas"), tip = root.querySelector(".tip"), pop = root.querySelector(".pop"), ctx = canvas.getContext("2d");
  let all = [], laneList = [], full = extent([]), view = full, hits = [], drag = null;
  const plotW = () => Math.max(1, canvas.clientWidth - LABEL_W - 8);
  const xOf = (t) => LABEL_W + (t - view.t0) / (view.t1 - view.t0) * plotW();
  function resize() {
    const r = root.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, r.width * dpr); canvas.height = Math.max(1, r.height * dpr);
    canvas.style.width = `${r.width}px`; canvas.style.height = `${r.height}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    draw();
  }
  function setItems(items, order) { hidePop(); all = prepare(items); laneList = lanes(all, order); full = extent(all); view = full; draw(); }
  function draw() {
    const W = canvas.clientWidth, H = canvas.clientHeight, w = plotW();
    ctx.fillStyle = "#ffffff"; ctx.fillRect(0, 0, W, H);
    hits = [];
    ctx.font = "11px sans-serif"; ctx.textBaseline = "middle";
    for (const t of axisTicks(view, w)) {
      const x = LABEL_W + t.x;
      ctx.strokeStyle = "#eef0f3"; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(x, AXIS_H); ctx.lineTo(x, H); ctx.stroke();
      ctx.fillStyle = "#8a919a"; ctx.textAlign = "center"; ctx.fillText(t.label, x, AXIS_H / 2);
    }
    laneList.forEach((lane, i) => {
      const y = AXIS_H + i * LANE_H, mid = y + LANE_H / 2, color = colorOf(lane.domain);
      ctx.fillStyle = i % 2 ? "#fafbfc" : "#ffffff"; ctx.fillRect(LABEL_W, y, w, LANE_H);
      ctx.fillStyle = color; ctx.textAlign = "left"; ctx.font = "11px sans-serif"; ctx.fillText(lane.domain, 8, mid);
      ctx.save(); ctx.beginPath(); ctx.rect(LABEL_W, y, w, LANE_H); ctx.clip();
      for (const it of lane.items) {
        if (!it.bar || it.t1 < view.t0 || it.t0 > view.t1) continue;
        const x0 = xOf(it.t0), x1 = Math.max(x0 + 2, xOf(it.t1));
        ctx.globalAlpha = 0.55; ctx.fillStyle = color; ctx.fillRect(x0, mid - 5, x1 - x0, 10); ctx.globalAlpha = 1;
        ctx.setLineDash(isPrivate(it) ? [4, 2] : []); ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.strokeRect(x0, mid - 5, x1 - x0, 10); ctx.setLineDash([]);
        hits.push({ x0, x1, y0: mid - 6, y1: mid + 6, item: it });
      }
      for (const b of bucketize(lane.items.filter((it) => !it.bar), view, w)) {
        const x = LABEL_W + b.x;
        if (b.count === 1) {
          ctx.setLineDash(isPrivate(b.items[0]) ? [2, 2] : []); ctx.strokeStyle = color; ctx.lineWidth = 2;
          ctx.beginPath(); ctx.moveTo(x, mid - 8); ctx.lineTo(x, mid + 8); ctx.stroke(); ctx.setLineDash([]);
          hits.push({ x0: x - 3, x1: x + 3, y0: mid - 9, y1: mid + 9, item: b.items[0] });
        } else {
          const r = Math.min(LANE_H / 2 - 2, 4 + Math.log2(b.count) * 2);
          ctx.beginPath(); ctx.arc(x, mid, r, 0, 2 * Math.PI); ctx.fillStyle = color; ctx.fill();
          ctx.fillStyle = "#ffffff"; ctx.textAlign = "center"; ctx.font = "9px sans-serif"; ctx.fillText(String(b.count), x, mid);
          hits.push({ x0: x - r, x1: x + r, y0: mid - r, y1: mid + r, bucket: b });
        }
      }
      ctx.restore();
    });
  }
  function hidePop() { pop.hidden = true; pop.replaceChildren(); }
  function showPop(bucket, x, y) {
    const items = [...bucket.items].sort((a, b) => a.t0 - b.t0 || String(a.label).localeCompare(String(b.label)));
    pop.replaceChildren();
    for (const it of items) {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = `${it.label} · ${it.start.slice(0, 10)}`;
      b.onclick = () => { hidePop(); on.pick(it); };
      pop.appendChild(b);
    }
    pop.style.left = `${Math.min(x + 12, Math.max(0, canvas.clientWidth - 260))}px`; pop.style.top = `${y + 12}px`; pop.hidden = false; pop.scrollTop = 0;
  }
  const hitAt = (x, y) => hits.find((h) => x >= h.x0 && x <= h.x1 && y >= h.y0 && y <= h.y1) || null;
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault(); hidePop();
    const f = Math.min(1, Math.max(0, (e.offsetX - LABEL_W) / plotW()));
    view = zoomAt(view, e.deltaY > 0 ? 1.25 : 0.8, f, full); draw();
  }, { passive: false });
  canvas.addEventListener("mousedown", (e) => { hidePop(); drag = { x: e.offsetX, moved: false }; });
  window.addEventListener("mouseup", (e) => {
    if (!drag) return;
    const d = drag; drag = null;
    if (d.moved || e.target !== canvas) return;
    const h = hitAt(e.offsetX, e.offsetY);
    if (h && h.item) on.pick(h.item);
    else if (h && h.bucket && !splittable(h.bucket, view)) showPop(h.bucket, e.offsetX, e.offsetY);
    else if (h && h.bucket) { const ts = h.bucket.items.map((it) => it.t0); view = zoomTo(Math.min(...ts), Math.max(...ts), full); draw(); }
  });
  canvas.addEventListener("mousemove", (e) => {
    if (drag) {
      const dx = e.offsetX - drag.x;
      if (Math.abs(dx) > 2) { drag.moved = true; view = panBy(view, -dx / plotW(), full); drag.x = e.offsetX; draw(); }
      return;
    }
    const h = hitAt(e.offsetX, e.offsetY);
    if (!h) { tip.hidden = true; canvas.style.cursor = "default"; return; }
    canvas.style.cursor = "pointer";
    tip.innerHTML = h.item ? `<b>${esc(h.item.label)}</b><br>${esc(h.item.start)}${h.item.end ? " – " + esc(h.item.end) : ""}`
      : splittable(h.bucket, view) ? `${h.bucket.count} items · click to zoom`
      : `${h.bucket.items.slice(0, LIST_MAX).map((it) => esc(it.label)).join("<br>")}${h.bucket.count > LIST_MAX ? `<br>+${h.bucket.count - LIST_MAX} more` : ""}<br><i>click to list</i>`;
    tip.style.left = `${e.offsetX + 12}px`; tip.style.top = `${e.offsetY + 12}px`; tip.hidden = false;
  });
  canvas.addEventListener("mouseleave", () => { tip.hidden = true; });
  const centre = (h) => ({ x: (h.x0 + h.x1) / 2, y: (h.y0 + h.y1) / 2 });
  return {
    setItems, resize, popItems: () => (pop.hidden ? [] : [...pop.children].map((b) => b.textContent)),
    itemPoint: (id) => { const h = hits.find((x) => x.item && x.item.id === id); return h ? centre(h) : null; },
    visibleItems: () => hits.filter((h) => h.item).map((h) => ({ id: h.item.id, label: h.item.label, ...centre(h) })),
    get view() { return view; },
  };
}
