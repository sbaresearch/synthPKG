/* Sensors view (Analysis tab): before/during/after table on top, one uPlot chart per property below, synced on x,
   with a translucent band per activity interval. uPlot is vendored as window.uPlot. */
import * as api from "./api.js";
import { esc, withAlpha } from "./graph.js";

export const KINDS = ["gym", "sports_purchase", "trip", "sick_leave", "condition_phase"];
export const KIND_LABELS = { gym: "Gym day", sports_purchase: "Sports purchase", trip: "Trip", sick_leave: "Sick leave", condition_phase: "Condition phase" };
export const KIND_COLORS = { gym: "#984ea3", sports_purchase: "#ff7f00", trip: "#f781bf", sick_leave: "#e41a1c", condition_phase: "#a65628" };
export const PRIVATE_KINDS = new Set(["sick_leave", "condition_phase"]);
export const CHART_PROPERTIES = ["steps", "sleep", "resting_hr", "weight"];
export const DAY_S = 86400;

/* "↑" / "↓" when during differs from before by more than 10 %, else "" (also when either is missing) */
export function arrow(before, during) {
  if (before == null || during == null) return "";
  if (before === 0) return during > 0 ? "↑" : during < 0 ? "↓" : "";
  const r = (during - before) / Math.abs(before);
  return r > 0.1 ? "↑" : r < -0.1 ? "↓" : "";
}
export const fmt = (v) => (v == null ? "–" : Math.abs(v) >= 100 ? String(Math.round(v)) : String(Math.round(v * 100) / 100));
/* rows in KINDS order, columns: chart properties first (in CHART_PROPERTIES order) then the rest sorted */
export function summaryTable(summary) {
  const props = [...new Set(summary.map((r) => r.property))]
    .sort((a, b) => ((CHART_PROPERTIES.indexOf(a) + 1 || 99) - (CHART_PROPERTIES.indexOf(b) + 1 || 99)) || a.localeCompare(b));
  const kinds = KINDS.filter((k) => summary.some((r) => r.kind === k));
  const at = new Map(summary.map((r) => [`${r.kind}|${r.property}`, r]));
  return { properties: props, rows: kinds.map((kind) => ({ kind, cells: props.map((p) => {
    const r = at.get(`${kind}|${p}`);
    return r ? { ...r, arrow: arrow(r.before, r.during) } : null;
  }) })) };
}
export function summaryHtml(summary) {
  const t = summaryTable(summary);
  if (!t.rows.length) return '<p class="odd-empty">No activity intervals to compare.</p>';
  const head = `<tr><th>Activity</th>${t.properties.map((p) => `<th>${esc(p)}<br><span class="hint">before · during · after</span></th>`).join("")}</tr>`;
  const body = t.rows.map((row) => `<tr><td>${esc(KIND_LABELS[row.kind] || row.kind)} <span class="hint">n=${row.cells.find(Boolean).n}</span></td>`
    + row.cells.map((c) => (c ? `<td>${fmt(c.before)} · <b>${fmt(c.during)}${c.arrow}</b> · ${fmt(c.after)}</td>` : "<td>–</td>")).join("") + "</tr>").join("");
  return `<table class="grid sensors-summary">${head}${body}</table>`;
}
/* intervals covering epoch day d (inclusive ends) */
export function intervalsAt(intervals, d) {
  return intervals.filter((i) => i.d0 <= d && d <= i.d1);
}
const epochDay = (iso) => Math.floor(Date.parse(iso + "T00:00:00Z") / 864e5);
export function prepareIntervals(intervals) { return intervals.map((i) => ({ ...i, d0: epochDay(i.start), d1: epochDay(i.end) })); }

function bandsPlugin(intervals) {
  return { hooks: { draw: [(u) => {
    const { ctx, bbox } = u;
    ctx.save();
    for (const i of intervals) {
      const x0 = u.valToPos(i.d0 * DAY_S, "x", true), x1 = u.valToPos((i.d1 + 1) * DAY_S, "x", true);
      if (x1 < bbox.left || x0 > bbox.left + bbox.width) continue;
      ctx.fillStyle = withAlpha(KIND_COLORS[i.kind], 0.18);
      ctx.fillRect(x0, bbox.top, Math.max(1, x1 - x0), bbox.height);
      if (PRIVATE_KINDS.has(i.kind)) {
        ctx.setLineDash([4, 3]); ctx.strokeStyle = KIND_COLORS[i.kind]; ctx.lineWidth = 1;
        ctx.strokeRect(x0, bbox.top, Math.max(1, x1 - x0), bbox.height); ctx.setLineDash([]);
      }
    }
    ctx.restore();
  }] } };
}

/* the live uPlot instances of the last render; destroyed at the next one so listeners and the sync registry do not grow */
const instances = [];
export const chartCount = () => instances.length;
function destroyCharts() { while (instances.length) instances.pop().destroy(); }

export const view = {
  load: (persona, sources) => api.getSensors(persona, sources),
  render(root, data, pick) {
    destroyCharts();
    const uPlot = window.uPlot;
    const intervals = prepareIntervals(data.intervals);
    const legend = KINDS.filter((k) => intervals.some((i) => i.kind === k)).map((k) =>
      `<span><span class="swatch" style="background:${KIND_COLORS[k]}"></span> ${esc(KIND_LABELS[k])}${PRIVATE_KINDS.has(k) ? " (private)" : ""}</span>`).join(" ");
    root.innerHTML = summaryHtml(data.summary) + `<p class="hint sensors-legend">${legend}</p><div class="sensors-tip hint">&nbsp;</div><div class="sensors-charts"></div>`;
    const tip = root.querySelector(".sensors-tip"), holder = root.querySelector(".sensors-charts");
    const series = CHART_PROPERTIES.map((p) => data.series.find((s) => s.property === p)).filter(Boolean);
    if (!series.length) { holder.innerHTML = '<p class="odd-empty">No daily sensor series.</p>'; return; }
    const xs = series.flatMap((s) => s.points.map((pt) => pt[0]));
    const x0 = Math.min(...xs) * DAY_S, x1 = (Math.max(...xs) + 1) * DAY_S;
    const width = Math.max(320, holder.clientWidth || root.clientWidth || 800);
    for (const s of series) {
      const div = document.createElement("div");
      holder.appendChild(div);
      const u = new uPlot({
        title: `${s.property} (${s.unit})`, width, height: 170, plugins: [bandsPlugin(intervals)],
        cursor: { sync: { key: "sensors" }, drag: { x: true, y: false } },
        scales: { x: { time: true } },
        series: [{}, { label: s.property, stroke: "#2563eb", width: 1, points: { show: false } }],
        hooks: {
          setCursor: [(self) => {
            const i = self.cursor.idx;
            if (i == null) return;
            const d = self.data[0][i] / DAY_S, here = intervalsAt(intervals, d).map((b) => b.label).join(", ");
            tip.textContent = `${new Date(d * 864e5).toISOString().slice(0, 10)} · ${s.property} ${fmt(self.data[1][i])} ${s.unit}${here ? " · " + here : ""}`;
          }],
        },
      }, [s.points.map((pt) => pt[0] * DAY_S), s.points.map((pt) => pt[1])], div);
      u.over.addEventListener("click", () => {
        if (u.select.width > 0) return;   // the end of a drag-zoom
        const d = Math.floor(u.posToVal(u.cursor.left, "x") / DAY_S), hit = intervalsAt(intervals, d)[0];
        if (hit) pick({ id: hit.id, label: hit.label });
      });
      instances.push(u);
    }
    for (const u of instances) u.setScale("x", { min: x0, max: x1 });
  },
};
