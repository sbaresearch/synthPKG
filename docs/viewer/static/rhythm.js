/* Rhythm view (Analysis tab): weekday x hour heatmaps for calls and events, weekday bars for messages, visits and
   transactions, each headed by its total and busiest slot. Hand-drawn canvas and HTML, no library. */
import * as api from "./api.js";
import { esc } from "./graph.js";

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
export const CELL = 18, LEFT = 36, TOP = 16;
const LOW = [241, 245, 249], HIGH = [29, 78, 216];

export function heatMax(grid) { return Math.max(0, ...grid.flat()); }
/* sequential ramp from light grey (0) to blue (max); white when the grid is empty */
export function heatColor(count, max) {
  if (!max || !count) return max ? `rgb(${LOW.join(",")})` : "#ffffff";
  const f = Math.sqrt(count / max);
  return `rgb(${LOW.map((l, i) => Math.round(l + (HIGH[i] - l) * f)).join(",")})`;
}
const hh = (h) => `${String(h).padStart(2, "0")}:00`;
export function peakText(kind, peak) {
  if (!peak) return `no ${kind}`;
  return peak.hour == null ? `busiest: ${DAYS[peak.weekday]}, ${peak.count} ${kind}` : `busiest: ${DAYS[peak.weekday]} ${hh(peak.hour)}, ${peak.count} ${kind}`;
}
/* canvas pixel -> {weekday, hour} or null */
export function cellAt(x, y) {
  const hour = Math.floor((x - LEFT) / CELL), weekday = Math.floor((y - TOP) / CELL);
  return hour >= 0 && hour < 24 && weekday >= 0 && weekday < 7 ? { weekday, hour } : null;
}

function drawHeat(canvas, grid) {
  const dpr = window.devicePixelRatio || 1, w = LEFT + 24 * CELL, h = TOP + 7 * CELL;
  canvas.width = w * dpr; canvas.height = h * dpr; canvas.style.width = `${w}px`; canvas.style.height = `${h}px`;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.font = "10px system-ui, sans-serif"; ctx.fillStyle = "#4b5563";
  for (let hr = 0; hr < 24; hr += 3) ctx.fillText(String(hr), LEFT + hr * CELL + 2, TOP - 4);
  const max = heatMax(grid);
  grid.forEach((row, wd) => {
    ctx.fillStyle = "#4b5563"; ctx.fillText(DAYS[wd], 2, TOP + wd * CELL + 13);
    row.forEach((c, hr) => { ctx.fillStyle = heatColor(c, max); ctx.fillRect(LEFT + hr * CELL, TOP + wd * CELL, CELL - 1, CELL - 1); });
  });
}
function barsHtml(d) {
  const max = Math.max(1, ...d.counts);
  return '<div class="rhythm-bars">' + d.counts.map((c, i) =>
    `<div class="rhythm-bar" title="${DAYS[i]}: ${c}"><span style="height:${Math.round((60 * c) / max)}px"></span><em>${DAYS[i]}</em></div>`).join("") + "</div>";
}

export const view = {
  load: (persona, sources) => api.getRhythm(persona, sources),
  render(root, data) {
    root.innerHTML = data.hourly.map((h, i) => `<section class="rhythm-row"><h3 class="sec-title">${esc(h.kind)} · ${h.total} · ${esc(peakText(h.kind, h.peak))}</h3>`
      + `<canvas class="rhythm-heat" data-i="${i}"></canvas><div class="hint rhythm-tip">&nbsp;</div></section>`).join("")
      + data.daily.map((d) => `<section class="rhythm-row"><h3 class="sec-title">${esc(d.kind)} · ${d.total} · ${esc(peakText(d.kind, d.peak))}</h3>${barsHtml(d)}</section>`).join("");
    root.querySelectorAll("canvas.rhythm-heat").forEach((c) => {
      const h = data.hourly[Number(c.dataset.i)], tip = c.nextElementSibling;
      drawHeat(c, h.grid);
      c.onmousemove = (e) => {
        const r = c.getBoundingClientRect(), at = cellAt(e.clientX - r.left, e.clientY - r.top);
        tip.textContent = at ? `${DAYS[at.weekday]} ${hh(at.hour)}: ${h.grid[at.weekday][at.hour]} ${h.kind}` : " ";
      };
    });
  },
};
