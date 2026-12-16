"""path_to / GET /path: the chain from the persona to any node."""
import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.detail import DetailView, path_to
from viewer.graph import GraphStore

from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
DATA = "https://w3id.org/synthpkg/data/AT_student/"
PERSONA = DATA + "persona_001"


@pytest.fixture(scope="module")
def store():
    return GraphStore(FIXTURES)


@pytest.fixture(scope="module")
def client(viewer_run):
    c = TestClient(create_app())
    c.post("/run", json={"path": str(viewer_run)})
    assert c.post("/run/persona/persona_001").status_code == 200
    return c


def test_path_to_direct_neighbour(client):
    body = client.get("/focus", params={"node": PERSONA}).json()
    target = body["nodes"][0]["id"]
    got = client.get("/path", params={"node": target}).json()
    assert len(got["nodes"]) == 2 and got["nodes"][0]["id"] == PERSONA and got["nodes"][1]["id"] == target
    assert len(got["links"]) == 1


def test_path_to_deeper_node_is_connected(client):
    body = client.get("/focus", params={"node": PERSONA}).json()
    for n in body["nodes"]:
        sub = client.get("/focus", params={"node": n["id"]}).json()
        deep = [m["id"] for m in sub["nodes"] if m["id"].startswith("http") and m["id"] != PERSONA and m["id"] not in {x["id"] for x in body["nodes"]}]
        if deep:
            got = client.get("/path", params={"node": deep[0]}).json()
            ids = [x["id"] for x in got["nodes"]]
            assert ids[0] == PERSONA and ids[-1] == deep[0] and len(ids) >= 3
            for a, b, l in zip(ids, ids[1:], got["links"]):
                assert {l["source"], l["target"]} == {a, b}
            return
    pytest.skip("fixture has no node two hops from the persona")


def test_path_to_unreachable_returns_none(store):
    assert path_to(store, "persona_001", DATA + "nowhere") is None


def test_path_to_direct_neighbour_store(store):
    target = DetailView(store).focus(PERSONA, ["observed"], None)["nodes"][0]["id"]
    got = path_to(store, "persona_001", target, ["observed"])
    assert [n["id"] for n in got["nodes"]] == [PERSONA, target]


def test_path_endpoint_empty_for_unknown(client):
    assert client.get("/path", params={"node": "urn:x:none"}).json() == {"nodes": [], "links": []}
