/* Persona tab: the LLMP card as markup. cardHtml is pure (no DOM) so it runs under Node. */
import { esc } from "./graph.js";
import { portraitUrl } from "./api.js";

const has = (v) => v !== null && v !== undefined && v !== "";
const section = (title, body, cls = "") => `<section class="card-sec ${cls}"><h3 class="sec-title">${title}</h3>${body}</section>`;
const num = (n) => String(Math.round(n * 100) / 100);
const initials = (name) => (name || "").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("") || "?";

const ymd = (iso) => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || ""); return m ? [+m[1], +m[2], +m[3]] : null; };

/* Whole years from an ISO birth date to an ISO reference date; null when either is missing or malformed. */
export function ageOn(birth, ref) {
  const b = ymd(birth), t = ymd(ref);
  if (!b || !t) return null;
  return t[0] - b[0] - (t[1] < b[1] || (t[1] === b[1] && t[2] < b[2]) ? 1 : 0);
}

/* Age at the timeline anchor (the simulated year), never at today's date: the data describe that year. */
function headerHtml(card) {
  const id = card.identity || {}, p = card.portrait || {};
  const img = p.available ? `<img class="portrait" src="${portraitUrl(esc(card.id))}" alt="">`
                          : `<div class="portrait placeholder">${esc(initials(id.full_name))}</div>`;
  const ref = id.age_reference_date;
  const computed = ageOn(id.birth_date, ref);
  const years = computed !== null ? computed : id.apparent_age;
  const ageText = has(years) ? `${years} years` + (has(ref) ? ` on ${ref}` : "") : null;
  const meta = [id.gender, ageText, id.nationality, id.home_location,
                id.occupation, id.community, id.birth_date].filter(has).map(esc).join(" · ");
  return `<header class="card-head">${img}<div><h2 class="card-name">${esc(id.full_name || card.id)}</h2><div class="hint">${meta}</div></div></header>`;
}
function descriptionHtml(d) {
  const parts = [["Personal", "personal"], ["Backstory", "backstory"], ["Behavior", "behavior"], ["Social", "social"]]
    .filter(([, k]) => d && has(d[k])).map(([t, k]) => `<h4>${t}</h4><p>${esc(d[k])}</p>`);
  return parts.length ? section("Description", parts.join("")) : "";
}
function listHtml(title, rows, line) {
  return rows && rows.length ? section(title, `<ul class="plain">${rows.map((r) => `<li>${line(r)}</li>`).join("")}</ul>`) : "";
}
const badge = (p) => (has(p) ? `<span class="badge">P${esc(p)}</span>` : "");
const goalsHtml = (g) => listHtml("Goals", g, (r) => `${badge(r.priority)} <b>${esc(r.label)}</b> <span class="hint">${esc(r.type || "")}</span>`);
const needsHtml = (n) => listHtml("Needs", n, (r) =>
  `${badge(r.priority)} <b>${esc(r.label)}</b> <span class="hint">${esc(r.type || "")}${has(r.trigger) ? " · " + esc(r.trigger) : ""}</span>`);

const POLARITY = { likes: "like", dislikes: "dislike", prefers: "prefers" };
const chip = (r) => `<span class="chip ${POLARITY[r.polarity] || "prefers"}" style="--strength:${num(has(r.strength) ? r.strength : 1)}">${esc(r.target)}</span>`;
function chipsSection(title, rows) {
  if (!rows || !rows.length) return "";
  const kinds = [...new Set(rows.map((r) => r.kind).filter(has))];
  return section(title, `<div class="chips">${rows.map(chip).join("")}</div>${kinds.length ? `<div class="hint">${kinds.map(esc).join(", ")}</div>` : ""}`);
}
function traitsHtml(traits) {
  if (!traits || !traits.length) return "";
  const rows = traits.map((t) => {
    const dots = [1, 2, 3, 4, 5].map((i) => `<i${i <= t.intensity ? ' class="on"' : ""}></i>`).join("");
    return `<div class="trait"><b>${esc(t.trait)}</b><span class="meter" data-n="${esc(t.intensity)}">${dots}</span><span class="hint">${esc(t.expression || "")}</span></div>`;
  });
  return section("Personality", rows.join(""));
}
function decisionHtml(d) {
  if (!d) return "";
  const rows = [["Speed", d.speed], ["Risk attitude", d.risk_attitude], ["Criteria", d.criteria && d.criteria.length ? d.criteria.join(", ") : null],
                ["Collaboration", d.collaboration]].filter(([, v]) => has(v));
  return rows.length ? section("Decision style", `<dl class="kv">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`) : "";
}
function levelsHtml(levels) {
  if (!levels) return "";
  const names = { autonomy: "Autonomy", confidence: "Confidence", persistence: "Persistence", information_seeking: "Information seeking" };
  const rows = Object.entries(names).filter(([k]) => k in levels).map(([k, label]) =>
    has(levels[k])
      ? `<div class="level"><span>${label}</span><div class="bar"><div class="bar-fill" style="width:${Math.round(levels[k] * 100)}%"></div></div></div>`
      : `<div class="level"><span>${label}</span><span class="hint">n/a</span></div>`);
  return levels && Object.values(levels).some(has) ? section("Levels", rows.join("")) : "";
}
function constraintsHtml(c) {
  if (!c) return "";
  const lists = [["Must", "must"], ["Must not", "must_not"], ["Should", "should"], ["Should not", "should_not"], ["May", "may"]]
    .filter(([, k]) => c[k] && c[k].length).map(([t, k]) => `<h4>${t}</h4><ul>${c[k].map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`);
  return lists.length ? section("Constraints", lists.join("")) : "";
}
function privateHtml(groups) {
  if (!groups || !groups.length) return "";
  const cards = groups.map((g) => `<div class="card"><h4>${esc(g.group)}</h4><ul>${g.items.map((i) =>
    `<li><b>${esc(i.label)}</b>${has(i.detail) ? " " + esc(i.detail) : ""}${has(i.since) ? ` <span class="since">since ${esc(i.since)}</span>` : ""}</li>`).join("")}</ul></div>`);
  return `<section class="private"><h3 class="sec-title"><span class="lock" aria-hidden="true">🔒</span>Private knowledge</h3>${cards.join("")}</section>`;
}

export function cardHtml(card) {
  if (!card.available) return `<p class="hint">no persona card in this folder</p>${privateHtml(card.private)}`;
  const two = goalsHtml(card.goals) + needsHtml(card.needs);
  return headerHtml(card) + descriptionHtml(card.descriptions) + (two ? `<div class="two">${two}</div>` : "") +
    chipsSection("Interests", card.interests) + chipsSection("Preferences", card.preferences) + traitsHtml(card.traits) +
    decisionHtml(card.decision_style) + levelsHtml(card.levels) + constraintsHtml(card.constraints) + privateHtml(card.private);
}

export const EMPTY = `<p class="hint empty">Pick a persona in the sidebar to open it</p>`;

export function createCard(root) {
  return {
    show(card) { root.innerHTML = cardHtml(card); },
    clear() { root.innerHTML = EMPTY; },
  };
}
