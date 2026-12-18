"""The static Pages exporter (viewer/export.py): layout, parity with the live API, determinism, containment."""
import itertools
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.jsharness import run_js
from viewer.app import create_app
from viewer.export import SUBSETS, VIEWS, export
from viewer.graph import SOURCES
from viewer.run import open_run


@pytest.fixture(scope="module")
def built(viewer_run, tmp_path_factory):
    out = tmp_path_factory.mktemp("export") / "out"
    summary = export(viewer_run, out)
    return viewer_run, out, summary


def _pids(run):
    return sorted(open_run(run).personas)


def test_export_layout(built):
    run, out, summary = built
    pids = _pids(run)
    index = json.loads((out / "data/index.json").read_text(encoding="utf-8"))
    client = TestClient(create_app(None))
    client.post("/run", json={"path": str(run)})
    expected = []
    for pid in pids:
        client.post(f"/run/persona/{pid}")
        expected += client.get("/personas").json()
    assert index["personas"] == expected
    assert set(index["warnings"]) == set(pids)
    assert (out / "index.html").is_file() and (out / "static/main.js").is_file()
    assert (out / "static/vendor").is_dir() and not (out / "static/index.html").exists()
    for pid in pids:
        d = out / "data" / pid
        names = {"card.json", "portrait.png", "stats.json", "timeline.json", "exposure.json", "graph.json"}
        names |= {f"{v}-{'+'.join(s)}.json" for v in VIEWS for s in SUBSETS}
        assert len(SUBSETS) == 7
        assert {p.name for p in d.iterdir()} == names
    assert summary["personas"] == len(pids)
    assert summary["files"] == sum(1 for p in out.rglob("*") if p.is_file())
    assert summary["bytes"] == sum(p.stat().st_size for p in out.rglob("*") if p.is_file())


def test_export_matches_api(built):
    run, out, _ = built
    client = TestClient(create_app(None))
    client.post("/run", json={"path": str(run)})
    for pid in _pids(run):
        client.post(f"/run/persona/{pid}")
        d = out / "data" / pid

        def same(name, url):
            assert json.loads((d / name).read_text(encoding="utf-8")) == client.get(url).json(), name

        same("card.json", f"/persona/{pid}/card")
        same("stats.json", f"/stats?personas={pid}&depth=1")
        same("timeline.json", f"/timeline?persona={pid}")
        same("exposure.json", f"/exposure?persona={pid}")
        for view, subset in itertools.product(VIEWS, SUBSETS):
            same(f"{view}-{'+'.join(subset)}.json", f"/{view}?persona={pid}&sources={','.join(subset)}")
        assert (d / "portrait.png").read_bytes() == client.get(f"/portrait/{pid}").content


def test_export_deterministic(viewer_run, built, tmp_path):
    _, first, _ = built
    export(viewer_run, tmp_path / "again")
    a = {p.relative_to(first): p.read_bytes() for p in first.rglob("*") if p.is_file()}
    b = {p.relative_to(tmp_path / "again"): p.read_bytes() for p in (tmp_path / "again").rglob("*") if p.is_file()}
    assert a == b


def test_static_key_normalises_order():
    key = run_js('out([A.staticKey("private,observed"), A.staticKey("observed,private"), A.staticKey(""), '
                 'A.staticKey(undefined), A.staticKey("background"), A.staticKey("background,observed")])', A="api.js")
    assert key == ["observed+private", "observed+private", "+".join(SOURCES), "+".join(SOURCES),
                   "background", "observed+background"]


def test_export_never_touches_siblings(viewer_run, tmp_path):
    sibling = tmp_path / "w3id" / "x.txt"
    sibling.parent.mkdir()
    sibling.write_text("keep", encoding="utf-8")
    out = tmp_path / "docs" / "viewer"
    out.mkdir(parents=True)
    (out / "stale.txt").write_text("old", encoding="utf-8")
    export(viewer_run, out)
    assert sibling.read_text(encoding="utf-8") == "keep"
    assert not (out / "stale.txt").exists() and (out / "index.html").is_file()
