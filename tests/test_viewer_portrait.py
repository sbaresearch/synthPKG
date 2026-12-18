"""Portrait route (GET /portrait/{persona}) and the profile `portrait` field."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.jsharness import run_js
from viewer.app import create_app

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def test_profile_has_portrait_url_when_file_exists(client):
    assert client.get("/profile", params={"persona": "persona_001"}).json()["portrait"] == "/portrait/persona_001"


def test_profile_portrait_none_when_absent(client):
    assert client.get("/profile", params={"persona": "persona_002"}).json()["portrait"] is None


def test_portrait_route_serves_svg(client):
    r = client.get("/portrait/persona_001")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in r.content


def test_portrait_route_rejects_traversal(client):
    for path in ("/portrait/..%2F..%2Fetc", "/portrait/persona_001%2F..", "/portrait/nope", "/portrait/persona_002"):
        assert client.get(path).status_code == 404, path


def test_panel_renders_img():
    got = run_js("""
out([P.profileHtml({id: "persona_001", name: "X", portrait: "/portrait/persona_001", private_fields: [], hubs: []}),
     P.profileHtml({name: "X", portrait: null, private_fields: [], hubs: []})]);
""", P="panel.js")
    assert '<img class="portrait" src="portrait/persona_001"' in got[0]   # relative: the server's "/portrait/.." would 404 under a sub-path
    assert got[0].index("<img") < got[0].index("<h2")
    assert "portrait" not in got[1]
