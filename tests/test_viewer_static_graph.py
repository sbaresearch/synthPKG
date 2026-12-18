"""Static graph export (viewer/static_graph.py) and its JS port of /focus and /path, checked for exact parity."""
import itertools
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from privpkg.provenance import ALL_LABELS
from tests.jsharness import run_js
from rdflib import BNode, URIRef

from viewer import app as app_module
from viewer.app import create_app
from viewer.graph import SOURCES
from viewer.run import load_persona, open_run
from viewer.static_graph import export_graph

SUBSETS = [list(c) for n in (1, 2, 3) for c in itertools.combinations(SOURCES, n)]
OFFSETS_LIMITS = [(0, 50), (50, 50), (0, 200), (50, 200), (0, 1), (0, 5000)]


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


PREFIXES = ("@prefix data: <https://w3id.org/synthpkg/data/AT_student/> .\n@prefix schema: <https://schema.org/> .\n"
            "@prefix foaf: <http://xmlns.com/foaf/0.1/> .\n@prefix dpv: <https://w3id.org/dpv#> .\n")
P = "data:persona_001"
EDGE_CASES = {
    # a hub with 130 neighbours (more than two pages), IRIs with '#', '?' and '/', an astral-plane label, a shared label,
    # a place whose latitude and longitude live in different sources, a dpv attribute, and a node nothing connects to.
    "observed_pkg.ttl": "".join(
        [f"{P} schema:knows <https://x.example/hub> .\n"]
        + [f"<https://x.example/hub> schema:knows <https://x.example/n/{i:03d}> .\n"
           f"<https://x.example/n/{i:03d}> foaf:name \"Contact {i % 7}\" .\n" for i in range(130)]
        + [f"{P} schema:knows <https://x.example/frag#a>, <https://x.example/q?x=1&y=2>, <https://x.example/deep/er/path/z> .\n",
           "<https://x.example/frag#a> foaf:name \"\U0001F600 smile\" .\n<https://x.example/q?x=1&y=2> foaf:name \"\uFF5E smile\" .\n",
           f"{P} schema:homeLocation <https://x.example/home> .\n<https://x.example/home> schema:geo <https://x.example/geo> ;"
           " dpv:hasPurpose dpv:Marketing .\n<https://x.example/geo> schema:latitude 46.5 .\n"
           "<https://x.example/lonely> foaf:name \"nobody links here\" .\n"]),
    "private_truth.ttl": "<https://x.example/geo> schema:longitude 13.5 .\n<https://x.example/hub> schema:knows <https://x.example/n/000> .\n",
}


@pytest.fixture(scope="module")
def rich_run(viewer_run, tmp_path_factory):
    run = tmp_path_factory.mktemp("rich")
    shutil.copytree(viewer_run, run, dirs_exist_ok=True)
    for name, extra in EDGE_CASES.items():
        f = run / "out" / "persona_001" / name
        f.write_text(f.read_text(encoding="utf-8") + "\n" + PREFIXES + extra, encoding="utf-8")
    return run


@pytest.fixture(scope="module", params=["plain", "rich"])
def setup(request, viewer_run, rich_run):
    """(server client, export of the very store the server holds, persona id)."""
    folder = viewer_run if request.param == "plain" else rich_run
    pid = sorted(open_run(folder).personas)[0]
    stores = []

    def load(run, persona):
        store = _without_blank_nodes(load_persona(run, persona))
        stores.append(store)
        return store

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(app_module, "load_persona", load)
        client = TestClient(create_app(None))
        assert client.post("/run", json={"path": str(folder)}).status_code == 200
        assert client.post(f"/run/persona/{pid}").status_code == 200
    return client, export_graph(stores[-1], pid), pid


def _without_blank_nodes(store):
    """Blank-node ids are random per parse, so the server's tie order could never be reproduced from a second
    load; swap them for fixed IRIs in the one store both sides read (the export renames real blank nodes itself)."""
    fixed: dict = {}
    swap = lambda n: fixed.setdefault(n, URIRef(f"urn:test:blank:{len(fixed):05d}")) if isinstance(n, BNode) else n  # noqa: E731
    for g in store.graphs.values():
        triples = [(swap(s), p, swap(o)) for s, p, o in g]
        g.remove((None, None, None))
        for t in triples:
            g.add(t)
    return store


