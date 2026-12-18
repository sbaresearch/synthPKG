"""Run loader helpers (viewer/static/loader.js) under Node: pure HTML builders only."""
from tests.jsharness import run_js

CONFIG = """const CONFIG = {
  critic: {provider: 'azure', model: 'claude-x', json_mode: true},
  max_tokens: {biography: 100, critic: 200, refinement: 300, story: 400},
  writer_refiner: {provider: 'azure', model: 'gpt-5-mini', reasoning_effort: 'low', json_mode: true},
  image: {provider: 'azure', model: 'gpt-image-2', size: '1024x1024'},
  extra_section: {mystery: 'odd-value'}};
"""


def test_run_panel_html_shows_models_and_warnings():
    out = run_js(CONFIG + "out(L.runPanelHtml({config: CONFIG, warnings: ['no background graph'], personas: ['persona_001']}))", L="loader.js")
    for needle in ("gpt-5-mini", "gpt-image-2", "1024x1024", "claude-x", "biography", "odd-value", "no background graph"):
        assert needle in out
    assert 'class="notice' in out


def test_run_panel_html_without_config():
    out = run_js("out(L.runPanelHtml({config: null, warnings: [], personas: []}))", L="loader.js")
    assert "no config" in out


def test_run_panel_html_escapes():
    out = run_js("out(L.runPanelHtml({config: null, warnings: ['<b>x</b>'], personas: []}))", L="loader.js")
    assert "<b>x</b>" not in out and "&lt;b&gt;" in out


def test_run_panel_html_shows_run_path_first():
    out = run_js("out(L.runPanelHtml({path: '/x/y', config: null, warnings: [], personas: []}))", L="loader.js")
    assert "/x/y" in out and out.index("/x/y") < out.index("no config")


def test_persona_warnings_html():
    out = run_js("out(L.personaWarningsHtml(['no <b>sidecar</b>', 'second']))", L="loader.js")
    assert "&lt;b&gt;sidecar" in out and "<b>" not in out and "second" in out and "persona" in out
    assert run_js("out(L.personaWarningsHtml([]))", L="loader.js") == ""


FAKE_ROOT = """
const els = {};
const el = (id) => (els[id] ||= {id, innerHTML: '', hidden: false, value: '', textContent: '', dataset: {},
  addEventListener() {}, setAttribute() {}, insertAdjacentHTML() {}, querySelector() { return null; }});
const root = {querySelector: (s) => el(s)};
globalThis.localStorage = {getItem: () => null, setItem() {}};
const make = (personas, session = {}) => {
  const calls = [];
  const api = {
    postRun: async (p) => ({path: p, config: null, warnings: [], personas}),
    getSession: async () => ({run: {path: '/r', personas, config: null, warnings: []}, persona: null, picker: true, ...session}),
    postPersona: async () => ({warnings: []}),
    getPersonas: async () => personas.map((id) => ({id})),
    getPersonaOrder: () => null,
  };
  const loader = L.createLoader(root, {api, onRun() {}, onPersona: async (p) => { calls.push(p); }, onError: (e) => { throw e; }});
  return {loader, calls};
};
"""


def test_load_single_persona_opens_it():
    out = run_js(FAKE_ROOT + "const {loader, calls} = make(['persona_001']); await loader.load('/r'); out(calls)", L="loader.js")
    assert out == ["persona_001"]


def test_load_multi_persona_stays_manual_and_shows_hint():
    out = run_js(FAKE_ROOT + "const {loader, calls} = make(['a', 'b']); await loader.load('/r'); out([calls, els['#persona-hint'].hidden])", L="loader.js")
    assert out == [[], False]


def test_restore_single_persona_opens_it_and_hint_hides_when_selected():
    out = run_js(FAKE_ROOT + "const {loader, calls} = make(['persona_001']); await loader.restore(); out([calls, els['#persona-hint'].hidden])", L="loader.js")
    assert out == [["persona_001"], True]


