import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.fs import normalise
from viewer.picker import picker_available

FIXTURES = Path("tests/fixtures/viewer")


@pytest.fixture
def client(viewer_run):
    return TestClient(create_app())


def _copy(viewer_run, dest):
    shutil.copytree(viewer_run, dest)
    return dest


def test_starts_empty(client):
    assert client.get("/session").json() == {"run": None, "persona": None, "flat": False, "suggested_path": None,
                                           "picker": picker_available()}
    assert client.get("/personas").json() == []
    assert client.get("/status").json()["provenance"] is False
    assert client.get("/profile", params={"persona": "persona_001"}).status_code == 409
    assert client.get("/stats", params={"personas": "persona_001"}).status_code == 409
    assert client.post("/reload").status_code == 409
    assert client.post("/run/persona/persona_001").status_code == 409


def test_suggested_path_is_reported(viewer_run):
    c = TestClient(create_app(suggested_path="/x/y"))
    assert c.get("/session").json()["suggested_path"] == "/x/y"


def test_run_load(client, viewer_run):
    r = client.post("/run", json={"path": str(viewer_run) + "/"})
    assert r.status_code == 200 and r.json()["personas"] == ["persona_001"]
    assert r.json()["config"]["image"]["model"] == "gpt-image-2"
    assert client.get("/session").json()["persona"] is None
    assert client.post("/run", json={"path": str(viewer_run / "nope")}).status_code == 404
    empty = viewer_run.parent / f"{viewer_run.name}-empty"   # not the shared parent: other tests may write runs there
    empty.mkdir(exist_ok=True)
    r = client.post("/run", json={"path": str(empty)})
    assert r.status_code == 422 and r.json()["detail"] == "no out/persona_* found here"
    assert client.get("/session").json()["run"]["path"] == str(viewer_run.resolve())


def test_bad_config_is_422(viewer_run, tmp_path):
    run = _copy(viewer_run, tmp_path / "r")
    (run / "llm-config.json").write_text("{nope")
    c = TestClient(create_app())
    r = c.post("/run", json={"path": str(run)})
    assert r.status_code == 422 and "cannot parse llm-config.json" in r.json()["detail"]


def test_persona_load_and_guard(client, viewer_run):
    client.post("/run", json={"path": str(viewer_run)})
    assert client.post("/run/persona/persona_999").status_code == 404
    r = client.post("/run/persona/persona_001")
    assert r.status_code == 200 and r.json()["warnings"] == []
    assert client.get("/profile", params={"persona": "persona_001"}).status_code == 200
    assert client.get("/profile", params={"persona": "persona_002"}).status_code == 409
    assert "not in the loaded run" in client.get("/profile", params={"persona": "persona_002"}).json()["detail"]
    assert client.get("/stats", params={"personas": "persona_002"}).status_code == 409
    assert client.get("/portrait/persona_001").status_code == 200
    assert client.get("/persona/persona_002/card").status_code == 409
    card = client.get("/persona/persona_001/card").json()
    assert card["available"] is True and card["identity"]["occupation"] == "Retired" and card["private"]
    assert client.post("/reload").status_code == 200
    assert client.get("/session").json()["persona"] == "persona_001"


def test_card_before_persona_is_409(client, viewer_run):
    client.post("/run", json={"path": str(viewer_run)})
    assert client.get("/persona/persona_001/card").status_code == 409


def test_switching_run_clears_persona(viewer_run, tmp_path):
    run2 = _copy(viewer_run, tmp_path / "run2")
    c = TestClient(create_app())
    c.post("/run", json={"path": str(viewer_run)})
    assert c.post("/run/persona/persona_001").status_code == 200
    assert c.post("/run", json={"path": str(run2)}).status_code == 200
    assert c.get("/session").json()["persona"] is None
    assert c.get("/timeline", params={"persona": "persona_001"}).status_code == 409


def test_failed_run_keeps_session(client, viewer_run, tmp_path):
    empty = tmp_path / "empty"   # not viewer_run.parent: that is the shared worker temp dir other tests fill
    empty.mkdir()
    client.post("/run", json={"path": str(viewer_run)})
    client.post("/run/persona/persona_001")
    assert client.post("/run", json={"path": str(empty)}).status_code == 422
    assert client.get("/session").json()["persona"] == "persona_001"
    assert client.get("/profile", params={"persona": "persona_001"}).status_code == 200


