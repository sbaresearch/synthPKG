/* Preferences view (Analysis tab): the preference policy report of the persona, joined to the observed actions
   each preference motivated; the intents, what the policy did not use, and the behaviour-question counts. */
import * as api from "./api.js";
import { esc } from "./graph.js";

export function preferencesLabel(data) {
  return data.available ? `Preferences (${data.preferences.length} mapped)` : "Preferences";
}
const section = (title, body) => `<section><h3 class="sec-title">${esc(title)}</h3>${body}</section>`;
const table = (head, rows, cls = "grid") => `<table class="${cls}"><tr>${head.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>${rows.join("")}</table>`;
const WRAP = "grid exposure-table"; // wrapping, left-aligned cells (long phrases)
const row = (cells) => `<tr>${cells.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`;

function prefHtml(p) {
  const meta = [p.facet, p.polarity, p.keys.join(", ")].filter(Boolean);
  const actions = p.actions.length
    ? '<ul class="pref-actions">' + p.actions.map((a) => `<li><button type="button" class="link pref-action" data-id="${esc(a.id)}">${esc(a.label)}</button>`
      + ` <span class="hint">${esc([a.date, a.type].filter(Boolean).join(" · "))}</span></li>`).join("") + "</ul>"
    : '<p class="hint">No actions</p>';
  return `<details class="pref-row"><summary><span class="hint">${esc(meta.join(" · "))}</span> ${esc(p.text)} <span class="hint">${p.count}</span></summary>${actions}</details>`;
}

export function preferencesHtml(data) {
  if (!data.available) {
    return data.reason === "private source off"
      ? '<p class="notice">Turn on the private source to see motivations.</p>'
      : '<p class="notice">No policy report for this persona: older run, or the preference policy was off.</p>';
  }
  const prefs = data.preferences.length ? data.preferences.map(prefHtml).join("") : '<p class="odd-empty">No mapped preferences.</p>';
  const intents = data.intents.length
    ? table(["Key", "Domain", "Realised", ""], data.intents.map((i) => row([i.key, i.domain, i.realised, i.unrealised ? "unrealised" : ""])))
    : '<p class="odd-empty">No intents.</p>';
  const unused = (data.unmapped.length ? "<h4 class=\"hint\">Unmapped</h4>" + table(["Facet", "Text"], data.unmapped.map((u) => row([u.facet, u.text])), WRAP) : "")
    + (data.dropped.length ? "<h4 class=\"hint\">Dropped activity tags</h4>" + table(["Facet", "Text", "Tag"], data.dropped.map((d) => row([d.facet, d.text, d.tag])), WRAP) : "")
    || '<p class="odd-empty">Nothing unused.</p>';
  const q = data.questions || {};
  const questions = table(["written", "skipped_ambiguous", "skipped_empty"], [row([q.written ?? 0, q.skipped_ambiguous ?? 0, q.skipped_empty ?? 0])]);
  return section("Preference → actions", prefs) + section("Intents", intents) + section("Not used", unused) + section("Benchmark questions", questions);
}

export const view = {
  load: (persona, sources) => api.getPolicy(persona, sources),
  label: preferencesLabel,
  render(root, data, pick) {
    root.innerHTML = preferencesHtml(data);
    root.querySelectorAll(".pref-action").forEach((b) => { b.onclick = () => pick({ id: b.dataset.id, label: b.textContent }); });
  },
};