def test_export_names_blank_nodes_deterministically(viewer_run):
    run = open_run(viewer_run)
    pid = sorted(run.personas)[0]
    first, second = (export_graph(load_persona(run, pid), pid) for _ in range(2))
    assert any(n[0].startswith("_:b") for n in first["nodes"])
    assert _canonical(first) == _canonical(second)


def _sample(graph) -> list[str]:
    """The persona root, IRIs with '#', '/' and '?', and the best-connected nodes (a fan-out beyond one page if any)."""
    nodes = graph["nodes"]
    degree = lambda n: sum(len(x) for x in n[8] if x and len(x[0]) == 3) + sum(len(x) for x in n[9])  # noqa: E731
    picked = [nodes[graph["root"]][0]]
    for mark in ("#", "?"):
        picked += [n[0] for n in nodes if mark in n[0].split("//", 1)[-1]][:3]
    picked += [n[0] for n in nodes if n[0].count("/") > 3][:3]
    picked += [n[0] for n in sorted(nodes, key=degree, reverse=True)[:6]]
    picked += [n[0] for n in nodes if n[0].endswith(("x.example/home", "x.example/geo", "x.example/hub"))]
    picked += [n[0] for n in nodes[:: max(1, len(nodes) // 12)]]
    picked += [n[0] for n in nodes]   # top up to 24
    return list(dict.fromkeys(picked))[:24]


def _cases(graph) -> list[dict]:
    cases = []
    sample = _sample(graph)
    for k, node in enumerate(sample):
        for sources in SUBSETS:
            cases.append({"node": node, "domain": None, "sources": sources})
        for j, domain in enumerate(ALL_LABELS):
            cases.append({"node": node, "domain": domain, "sources": SUBSETS[(k + j) % 7]})
        cases.append({"node": node, "domain": None, "sources": list(reversed(SOURCES))})   # client order is kept
        for offset, limit in OFFSETS_LIMITS:
            cases.append({"node": node, "domain": None, "sources": list(SOURCES), "offset": offset, "limit": limit})
    return cases


def test_export_graph_shape_and_json_roundtrip(setup):
    _, graph, pid = setup
    assert graph["persona"] == pid and graph["sources"] == list(SOURCES)
    assert graph["nodes"][graph["root"]][3] == pid
    assert _canonical(graph) == _canonical(json.loads(json.dumps(graph)))
    assert len(_sample(graph)) >= 20


def test_js_focus_and_path_match_server(setup, tmp_path):
    client, graph, pid = setup
    cases = _cases(graph)
    assert len(_sample(graph)) >= 20
    expected = []
    for c in cases:
        params = {"node": c["node"], "sources": ",".join(c["sources"]), "offset": c.get("offset", 0), "limit": c.get("limit", 50)}
        if c["domain"] is not None:
            params["domain"] = c["domain"]
        r = client.get("/focus", params=params)
        assert r.status_code == 200, r.text
        expected.append(r.json())
    paths = []
    for node in _sample(graph) + ["https://example.org/not-in-the-graph"]:
        for sources in SUBSETS:
            r = client.get("/path", params={"node": node, "sources": ",".join(sources)})
            assert r.status_code == 200, r.text
            paths.append({"node": node, "sources": sources, "expected": r.json()})
    assert any(p["expected"]["nodes"] for p in paths) and any(not p["expected"]["nodes"] for p in paths)
    data = tmp_path / "parity.json"
    data.write_text(json.dumps({"graph": graph, "cases": cases, "paths": paths}), encoding="utf-8")
    got = run_js(f"""
const fs = await import('node:fs');
const {{ graph, cases, paths }} = JSON.parse(fs.readFileSync({json.dumps(str(data))}, 'utf8'));
out({{
  focus: cases.map((c) => S.focus(graph, c)),
  path: paths.map((p) => S.pathTo(graph, p.node, p.sources)),
}});
""", S="static_graph.js")
    for c, want, have in zip(cases, expected, got["focus"]):
        assert _canonical(have) == _canonical(want), c
    for p, have in zip(paths, got["path"]):
        assert _canonical(have) == _canonical(p["expected"]), p["node"]