def test_missing_graph_file_keeps_previous_persona(viewer_run, tmp_path):
    run = _copy(viewer_run, tmp_path / "r")
    p2 = run / "out" / "persona_002"
    p2.mkdir()
    shutil.copy(run / "out" / "persona_001" / "persona_card.ttl", p2 / "persona_card.ttl")
    c = TestClient(create_app())
    assert c.post("/run", json={"path": str(run)}).status_code == 200
    assert c.post("/run/persona/persona_001").status_code == 200
    r = c.post("/run/persona/persona_002")
    assert r.status_code == 422 and "observed_pkg.ttl" in r.json()["detail"]
    assert c.get("/session").json()["persona"] == "persona_001"
    assert c.get("/profile", params={"persona": "persona_001"}).status_code == 200


def test_card_missing_file(viewer_run, tmp_path):
    run = _copy(viewer_run, tmp_path / "r")
    (run / "out" / "persona_001" / "persona_card.ttl").unlink()
    c = TestClient(create_app())
    c.post("/run", json={"path": str(run)})
    c.post("/run/persona/persona_001")
    card = c.get("/persona/persona_001/card").json()
    assert card["available"] is False and card["goals"] == [] and card["identity"]["occupation"] is None
    assert card["private"]


def test_flat_mode_still_works():
    c = TestClient(create_app(FIXTURES))
    assert c.get("/session").json()["flat"] is True
    assert c.get("/profile", params={"persona": "persona_002"}).status_code == 200
    card = c.get("/persona/persona_002/card").json()
    assert card["available"] is False and "private" in card
    assert c.post("/reload").status_code == 200


def test_flat_mode_persona_open():
    c = TestClient(create_app(FIXTURES))
    r = c.post("/run/persona/persona_002")
    assert r.status_code == 200 and r.json()["persona"] == "persona_002"
    assert c.post("/run/persona/persona_999").status_code == 404
    assert c.get("/session").json()["persona"] is None


def test_empty_persona_open_is_409(client):
    assert client.post("/run/persona/persona_002").status_code == 409


def test_reload_without_persona_rereads_run(viewer_run, tmp_path):
    run = _copy(viewer_run, tmp_path / "r")
    c = TestClient(create_app())
    c.post("/run", json={"path": str(run)})
    shutil.copytree(run / "out" / "persona_001", run / "out" / "persona_002")
    r = c.post("/reload")
    assert r.status_code == 200
    body = r.json()
    assert body["persona"] is None and "persona_002" in body["run"]["personas"]
    assert "persona_002" in c.get("/session").json()["run"]["personas"]


def test_reload_body_with_persona(client, viewer_run):
    client.post("/run", json={"path": str(viewer_run)})
    client.post("/run/persona/persona_001")
    body = client.post("/reload").json()
    assert body["persona"] == "persona_001" and body["run"]["personas"] == ["persona_001"]


def test_bad_paths_are_not_500(client):
    r = client.post("/run", json={"path": "~nosuchuser_xyz/x"})
    assert r.status_code in (403, 422)
    assert client.post("/run", json={"path": "a\x00b"}).status_code == 422


def test_normalise(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert normalise(" ~/x/ ") == (tmp_path / "x").resolve()
    for bad in ("a\x00b", "~nosuchuser_xyz/x"):
        with pytest.raises(ValueError, match="invalid path"):
            normalise(bad)


def test_run_load_accepts_a_single_flat_persona_folder(viewer_run):
    """The Load box (POST /run) takes a folder holding observed_pkg.ttl, like a startup path does."""
    flat = FIXTURES.resolve()
    c = TestClient(create_app())
    r = c.post("/run", json={"path": str(flat)})
    assert r.status_code == 200
    body = r.json()
    assert body["flat"] is True and body["personas"]
    s = c.get("/session").json()
    assert s["flat"] is True and s["run"] is None
    pid = body["personas"][0]
    assert [p["id"] for p in c.get("/personas").json()] == body["personas"]
    assert c.post(f"/run/persona/{pid}").status_code == 200
    assert c.get("/profile", params={"persona": pid}).status_code == 200
    # a run afterwards replaces flat mode
    assert c.post("/run", json={"path": str(viewer_run)}).status_code == 200
    assert c.get("/session").json()["flat"] is False


def test_persona_mismatch_stays_409_with_a_clear_message(viewer_run):
    """A persona other than the loaded one is never served silently: 409 and the loaded persona is kept."""
    c = TestClient(create_app())
    c.post("/run", json={"path": str(viewer_run)})
    assert c.post("/run/persona/persona_001").status_code == 200
    for pid in ("persona_002", "persona_AT_student"):
        r = c.get("/profile", params={"persona": pid})
        assert r.status_code == 409
        assert "not in the loaded run" in r.json()["detail"] and "persona_001" in r.json()["detail"]
    assert c.get("/session").json()["persona"] == "persona_001"
