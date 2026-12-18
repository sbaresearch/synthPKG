/* Run loader: path box, Browse (OS folder dialog), run panel and persona chips. Pure HTML builders are exported for tests. */
import { esc } from "./graph.js";
import { groupPersonas, personasHtml } from "./personas.js";

export const STORAGE_KEY = "viewer.runPath";

const kvHtml = (obj) => `<dl class="kv">${Object.entries(obj)
  .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v !== null && typeof v === "object" ? JSON.stringify(v) : v)}</dd>`).join("")}</dl>`;

/* the run folder's name: last non-empty segment of the path (either separator); "" when none */
export function runName(path) {
  const parts = String(path || "").split(/[\\/]/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : "";
}

/* summary = the /run response; every config section renders generically as a key-value grid */
export function runPanelHtml(summary) {
  const cfg = summary.config;
  let h = summary.path ? `<p class="run-path">${esc(summary.path)}</p>` : "";
  if (!cfg) h += `<p class="hint">no config found in this run</p>`;
  else for (const [name, sec] of Object.entries(cfg)) {
    h += `<div class="kv-sec"><div class="kv-title">${esc(name)}</div>`
      + (sec !== null && typeof sec === "object" ? kvHtml(sec) : `<dl class="kv"><dd>${esc(sec)}</dd></dl>`) + `</div>`;
  }
  for (const w of summary.warnings || []) h += `<p class="notice">${esc(w)}</p>`;
  return h;
}

/* the warnings of the loaded persona, under their own sub-heading; none -> no block */
export function personaWarningsHtml(warnings) {
  if (!warnings || !warnings.length) return "";
  return `<div class="kv-sec persona-warnings"><div class="kv-title">persona</div>`
    + warnings.map((w) => `<p class="notice">${esc(w)}</p>`).join("") + `</div>`;
}

/* the server answers errors as {"detail": ...}; the api wrapper puts the raw body after the status */
export function errorText(e) {
  const m = String(e && e.message !== undefined ? e.message : e);
  const i = m.indexOf("{");
  if (i >= 0) {
    try {
      const d = JSON.parse(m.slice(i)).detail;
      if (d !== undefined) return typeof d === "string" ? d : JSON.stringify(d);
    } catch { /* not JSON: show the message as is */ }
  }
  return m;
}

/* a 409 from the server means the page's persona is not the one it holds */
export const isMismatch = (e) => String(e && e.message !== undefined ? e.message : e).includes("409");

/* one recovery path for persona-scoped requests: on a 409 resync with the server once at a time (no restore -> 409 -> restore loop) */
export function createRecovery(restore) {
  let busy = false;
  return async (e) => {
    if (busy || !isMismatch(e)) return false;
    busy = true;
    try { await restore(); } finally { busy = false; }
    return true;
  };
}

/* the persona to open on page load: the one the URL asks for, else the first of the list */
export const startPersona = (ids, requested) => (ids.includes(requested) ? requested : ids[0] ?? null);

export function createLoader(root, { api, onRun, onPersona, onError }) {
  const $ = (s) => root.querySelector(s);
  let personas = [], personaInfo = [], selected = null, runPath = null, serverPersona = null, personaWarnings = [];
  const store = {
    get() { try { return localStorage.getItem(STORAGE_KEY); } catch { return null; } },
    set(v) { try { localStorage.setItem(STORAGE_KEY, v); } catch { /* storage unavailable */ } },
  };

  function renderChips() {
    $("#persona-chips").innerHTML = personasHtml(groupPersonas(personaInfo, $("#persona-filter").value, api.getPersonaOrder()), selected);
    $("#persona-hint").hidden = !(personas.length && !selected);   // "click a persona" only while none is open
  }
  function setSelected(pid) { selected = pid; renderChips(); }
  function renderBody(html) {
    $("#run-panel-body").innerHTML = html + personaWarningsHtml(personaWarnings);
  }
  function setPersonaWarnings(warnings) {
    personaWarnings = warnings || [];
    const body = $("#run-panel-body");
    const block = body.querySelector(".persona-warnings");
    if (block) block.remove();
    const html = personaWarningsHtml(personaWarnings);
    if (html) body.insertAdjacentHTML("beforeend", html);
  }
  function renderRun(summary) {
    personas = summary.personas;
    personaInfo = summary.persona_info || personas.map((id) => ({ id, country: null, archetype: null, name: id }));
    runPath = summary.path || null;
    $("#persona-filter").value = "";
    $("#run-name").textContent = runName(runPath);
    renderBody(runPanelHtml(summary));
    $("#run-panel").hidden = false;
    renderChips();
  }
  function showError(msg) {
    const el = $("#run-error");
    el.textContent = msg; el.hidden = !msg;
  }
  function pick(pid) { setSelected(pid); return onPersona(pid); }

  async function load(path) {
    try {
      const summary = await api.postRun(path);
      store.set(summary.path);
      if (summary.flat) {   // one generated persona folder: the server holds its store, show it like a startup path
        showError("");
        personaWarnings = [];
        onRun(summary);
        await restore();
        return;
      }
      $("#run-path").value = summary.path;
      showError("");
      selected = null; serverPersona = null; personaWarnings = [];
      renderRun(summary);
      onRun(summary);
      if (personas.length === 1) await pick(personas[0]);   // a single-persona run opens straight away
    } catch (e) {
      showError(errorText(e) + (runPath ? ` — previous run still loaded: ${runPath}` : ""));
    }
  }

  /* the only way to ask the server for a persona: remembers which one it now holds */
  async function postPersona(pid) {
    const r = await api.postPersona(pid);
    serverPersona = pid;
    return r;
  }

  /* initial: first page load, open `requested` (or the first persona) when the server holds none */
  async function restore({ initial = false, requested = null } = {}) {
    try {
      const s = await api.getSession();
      $("#run-path").value = store.get() || s.suggested_path || "";
      serverPersona = s.persona || null;
      $("#browse").hidden = !s.picker;
      $("#browse-hint").hidden = !!s.picker;
      if (s.flat) {
        const list = await api.getPersonas();
        personas = list.map((p) => p.id);
        personaInfo = list.map((p) => ({ id: p.id, country: p.country || null, archetype: p.archetype || null, name: p.label || p.id }));
        selected = s.persona;
        runPath = null;
        $("#run-name").textContent = "flat";
        renderBody(`<p class="hint">flat mode: the server preloaded one store</p>`);
        $("#run-panel").hidden = false;
        renderChips();
      } else if (s.run) {
        selected = s.persona;
        renderRun(s.run);
      } else {
        personas = []; selected = null; runPath = null; personaWarnings = [];
        $("#run-name").textContent = "";
        $("#run-panel").hidden = true;
        renderChips();
      }
      if (s.persona && (s.run || s.flat)) await onPersona(s.persona, { skipLoad: true });   // the server already holds it
      else if (initial && personas.length) await pick(startPersona(personas, requested));
      else if (personas.length === 1) await pick(personas[0]);
    } catch (e) { onError(e); }
  }

  /* Browse: the server opens the operating system's folder dialog and answers with the chosen path */
  $("#browse").onclick = async () => {
    const btn = $("#browse");
    btn.disabled = true;
    try {
      const r = await api.postPick($("#run-path").value.trim() || null);
      if (r.path) { $("#run-path").value = r.path; await load(r.path); }
    } catch (e) {
      showError(errorText(e));
    } finally { btn.disabled = false; }
  };
  $("#load-run").onclick = () => load($("#run-path").value.trim());
  $("#run-path").addEventListener("keydown", (ev) => { if (ev.key === "Enter") load(ev.target.value.trim()); });
  $("#persona-filter").addEventListener("input", renderChips);
  $("#persona-chips").onclick = (ev) => {
    const b = ev.target.closest("[data-pid]");
    if (b) pick(b.dataset.pid);
  };
  $("#run-panel-toggle").onclick = () => {
    const body = $("#run-panel-body");
    body.hidden = !body.hidden;
    $("#run-panel-toggle").setAttribute("aria-expanded", String(!body.hidden));
  };

  const recover = createRecovery(restore);
  return { restore, recover, load, pick, setSelected, setPersonaWarnings, postPersona, loadedPersona: () => serverPersona };
}
