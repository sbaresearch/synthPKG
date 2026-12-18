/* Side panel: persona list, filters, stats table, selected node. DOM access only inside functions. */
import { colorOf, esc, displayLabel, mapLinkHtml } from "./graph.js";
import { portraitUrl } from "./api.js";

const $ = (s) => document.querySelector(s);

export function checkboxes(sel, items, set, onChange) {
  const c = $(sel);
  for (const it of items) {
    const l = document.createElement("label"); l.className = "row"; l.dataset.item = it;
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = set.has(it);
    cb.onchange = () => { if (cb.checked) set.add(it); else set.delete(it); onChange(); };
    const sw = document.createElement("span"); sw.className = "swatch"; sw.style.background = colorOf(it);
    l.append(cb, sw, document.createTextNode(it));
    c.appendChild(l);
  }
}
export function resetDomainRows(labels, set, onChange) {
  $("#domains").querySelectorAll("label.row").forEach((l) => l.remove());   // keep the <legend>
  checkboxes("#domains", labels, set, onChange);
}
export function setAllDomains(on) { $("#domains").querySelectorAll("input[type=checkbox]").forEach((cb) => { cb.checked = on; }); }
/* labels with a non-zero total over the chosen sources, in stats.domains order */
export function nonEmptyLabels(stats, sources) {
  return stats.domains.filter((d) => Object.values(stats.personas).some((p) => [...sources].some((src) => ((p[src] || {})[d] || 0) > 0)));
}
/* per-domain {obs, priv, bg} summed over the given personas */
export function sumStats(stats, personas) {
  const out = {};
  for (const d of stats.domains) {
    out[d] = { obs: 0, priv: 0, bg: 0 };
    for (const p of personas) {
      const c = stats.personas[p] || {};
      out[d].obs += (c.observed || {})[d] || 0; out[d].priv += (c.private || {})[d] || 0; out[d].bg += (c.background || {})[d] || 0;
    }
  }
  return out;
}
export function totalRow(rows) {
  return rows.reduce((t, r) => ({ obs: t.obs + (r.obs || 0), priv: t.priv + (r.priv || 0), bg: t.bg + (r.bg || 0) }), { obs: 0, priv: 0, bg: 0 });
}
export function applyLegend(stats, sources) {
  const keep = new Set(nonEmptyLabels(stats, sources));
  document.querySelectorAll("#domains label.row").forEach((l) => { l.hidden = !keep.has(l.dataset.item); });
}
export function renderStats(stats, persona, sources) {
  const keep = new Set(nonEmptyLabels(stats, sources));
  const domains = stats.domains.filter((d) => keep.has(d));
  const total = sumStats(stats, [persona]);
  let h = "<table><thead><tr><th>domain</th><th>obs</th><th>priv</th><th>bg</th></tr></thead><tbody>";
  for (const d of domains) h += `<tr><td><span class="swatch" style="background:${colorOf(d)}"></span> ${esc(d)}</td><td>${total[d].obs}</td><td>${total[d].priv}</td><td>${total[d].bg}</td></tr>`;
  const t = totalRow(domains.map((d) => total[d]));
  $("#stats").innerHTML = h + `</tbody><tfoot><tr><td>All domains</td><td>${t.obs}</td><td>${t.priv}</td><td>${t.bg}</td></tr></tfoot></table>`;
}
export function renderNodeInfo(n) {
  if (!n || n.kind === "hub") { $("#node-info").style.display = "none"; return; }
  const map = mapLinkHtml(n.props);
  $("#node-info-body").innerHTML = `<b>${esc(displayLabel(n))}</b><span class="meta">${esc(n.type || "")} · ${esc(n.domain || "")}</span><span class="id">${esc(n.id)}</span>${map ? "<br>" + map : ""}`;
  $("#node-info").style.display = "block";
}
export function showCloseBranch(on) { $("#close-branch").hidden = !on; }
export function renderNote(text) {
  $("#node-info-body").textContent = text;
  $("#node-info").style.display = "block";
}
export function setCount(nodes, links, big) {
  $("#count").textContent = `${nodes} circles · ${links} relations`;
  if (big) showError("Many circles on screen; close some branches or filter domains.");
}
export function showError(e) { const w = $("#warn"); w.style.display = "block"; w.textContent = String(e); }

export function formatBirth(s) { return s ? String(s).replace(/^--/, "") : s; }
/* profile card: portrait, name and the facts that exist (sex, archetype, birthday, home) */
export function profileHtml(p) {
  const home = p.home ? [p.home.city, p.home.country].filter(Boolean).join(", ") : null;
  const rows = [["Sex", p.sex], ["Archetype", p.archetype], ["Birthday", formatBirth(p.birth)], ["Home", home]]
    .filter(([, v]) => v).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  const img = p.portrait ? `<img class="portrait" src="${esc(portraitUrl(p.id))}" alt="">` : "";
  return `${img}<h2 class="profile-name">${esc(p.name)}</h2><dl>${rows}</dl>`;
}
export function renderProfile(p) { $("#profile-body").innerHTML = profileHtml(p); $("#profile").hidden = false; }
