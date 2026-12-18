/* Exposure view (Analysis tab): the benchmark questions answered from the observed data versus observed + private,
   grouped by verdict, and the private facts that observed entities were derived from. */
import * as api from "./api.js";
import { esc, localName } from "./graph.js";

export const VERDICTS = ["exposed", "partial", "hidden", "empty", "error"];
export const VERDICT_TEXT = { exposed: "observed answer equals the full answer", partial: "observed answer is incomplete or differs",
  hidden: "only the private data answers", empty: "no answer in either", error: "the query failed" };

export function groupByVerdict(questions) {
  return VERDICTS.map((v) => ({ verdict: v, items: questions.filter((q) => q.verdict === v) })).filter((g) => g.items.length);
}
/* selector label, e.g. "Exposure (3 exposed · 1 hidden)"; zero counts left out */
export function exposureLabel(counts) {
  const parts = VERDICTS.filter((v) => counts[v]).map((v) => `${counts[v]} ${v}`);
  return parts.length ? `Exposure (${parts.join(" · ")})` : "Exposure";
}
/* at most `max` rows, IRIs shortened to their local name */
export function rowsText(rows, max = 3) {
  if (!rows.length) return "–";
  const cell = (v) => (v == null ? "" : /^https?:\/\//.test(v) ? localName(v) : v);
  const shown = rows.slice(0, max).map((r) => r.map(cell).join(", ")).join("; ");
  return rows.length > max ? `${shown} … (+${rows.length - max})` : shown;
}
export function exposureHtml(data) {
  if (!data.available) return '<p class="notice">No benchmark annotations: dataset.nq is missing from the output folder.</p>';
  if (!data.questions.length) return '<p class="odd-empty">No benchmark questions for this persona.</p>';
  let h = "";
  for (const g of groupByVerdict(data.questions)) {
    h += `<section class="exposure-group"><h3 class="sec-title">${esc(g.verdict)} <span class="hint">${g.items.length} · ${esc(VERDICT_TEXT[g.verdict])}</span></h3>`
      + '<table class="grid exposure-table"><tr><th>Question</th><th>Domain</th><th>Observed answer</th><th>Full answer</th><th>Entities</th></tr>'
      + g.items.map((q) => `<tr${q.message ? ` title="${esc(q.message)}"` : ""}><td>${esc(q.question)}</td><td>${esc(q.domain)}</td>`
        + `<td>${esc(rowsText(q.observed))}</td><td>${esc(rowsText(q.full))}</td>`
        + `<td>${q.entities.map((e) => `<button type="button" class="link exposure-entity" data-id="${esc(e)}">${esc(localName(e))}</button>`).join(" ")}</td></tr>`).join("")
      + "</table></section>";
  }
  if (data.derived.length) {
    h += '<section class="exposure-derived"><h3 class="sec-title">Derived from private facts</h3><table class="grid"><tr><th>Private entity</th><th>Observed entities (projection)</th></tr>'
      + data.derived.map((d) => `<tr><td><button type="button" class="link exposure-entity" data-id="${esc(d.private)}">${esc(d.label)}</button></td><td>`
        + d.observed.map((o) => `<button type="button" class="link exposure-entity" data-id="${esc(o.id)}">${esc(o.label)}</button>${o.projection ? ` <span class="hint">${esc(o.projection)}</span>` : ""}`).join(", ")
        + "</td></tr>").join("") + "</table></section>";
  }
  return h;
}

export const view = {
  load: (persona) => api.getExposure(persona),
  label: (data) => exposureLabel(data.counts),
  render(root, data, pick) {
    root.innerHTML = exposureHtml(data);
    root.querySelectorAll(".exposure-entity").forEach((b) => { b.onclick = () => pick({ id: b.dataset.id, label: b.textContent }); });
  },
};
