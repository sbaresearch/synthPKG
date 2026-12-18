"""The static Pages exporter (viewer/export.py): layout, parity with the live API, determinism, containment."""
import itertools
import json
import shutil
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


def _tree(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_export_deterministic(viewer_run, tmp_path):
    """Two exports in separate processes with different hash seeds must be byte-identical."""
    import os
    import subprocess
    import sys
    root = Path(__file__).resolve().parent.parent
    run = tmp_path / "run"
    shutil.copytree(viewer_run, run)
    # Several classes on one node: the classes table is interned in iteration order, which hash seeds shuffle.
    classes = ", ".join(f"<https://example.org/C{c}>" for c in "ABCDEFGHIJ")
    with open(next(run.rglob("private_truth.ttl")), "a", encoding="utf-8") as f:
        f.write(f"\n<https://w3id.org/synthpkg/data/AT_student/persona_001> a {classes} .\n")
    outs = []
    for seed in ("1", "2"):
        out = tmp_path / f"seed{seed}"
        subprocess.run([sys.executable, "-m", "viewer.export", "--collection", str(run), "--out", str(out)],
                       check=True, cwd=root, env={**os.environ, "PYTHONHASHSEED": seed}, capture_output=True)
        outs.append(_tree(out))
    assert outs[0].keys() == outs[1].keys()
    assert [k for k in outs[0] if outs[0][k] != outs[1][k]] == []


def test_export_refuses_unrelated_non_empty_out(viewer_run, tmp_path):
    victim = tmp_path / "docs"
    victim.mkdir()
    (victim / "precious.txt").write_text("keep")
    with pytest.raises(ValueError, match="not a previous export"):
        export(viewer_run, victim)
    assert (victim / "precious.txt").read_text() == "keep"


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
    (out / "data").mkdir(parents=True)
    (out / "data/index.json").write_text("{}", encoding="utf-8")   # marks out as a previous export
    (out / "stale.txt").write_text("old", encoding="utf-8")
    export(viewer_run, out)
    assert sibling.read_text(encoding="utf-8") == "keep"
    assert not (out / "stale.txt").exists() and (out / "index.html").is_file()


def test_personas_order_and_validation(viewer_run, tmp_path):
    (pid,) = _pids(viewer_run)
    export(viewer_run, tmp_path / "o", personas=[pid])
    assert json.loads((tmp_path / "o/data/index.json").read_text(encoding="utf-8"))["order"] == [pid]
    with pytest.raises(ValueError, match="unknown: \\['nope'\\]"):
        export(viewer_run, tmp_path / "bad", personas=[pid, "nope"])
    with pytest.raises(ValueError, match="omitted"):
        export(viewer_run, tmp_path / "bad", personas=[])


def test_default_index_has_no_order(built):
    _, out, _ = built
    assert "order" not in json.loads((out / "data/index.json").read_text(encoding="utf-8"))
