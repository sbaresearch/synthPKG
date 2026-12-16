"""The viewer opens the released collections (builder layout ``<DIR>/<LOC>_<archetype>/persona_NNN/``)."""
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.run import load_persona, open_run, persona_dir, run_summary

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "collections" / "synthpkg-60"


@pytest.fixture()
def mini(tmp_path, viewer_run):
    """Two groups in the builder layout, from the small offline viewer fixture."""
    out = tmp_path / "synthpkg-2"
    for group in ("PL_expat", "DE_student"):
        shutil.copytree(viewer_run / "out" / "persona_001", out / group / "persona_001")
        shutil.copy(viewer_run / "out" / "background_kg.ttl", out / group / "background_kg.ttl")
    (out / "manifest.json").write_text("{}")
    return out


def test_viewer_loads_mini(mini):
    run = open_run(mini)
    assert run.layout == "collection" and run.personas == ("DE_student", "PL_expat")
    store = load_persona(run, "PL_expat")
    assert [p["id"] for p in store.personas()] == ["PL_expat"]
    assert store.paths.background is not None and store.warnings == []

    client = TestClient(create_app())
    summary = client.post("/run", json={"path": str(mini)}).json()
    assert summary["personas"] == ["DE_student", "PL_expat"] and summary["layout"] == "collection"
    assert client.post("/run/persona/PL_expat").status_code == 200
    assert client.get("/profile", params={"persona": "PL_expat"}).status_code == 200
    assert client.get("/persona/PL_expat/card").json()["available"] is True
    assert client.get("/portrait/PL_expat").status_code == 200
    assert client.post("/run/persona/nobody").status_code == 404


def test_observed_only_export_opens(mini):
    for f in mini.glob("*/persona_001/private_truth.ttl"):
        f.unlink()
    store = load_persona(open_run(mini), "PL_expat")
    assert "no private graph" in store.warnings


@pytest.mark.skipif(not CORE.is_dir(), reason="collections/synthpkg-60 not built")
def test_viewer_loads_core_index():
    t0 = time.monotonic()
    run = open_run(CORE)
    index = time.monotonic() - t0
    assert len(run.personas) == 60 and index < 5   # a directory listing, no graph parsed
    pid = "AT_expat"
    t0 = time.monotonic()
    store = load_persona(run, pid)
    assert time.monotonic() - t0 < 30
    assert [p["id"] for p in store.personas()] == [pid]
    assert persona_dir(run, pid) == CORE / pid / "persona_001"
    print(f"core index {index:.3f}s, persona load {time.monotonic() - t0:.1f}s")


def test_summary_persona_info_collection(mini):
    info = run_summary(open_run(mini))["persona_info"]
    assert [i["id"] for i in info] == ["DE_student", "PL_expat"]
    assert [i["country"] for i in info] == ["DE", "PL"]
    assert all(i["name"] for i in info)


def test_summary_persona_info_missing_card(mini):
    (mini / "DE_student" / "persona_001" / "persona_card.ttl").unlink()
    info = run_summary(open_run(mini))["persona_info"]
    assert info[0]["name"] == "DE_student"
