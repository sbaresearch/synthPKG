/* Social view (Analysis tab): a sortable contact table with layer chips, domain dots and cross-persona flags. */
import * as api from "./api.js";
import { colorOf, esc } from "./graph.js";

export const LAYER_COLORS = { close: "#2563eb", friend: "#4daf4a", family: "#984ea3", acquaintance: "#ff7f00", weak_tie: "#8a919a", doctor: "#e41a1c" };
export const COLUMNS = [["name", "Contact"], ["layer", "Layer"], ["role", "Role"], ["activity", "Activity"], ["calls", "Calls"],
                        ["threads", "Threads"], ["events", "Events"], ["relationships", "Rel."], ["bridge", "Domains"]];
export const activity = (c) => c.calls + c.threads + c.events;
/* sort by a column: numbers descending, text ascending; ties by name then id */
export function sortContacts(list, key = "activity") {
  const val = (c) => (key === "activity" ? activity(c) : c[key]);
  return [...list].sort((a, b) => {
    const x = val(a), y = val(b);
    const d = typeof x === "number" || typeof y === "number" ? (y ?? -1) - (x ?? -1) : String(x ?? "").localeCompare(String(y ?? ""));
    return d || a.name.localeCompare(b.name) || a.id.localeCompare(b.id);
  });
}
export function socialHtml(contacts, key) {
  if (!contacts.length) return '<p class="odd-empty">No contacts.</p>';
  const head = "<tr>" + COLUMNS.map(([k, t]) => `<th data-sort="${k}">${t}${k === key ? " ▼" : ""}</th>`).join("") + "</tr>";
  const rows = sortContacts(contacts, key).map((c) => `<tr data-id="${esc(c.id)}"${c.cross_persona ? ' class="cross"' : ""}>`
    + `<td>${esc(c.name)}${c.cross_persona ? ' <span class="hint" title="also linked to another persona">⇄ cross-persona</span>' : ""}</td>`
    + `<td>${c.layer ? `<span class="chip" style="background:${LAYER_COLORS[c.layer] || "#8a919a"}">${esc(c.layer)}</span>` : ""}</td>`
    + `<td>${esc(c.role || "")}</td><td>${activity(c)}</td><td>${c.calls}</td><td>${c.threads}</td><td>${c.events}</td><td>${c.relationships}</td>`
    + `<td>${c.domains.map((d) => `<span class="swatch" title="${esc(d)}" style="background:${colorOf(d)}"></span>`).join(" ")} ${c.bridge}</td></tr>`).join("");
  return `<table class="grid social-table">${head}${rows}</table>`;
}

export const view = {
  load: (persona, sources) => api.getSocial(persona, sources),
  render(root, data, pick) {
    let key = "activity";
    const draw = () => {
      root.innerHTML = socialHtml(data.contacts, key);
      root.querySelectorAll("th[data-sort]").forEach((th) => { th.onclick = () => { key = th.dataset.sort; draw(); }; });
      root.querySelectorAll("tr[data-id]").forEach((tr) => {
        tr.onclick = () => { const c = data.contacts.find((x) => x.id === tr.dataset.id); pick({ id: c.id, label: c.name }); };
      });
    };
    draw();
  },
};
