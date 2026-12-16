/* Finance view (Analysis tab): spending per category per month (stacked uPlot bars), income versus spending (lines,
   x-synced), a sortable merchant table and a salary strip with job changes. uPlot is vendored as window.uPlot. */
import * as api from "./api.js";
import { esc } from "./graph.js";

export const PALETTE = ["#2563eb", "#ff7f00", "#4daf4a", "#e41a1c", "#984ea3", "#a65628", "#17becf", "#b5a600", "#888888"];
export const TOP_CATEGORIES = 8;

/* categories by total (largest first), the tail folded into "other"; each with raw values and its cumulative top.
   Returned in draw order: the largest cumulative first, so smaller stacks paint over it. */
export function stackCategories(byCategory, top = TOP_CATEGORIES) {
  const total = (c) => c.values.reduce((a, b) => a + b, 0);
  const sorted = [...byCategory].sort((a, b) => total(b) - total(a) || a.category.localeCompare(b.category));
  let keep = sorted.slice(0, top);
  const rest = sorted.slice(top);
  if (rest.length) keep = [...keep, { category: "other", values: rest[0].values.map((_, i) => rest.reduce((s, c) => s + c.values[i], 0)) }];
  const run = keep.length ? keep[0].values.map(() => 0) : [];
  const stacked = keep.map((c, k) => {
    c.values.forEach((v, i) => { run[i] += v; });
    return { category: c.category, color: PALETTE[k % PALETTE.length], raw: c.values, top: [...run] };
  });
  return stacked.reverse();
}
/* merchants sorted by "count" or "sum", descending, ties by name */
export function sortMerchants(list, key) {
  return [...list].sort((a, b) => b[key] - a[key] || a.name.localeCompare(b.name));
}
export const monthSeconds = (months) => months.map((m) => Date.parse(`${m}-01T00:00:00Z`) / 1000);
export const money = (v) => v.toLocaleString("en-US", { maximumFractionDigits: 0 });

export function merchantsHtml(list, key) {
  return `<table class="grid finance-merchants"><tr><th>Merchant</th><th>Category</th><th data-sort="count">Count${key === "count" ? " ▼" : ""}</th>`
    + `<th data-sort="sum">Sum${key === "sum" ? " ▼" : ""}</th></tr>`
    + sortMerchants(list, key).map((m) => `<tr data-id="${esc(m.id)}"><td>${esc(m.name)}</td><td>${esc(m.category)}</td><td>${m.count}</td><td>${money(m.sum)}</td></tr>`).join("")
    + "</table>";
}
/* salary deposits as dots on a time axis, job changes as vertical lines; positions from the first to the last date */
export function salaryStripSvg(salary, jobChanges, width = 720) {
  const days = [...salary.map((s) => s.date), ...jobChanges.map((j) => j.date)].map((d) => Date.parse(d + "T00:00:00Z"));
  if (!days.length) return '<p class="odd-empty">No salary deposits.</p>';
  const a = Math.min(...days), b = Math.max(...days), x = (d) => 10 + ((Date.parse(d + "T00:00:00Z") - a) / Math.max(1, b - a)) * (width - 20);
  const dots = salary.map((s) => `<circle cx="${x(s.date).toFixed(1)}" cy="20" r="4" fill="#4daf4a"><title>${esc(s.date)}: ${money(s.amount)}</title></circle>`).join("");
  const lines = jobChanges.map((j) => `<line x1="${x(j.date).toFixed(1)}" x2="${x(j.date).toFixed(1)}" y1="4" y2="36" stroke="#984ea3" stroke-dasharray="3 2"><title>job change ${esc(j.date)}</title></line>`).join("");
  return `<svg class="finance-salary" width="${width}" height="40" role="img" aria-label="salary deposits">${lines}${dots}</svg>`;
}

/* the live uPlot instances of the last render; destroyed at the next one so listeners and the sync registry do not grow */
const instances = [];
export const chartCount = () => instances.length;
function destroyCharts() { while (instances.length) instances.pop().destroy(); }

export const view = {
  load: (persona, sources) => api.getFinance(persona, sources),
  render(root, data, pick) {
    destroyCharts();
    const uPlot = window.uPlot;
    if (!data.months.length) { root.innerHTML = '<p class="odd-empty">No dated transactions.</p>'; return; }
    root.innerHTML = '<h3 class="sec-title">Spending per category</h3><div class="finance-stack"></div>'
      + '<h3 class="sec-title">Income and spending</h3><div class="finance-lines"></div>'
      + `<h3 class="sec-title">Salary and job changes</h3>${salaryStripSvg(data.salary, data.job_changes)}`
      + '<h3 class="sec-title">Top merchants</h3><div class="finance-table"></div>';
    const xs = monthSeconds(data.months), width = Math.max(320, root.clientWidth - 32 || 800);
    const stack = stackCategories(data.by_category);
    const bars = uPlot.paths.bars({ size: [0.8, 40] });
    instances.push(new uPlot({
      width, height: 220, cursor: { sync: { key: "finance" } }, scales: { x: { time: true } },
      series: [{}, ...stack.map((s) => ({ label: s.category, fill: s.color, stroke: s.color, paths: bars, points: { show: false },
                                         value: (u, v, si, i) => (i == null ? "–" : money(s.raw[i])) }))],
    }, [xs, ...stack.map((s) => s.top)], root.querySelector(".finance-stack")));
    instances.push(new uPlot({
      width, height: 180, cursor: { sync: { key: "finance" } }, scales: { x: { time: true } },
      series: [{}, { label: "income", stroke: "#4daf4a", width: 2 }, { label: "spending", stroke: "#e41a1c", width: 2 }],
    }, [xs, data.income, data.spending], root.querySelector(".finance-lines")));
    let key = "count";
    const table = root.querySelector(".finance-table");
    const draw = () => {
      table.innerHTML = merchantsHtml(data.merchants, key);
      table.querySelectorAll("th[data-sort]").forEach((th) => { th.onclick = () => { key = th.dataset.sort; draw(); }; });
      table.querySelectorAll("tr[data-id]").forEach((tr) => { tr.onclick = () => pick({ id: tr.dataset.id, label: tr.cells[0].textContent }); });
    };
    draw();
  },
};
