/* Analysis tab: a selector over the analysis views. Each view is an ES module exporting
   `view = {load(persona, sources) -> Promise<data>, render(root, data, pick), label?(data) -> string}`,
   imported on first use; one view is shown at a time. */
import { ANALYSIS_VIEWS } from "./state.js";
import { esc } from "./graph.js";

/* view name -> module path, relative to this file; a view is listed once its module exists */
export const MODULES = { sensors: "./sensors.js", rhythm: "./rhythm.js", finance: "./finance.js", social: "./social.js", exposure: "./exposure.js", preferences: "./preferences.js" };
export const TITLES = { sensors: "Sensors", rhythm: "Rhythm", finance: "Finance", social: "Social", exposure: "Exposure", preferences: "Preferences" };

export function availableViews(modules = MODULES) { return ANALYSIS_VIEWS.filter((v) => v in modules); }
export function optionsHtml(views, current, labels = {}) {
  return views.map((v) => `<option value="${esc(v)}"${v === current ? " selected" : ""}>${esc(labels[v] || TITLES[v])}</option>`).join("");
}
export const showKey = (name, persona, sources) => `${name}|${persona}|${[...sources].sort().join(",")}`;

export function createAnalysis(root, { pick, onError }) {
  const select = root.querySelector("#analysis-view"), body = root.querySelector("#analysis-body");
  const modules = new Map(), labels = {};
  let shown = null;
  async function viewOf(name) {
    if (!modules.has(name)) modules.set(name, (await import(MODULES[name])).view);
    return modules.get(name);
  }
  async function show(name, persona, sources) {
    const views = availableViews();
    select.innerHTML = optionsHtml(views, name, labels);
    if (!views.includes(name)) { shown = null; body.innerHTML = '<p class="odd-empty">No analysis view is available yet.</p>'; return; }
    const key = showKey(name, persona, sources);
    if (shown === key) return;
    shown = key;
    body.innerHTML = '<p class="odd-empty">Loading…</p>';
    try {
      const view = await viewOf(name);
      const data = await view.load(persona, sources);
      if (shown !== key) return;   // the persona, the sources or the view changed meanwhile
      if (view.label) { labels[name] = view.label(data); select.innerHTML = optionsHtml(views, name, labels); }
      body.innerHTML = "";
      view.render(body, data, pick);
    } catch (e) {
      if (shown === key) { shown = null; body.innerHTML = ""; }
      onError(e);
    }
  }
  /* a new persona, new sources or reloaded data: the next show() loads again */
  function reset() {
    shown = null; for (const k of Object.keys(labels)) delete labels[k];
    body.innerHTML = "";
    select.innerHTML = optionsHtml(availableViews(), select.value || ANALYSIS_VIEWS[0]);
  }
  return { show, reset, select };
}
