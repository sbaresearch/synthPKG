"""api.js static mode: every getter reads the files written by viewer.export, server mode keeps its URLs."""
import json
import shutil

import pytest

from tests.jsharness import run_js
from viewer.export import export

STUB = """
import fs from 'node:fs';
const ROOT = %s;
globalThis.fetch = async (url) => {
  if (url.startsWith('/') || /^[a-z]+:/.test(url)) return { ok: false, status: 404, text: async () => 'absolute ' + url };
  const f = ROOT + '/' + url;
  if (!fs.existsSync(f)) return { ok: false, status: 404, text: async () => 'Not Found' };
  const body = fs.readFileSync(f, 'utf8');
  return { ok: true, status: 200, text: async () => body, json: async () => JSON.parse(body) };
};
const read = (p) => JSON.parse(fs.readFileSync(ROOT + '/' + p, 'utf8'));
"""


@pytest.fixture(scope="module")
def site(viewer_run, tmp_path_factory):
    out = tmp_path_factory.mktemp("site")
    export(viewer_run, out)
    return out


def js(site, body):
    return run_js(STUB % json.dumps(str(site)) + body, A="api.js", G="static_graph.js")


def test_static_mode_detected(site, tmp_path):
    assert js(site, "out(await A.initMode())") == "static"
    assert js(tmp_path, "out(await A.initMode())") == "server"


def test_static_getters_resolve(site):
    res = js(site, """
await A.initMode();
const idx = read('data/index.json'), bad = [];
const eq = (what, a, b) => { if (JSON.stringify(a) !== JSON.stringify(b)) bad.push(what); };
eq('status', await A.getStatus(), idx.status); eq('personas', await A.getPersonas(), idx.personas);
const s = await A.getSession(); if (!s.flat || s.persona) bad.push('session');
const src = new Set(['observed', 'background']), key = 'observed+background';
for (const p of Object.keys(idx.warnings)) {
  eq('warnings', (await A.postPersona(p)).warnings, idx.warnings[p]);
  eq('stats', await A.getStats(p), read(`data/${p}/stats.json`));
  eq('card', await A.getCard(p), read(`data/${p}/card.json`));
  eq('timeline', await A.getTimeline(p), read(`data/${p}/timeline.json`));
  eq('exposure', await A.getExposure(p), read(`data/${p}/exposure.json`));
  eq('profile', await A.getProfile(p, src), read(`data/${p}/profile-${key}.json`));
  eq('profile-all', await A.getProfile(p), read(`data/${p}/profile-observed+private+background.json`));
  for (const v of ['Map', 'Sensors', 'Rhythm', 'Finance', 'Social', 'Policy'])
    eq(v, await A['get' + v](p, src), read(`data/${p}/${v.toLowerCase()}-${key}.json`));
  const g = read(`data/${p}/graph.json`), root = g.nodes[g.root][0];
  const f = await A.getFocus({ node: root, sources: new Set(['observed', 'private', 'background']) });
  eq('focus', f, G.focus(g, { node: root, sources: ['observed', 'private', 'background'] }));
  eq('path', await A.getPath(root, src), G.pathTo(g, root, ['observed', 'background']));
  if (A.portraitUrl(p) !== `data/${p}/portrait.png`) bad.push('portrait');
}
for (const f of [A.postReload, () => A.postPick(null), () => A.postRun('x')]) {
  try { await f(); bad.push('no throw'); } catch (e) { if (e.message !== 'not available in the static viewer') bad.push(e.message); }
}
out(bad);
""")
    assert res == []


def test_persona_switch_not_stale(site, tmp_path):
    """A second persona is a copy of the first with a marked stats.json and a graph whose root label differs."""
    out = tmp_path / "site"
    shutil.copytree(site, out)
    a = next(p.name for p in (out / "data").iterdir() if p.is_dir())
    shutil.copytree(out / "data" / a, out / "data" / "B_copy")
    (out / "data" / "B_copy" / "stats.json").write_text('{"marker":"B"}')
    g = json.loads((out / "data" / "B_copy" / "graph.json").read_text())
    g["nodes"][g["root"]][1] = "renamed root"
    (out / "data" / "B_copy" / "graph.json").write_text(json.dumps(g))
    idx = json.loads((out / "data" / "index.json").read_text())
    idx["warnings"]["B_copy"] = ["b warning"]
    (out / "data" / "index.json").write_text(json.dumps(idx))
    res = js(out, """
await A.initMode();
const [a, b] = [Object.keys(read('data/index.json').warnings)[0], 'B_copy'];
const all = ['observed', 'private', 'background'];
const rootOf = (p) => { const g = read(`data/${p}/graph.json`); return g.nodes[g.root][0]; };
await A.postPersona(a); await A.getFocus({ node: rootOf(a), sources: new Set(all) });
await A.postPersona(b);
const gb = read(`data/${b}/graph.json`);
out({
  ids: [a, b],
  stats: (await A.getStats(b)).marker === 'B',
  label: (await A.getFocus({ node: rootOf(b), sources: new Set(all) })).node.label,
  focus: JSON.stringify(await A.getFocus({ node: rootOf(b), sources: new Set(all) })) === JSON.stringify(G.focus(gb, { node: rootOf(b), sources: all })),
  path: JSON.stringify(await A.getPath(rootOf(b), new Set(all))) === JSON.stringify(G.pathTo(gb, rootOf(b), all)),
});
""")
    assert res["label"] == "renamed root" and res["stats"] and res["focus"] and res["path"]


def test_missing_file_throws(viewer_run, tmp_path):
    out = tmp_path / "site"
    export(viewer_run, out)
    pid = next(p.name for p in (out / "data").iterdir() if p.is_dir())
    (out / "data" / pid / "stats.json").unlink()
    (out / "data" / pid / "graph.json").unlink()
    res = js(out, f"""
await A.initMode(); await A.postPersona({pid!r});
const msg = async (f) => {{ try {{ await f(); return null; }} catch (e) {{ return e.message; }} }};
out([await msg(() => A.getStats({pid!r})), await msg(() => A.getFocus({{ node: 'x', sources: new Set(['observed']) }}))]);
""")
    assert all(m and "404" in m for m in res)


def test_server_mode_unchanged(tmp_path):
    res = js(tmp_path, """
await A.initMode();
const calls = [];
globalThis.fetch = async (u, i) => { calls.push([u, i && i.method]); return { ok: true, status: 200, json: async () => ({}) }; };
await A.getStatus(); await A.getPersonas(); await A.getStats('p'); await A.getPath('n', new Set(['observed']));
await A.getFocus({ node: 'n', sources: new Set(['observed', 'private']) }); await A.getMap('p', new Set(['private']));
await A.getExposure('p'); await A.getCard('p'); await A.getSession(); await A.postPersona('p'); await A.postReload();
out({ calls, portrait: A.portraitUrl('p') });
""")
    assert res["portrait"] == "portrait/p"
    assert res["calls"] == [
        ["/status", None], ["/personas", None], ["/stats?personas=p&depth=1", None], ["/path?node=n&sources=observed", None],
        ["/focus?node=n&sources=observed%2Cprivate&offset=0&limit=50", None], ["/map?persona=p&sources=private", None],
        ["/exposure?persona=p", None], ["/persona/p/card", None], ["/session", None], ["/run/persona/p", "POST"],
        ["/reload", "POST"]]
