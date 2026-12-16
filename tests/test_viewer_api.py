"""HTTP surface of the viewer: query parsing, validation, removed endpoints."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def test_personas(client):
    r = client.get("/personas")
    assert r.status_code == 200
    assert [p["id"] for p in r.json()] == ["persona_001", "persona_002", "persona_003", "persona_004", "persona_005"]


def test_stats(client):
    r = client.get("/stats", params={"personas": "persona_001,persona_002", "depth": 1})
    assert r.status_code == 200
    body = r.json()
    assert set(body["personas"]) == {"persona_001", "persona_002"} and "commute" in body["domains"]
    assert client.get("/stats", params={"personas": "persona_001", "depth": 4}).status_code == 422
    assert client.get("/stats", params={"personas": "persona_999"}).status_code == 404


def test_reload(client):
    assert client.post("/reload").status_code == 200
    assert client.get("/personas").status_code == 200


def test_missing_out_dir_fails_at_startup(tmp_path):
    with pytest.raises(FileNotFoundError):
        create_app(tmp_path)


@pytest.mark.parametrize("path", ["/graph?personas=persona_001", "/detail?personas=persona_001",
                                  "/expand?node=x", "/expand_all?personas=persona_001"])
def test_removed_endpoints_404(client, path):
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/", "/static/main.js", "/static/vendor/force-graph.min.js"])
def test_static_responses_are_not_cached(client, path):
    r = client.get(path)
    assert r.status_code == 200 and r.headers.get("cache-control") == "no-cache"
