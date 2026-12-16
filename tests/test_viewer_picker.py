import builtins
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import viewer.picker as picker
from viewer.app import create_app
from viewer.picker import PickerUnavailable, pick_folder, picker_available


def _runner(code, out="", err=""):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, code, out, err)
    run.calls = calls
    return run


def test_zenity_selected_path():
    r = _runner(0, "/tmp/some/run\n")
    assert pick_folder(Path("/home/x"), {"DISPLAY": ":0"}, r) == Path("/tmp/some/run")
    assert r.calls[0][:3] == ["zenity", "--file-selection", "--directory"]
    assert r.calls[0][-1] == "/home/x/"


def test_zenity_cancel_is_none():
    assert pick_folder(None, {"DISPLAY": ":0"}, _runner(1)) is None


def test_zenity_error_is_unavailable():
    with pytest.raises(PickerUnavailable, match="boom"):
        pick_folder(None, {"DISPLAY": ":0"}, _runner(5, err="boom"))


def test_no_zenity_no_tkinter(monkeypatch):
    def missing(cmd, **kw):
        raise FileNotFoundError("zenity")
    real_import = builtins.__import__

    def fake_import(name, *a, **kw):
        if name.startswith("tkinter"):
            raise ImportError("no tkinter")
        return real_import(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(PickerUnavailable):
        pick_folder(None, {"DISPLAY": ":0"}, missing)


def test_no_display_is_unavailable():
    with pytest.raises(PickerUnavailable):
        pick_folder(None, {}, _runner(0, "/x"))


def test_picker_available(monkeypatch):
    assert picker_available({}) is False
    monkeypatch.setattr(picker.shutil, "which", lambda n: "/usr/bin/zenity")
    assert picker_available({"DISPLAY": ":0"}) is True
    assert picker_available({"WAYLAND_DISPLAY": "wayland-0"}) is True
    monkeypatch.setattr(picker.shutil, "which", lambda n: None)
    monkeypatch.setattr(picker, "_tkinter_importable", lambda: False)
    assert picker_available({"DISPLAY": ":0"}) is False


# --- API ---

@pytest.fixture
def client():
    return TestClient(create_app())


def test_session_has_picker_key(client):
    assert isinstance(client.get("/session").json()["picker"], bool)


def test_pick_returns_path(client, monkeypatch):
    seen = {}

    def fake(start=None):
        seen["start"] = start
        return Path("/tmp/chosen")
    monkeypatch.setattr("viewer.app.pick_folder", fake)
    r = client.post("/pick", json={"start": "/tmp"})
    assert r.status_code == 200 and r.json() == {"path": "/tmp/chosen"}
    assert seen["start"] == Path("/tmp")


def test_pick_cancel_is_null(client, monkeypatch):
    monkeypatch.setattr("viewer.app.pick_folder", lambda start=None: None)
    assert client.post("/pick", json={"start": None}).json() == {"path": None}


def test_pick_unavailable_is_503(client, monkeypatch):
    def boom(start=None):
        raise PickerUnavailable("no display")
    monkeypatch.setattr("viewer.app.pick_folder", boom)
    r = client.post("/pick", json={})
    assert r.status_code == 503 and r.json()["detail"] == "folder dialog unavailable"


def test_pick_while_open_is_409(client, monkeypatch):
    import viewer.app as app_mod

    def nested(start=None):
        assert client.post("/pick", json={}).status_code == 409
        return None
    monkeypatch.setattr(app_mod, "pick_folder", nested)
    assert client.post("/pick", json={}).status_code == 200
    # lock released afterwards
    monkeypatch.setattr(app_mod, "pick_folder", lambda start=None: None)
    assert client.post("/pick", json={}).status_code == 200


def test_run_outside_old_roots_loads(viewer_run, tmp_path):
    import shutil
    run = tmp_path / "elsewhere"
    shutil.copytree(viewer_run, run)
    c = TestClient(create_app())
    r = c.post("/run", json={"path": str(run)})
    assert r.status_code == 200 and r.json()["personas"] == ["persona_001"]


def test_macos_uses_osascript():
    r = _runner(0, "/Users/me/out/demo/\n")
    assert pick_folder(None, {}, r, platform="darwin") == Path("/Users/me/out/demo")
    assert r.calls[0][:2] == ["osascript", "-e"]
    assert "choose folder" in r.calls[0][2]


def test_macos_cancel_is_none():
    r = _runner(1, err="execution error: User canceled. (-128)")
    assert pick_folder(None, {}, r, platform="darwin") is None


def test_macos_error_and_missing_osascript():
    with pytest.raises(PickerUnavailable, match="boom"):
        pick_folder(None, {}, _runner(1, err="boom"), platform="darwin")

    def missing(cmd, **kw):
        raise FileNotFoundError("osascript")
    with pytest.raises(PickerUnavailable):
        pick_folder(None, {}, missing, platform="darwin")


def test_macos_availability_and_other_platforms(monkeypatch):
    monkeypatch.setattr(picker.shutil, "which", lambda n: "/usr/bin/osascript")
    assert picker_available({}, "darwin") is True
    monkeypatch.setattr(picker.shutil, "which", lambda n: None)
    assert picker_available({}, "darwin") is False
    monkeypatch.setattr(picker, "_tkinter_importable", lambda: True)
    assert picker_available({}, "win32") is True      # tkinter, no DISPLAY needed
    assert picker_available({}, "linux") is False     # headless Linux stays on the text field
