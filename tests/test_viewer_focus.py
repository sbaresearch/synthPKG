"""GET /focus: one page of a node's direct relations, ordered and paged by the server."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.detail import FOCUS_LIMIT, MAX_FOCUS_LIMIT

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
DATA = "https://w3id.org/synthpkg/data/AT_student/"
HUB = DATA + "big_hub"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def _ids(body):
    return [n["id"].rsplit("/", 1)[-1] for n in body["nodes"]]


def test_defaults():
    assert FOCUS_LIMIT == 50 and MAX_FOCUS_LIMIT == 200


def test_paging_boundary_50_then_1(client):
    first = client.get("/focus", params={"node": HUB}).json()
    assert first["total"] == 51 and first["offset"] == 0 and first["limit"] == 50
    assert len(first["nodes"]) == 50 and len(first["links"]) == 50
    assert _ids(first) == [f"big_item_{i:02d}" for i in range(50)]
    assert first["node"]["id"] == HUB and first["node"]["degree"] == 51
    second = client.get("/focus", params={"node": HUB, "offset": 50}).json()
    assert _ids(second) == ["big_item_50"] and second["total"] == 51


def test_pages_are_stable(client):
    a = client.get("/focus", params={"node": HUB, "offset": 10, "limit": 5}).json()
    b = client.get("/focus", params={"node": HUB, "offset": 10, "limit": 5}).json()
    assert _ids(a) == _ids(b) == [f"big_item_{i:02d}" for i in range(10, 15)]


def test_offset_past_end_is_empty(client):
    body = client.get("/focus", params={"node": HUB, "offset": 60}).json()
    assert body["nodes"] == [] and body["links"] == [] and body["total"] == 51 and body["offset"] == 60


def test_limit_is_capped_at_200(client):
    body = client.get("/focus", params={"node": HUB, "limit": 500}).json()
    assert body["limit"] == 200 and len(body["nodes"]) == 51


def test_persona_with_domain(client):
    body = client.get("/focus", params={"node": DATA + "persona_001", "domain": "finance", "sources": "observed"}).json()
    head = body["node"]
    assert head["type"] == "Persona" and head["persona"] == "persona_001" and head["domain"] == "core"
    assert body["total"] == 1 and _ids(body) == ["persona_001_tx_0"]
    assert body["links"][0] == {"source": DATA + "persona_001", "target": DATA + "persona_001_tx_0",
                                "predicate": "hasTransaction", "domain": "finance",
                                "source_graph": ["observed"], "count": 1}


def test_order_is_predicate_then_label_then_id(client):
    body = client.get("/focus", params={"node": DATA + "persona_001", "sources": "observed"}).json()
    assert [l["predicate"] for l in body["links"]] == [
        "attendee", "hasEvent", "hasMedication", "hasTransaction", "img", "knows", "knows", "usesDevice", "zzzUnmappedPredicate"]


def test_private_only_link_and_dpv_prop(client):
    body = client.get("/focus", params={"node": DATA + "persona_001", "domain": "health"}).json()
    cond = next(l for l in body["links"] if l["predicate"] == "hasCondition")
    assert cond["source_graph"] == ["private"]
    node = next(n for n in body["nodes"] if n["id"].endswith("persona_001_condition_0"))
    assert node["props"]["hasSensitivityLevel"] == "SensitivePersonalData"


def test_unknown_node_is_empty_page(client):
    body = client.get("/focus", params={"node": DATA + "does_not_exist"}).json()
    assert body["total"] == 0 and body["nodes"] == [] and body["node"]["degree"] == 0


@pytest.mark.parametrize("params", [
    {"node": HUB, "offset": -1}, {"node": HUB, "limit": 0}, {"node": HUB, "domain": "bogus"},
    {"node": HUB, "sources": "nope"}, {},
])
def test_bad_params_422(client, params):
    assert client.get("/focus", params=params).status_code == 422


def test_incoming_relations_keep_their_direction(client):
    body = client.get("/focus", params={"node": DATA + "persona_001", "domain": "calendar", "sources": "observed"}).json()
    assert body["total"] == 2 and len(body["links"]) == 2
    pair = {(l["predicate"], l["source"], l["target"]) for l in body["links"]}
    assert pair == {("attendee", DATA + "persona_001_appt_0", DATA + "persona_001"),
                    ("hasEvent", DATA + "persona_001", DATA + "persona_001_appt_0")}
    assert _ids(body) == ["persona_001_appt_0", "persona_001_appt_0"]


def test_mutual_relation_is_two_directed_items_without_duplicates(client):
    body = client.get("/focus", params={"node": DATA + "persona_001", "sources": "observed"}).json()
    knows = [(l["source"], l["target"]) for l in body["links"] if l["predicate"] == "knows"]
    assert (DATA + "persona_001", DATA + "contact_shared") in knows
    assert (DATA + "contact_shared", DATA + "persona_001") in knows   # contact_shared knows persona_001 back
    keys = [(l["source"], l["predicate"], l["target"]) for l in body["links"]]
    assert len(keys) == len(set(keys)) == body["total"]
