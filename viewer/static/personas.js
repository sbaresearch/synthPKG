/* Sidebar persona tree: country > archetype > persona, with a substring filter. Pure functions, exported for tests. */
import { esc } from "./graph.js";

const OTHER = "Other";
const byText = (a, b) => a.localeCompare(b);

/* info: [{id, country, archetype, name}] -> [{country, archetypes: [{archetype, personas: [{id, name}]}]}]
   Countries A-Z with "Other" (unparsed) last; archetypes and names A-Z; query matches country, archetype or name.
   order (optional, static export only): persona ids; countries, archetypes and personas then follow it instead of A-Z. */
export function groupPersonas(info, query, order = null) {
  if (order) { const at = (p) => (order.includes(p.id) ? order.indexOf(p.id) : order.length); info = [...info].sort((a, b) => at(a) - at(b)); }
  const q = String(query || "").trim().toLowerCase();
  const tree = new Map();
  for (const p of info) {
    const country = p.country || OTHER, archetype = p.archetype || OTHER;
    if (q && ![country, archetype, p.name].some((s) => String(s).toLowerCase().includes(q))) continue;
    if (!tree.has(country)) tree.set(country, new Map());
    const arch = tree.get(country);
    if (!arch.has(archetype)) arch.set(archetype, []);
    arch.get(archetype).push({ id: p.id, name: p.name });
  }
  const last = order ? () => 0 : (a, b) => (a === OTHER) - (b === OTHER) || byText(a, b);
  const byName = order ? () => 0 : (a, b) => byText(a.name, b.name);
  return [...tree.keys()].sort(last).map((country) => ({
    country,
    archetypes: [...tree.get(country).keys()].sort(last).map((archetype) => ({
      archetype,
      personas: tree.get(country).get(archetype).sort(byName),
    })),
  }));
}

export function personasHtml(groups, selected) {
  if (!groups.length) return `<p class="hint">No personas match.</p>`;
  const chip = (p) => `<button type="button" data-pid="${esc(p.id)}" class="chip${p.id === selected ? " on" : ""}">${esc(p.name)}</button>`;
  return groups.map((g) => `<details open><summary>${esc(g.country)}</summary>`
    + g.archetypes.map((a) => `<details open><summary>${esc(a.archetype)}</summary><div class="chips">${a.personas.map(chip).join("")}</div></details>`).join("")
    + `</details>`).join("");
}