def test_restore_without_run_hides_hint():
    out = run_js(FAKE_ROOT + "const {loader, calls} = make([], {run: null}); await loader.restore(); out([calls, els['#persona-hint'].hidden])", L="loader.js")
    assert out == [[], True]


def test_browse_pick_loads_exactly_once():
    body = FAKE_ROOT + """
let runs = 0;
const api = {postPick: async () => ({path: '/r'}), postRun: async (p) => { runs++; return {path: p, config: null, warnings: [], personas: ['a', 'b']}; }};
L.createLoader(root, {api, onRun() {}, onPersona: async () => {}, onError() {}});
await el('#browse').onclick();
out([runs, el('#run-path').value]);
"""
    assert run_js(body, L="loader.js") == [1, "/r"]


def test_run_name_is_folder_basename():
    got = run_js("out([L.runName('/home/u/eval/results/academic-at-test'), L.runName('/x/academic-at-test/'), L.runName('C:\\\\r\\\\b'), L.runName(null)])", L="loader.js")
    assert got == ["academic-at-test", "academic-at-test", "b", ""]


def test_run_name_in_header_expanded_and_collapsed():
    out = run_js(FAKE_ROOT + """const {loader} = make(['persona_001', 'persona_002']);
await loader.load('/home/u/academic-at-test');
const open = els['#run-name'].textContent;
els['#run-panel-toggle'].onclick();
out([open, els['#run-name'].textContent, els['#run-panel-body'].hidden, els['#run-panel'].hidden]);""", L="loader.js")
    assert out == ["academic-at-test", "academic-at-test", True, False]


def test_run_name_on_restore_and_flat():
    out = run_js(FAKE_ROOT + """const {loader} = make([], {run: {path: '/r/out-run', personas: [], config: null, warnings: []}});
await loader.restore();
const restored = els['#run-name'].textContent;
const flat = make(['a', 'b'], {flat: true, persona: null, run: null});
await flat.loader.restore();
out([restored, els['#run-name'].textContent]);""", L="loader.js")
    assert out == ["out-run", "flat"]


def test_load_without_persona_info_falls_back_to_other_group():
    out = run_js(FAKE_ROOT + "const {loader} = make(['a', 'b']); await loader.load('/r'); out(els['#persona-chips'].innerHTML)", L="loader.js")
    assert 'data-pid="a"' in out and "Other" in out


def test_recovery_resyncs_once_on_409_and_ignores_other_errors():
    out = run_js("""
let calls = 0, recover;
recover = L.createRecovery(async () => { calls++; await recover(new Error('409 {"detail":"x"}')); });   // restore that hits 409 again
const a = await recover(new Error('409 {"detail":"persona X is not in the loaded run"}'));
const b = await recover(new Error('500 boom'));
out(JSON.stringify([a, b, calls]));
""", L="loader.js")
    assert out.strip() == "[true,false,1]"


def test_start_persona_picks_requested_else_first():
    js = "out([L.startPersona(['a','b'], 'b'), L.startPersona(['a','b'], 'zzz'), L.startPersona(['a','b'], null), L.startPersona([], 'a')])"
    assert run_js(js, L="loader.js") == ["b", "a", "a", None]


def test_restore_opens_first_persona_on_initial_load_only():
    body = """
const el = new Proxy({}, { get: (t, k) => k === 'addEventListener' || k === 'querySelector' ? () => el : k === 'classList' ? { toggle() {} } : k === 'value' ? '' : undefined, set: () => true });
const root = { querySelector: () => el };
const calls = [];
const api = { getSession: async () => ({ flat: true, persona: null, picker: false }),
  getPersonas: async () => [{ id: 'P1' }, { id: 'P2' }], getPersonaOrder: () => null };
const mk = () => L.createLoader(root, { api, onRun() {}, onPersona: async (p) => calls.push(p), onError: (e) => { throw e; } });
await mk().restore({ initial: true, requested: 'P2' });
await mk().restore({ initial: true, requested: 'nope' });
await mk().restore({ initial: true });
await mk().restore();
out(calls);
"""
    assert run_js(body, L="loader.js") == ["P2", "P1", "P1"]
