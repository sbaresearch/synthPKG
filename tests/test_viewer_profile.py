"""GET /profile and the GraphStore persona subgraph it is built on."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.graph import GraphStore, _local

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
DATA = "https://w3id.org/synthpkg/data/AT_student/"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


@pytest.fixture(scope="module")
def store():
    return GraphStore(FIXTURES)


def test_persona_subjects_by_iri_prefix(store):
    names = sorted(_local(str(s)) for s in store.persona_subjects("persona_001"))
    assert names == sorted(["persona_001", "persona_001_medication_0", "persona_001_tx_0", "persona_001_appt_0",
                            "persona_001_gadget", "persona_001_mystery", "persona_001_condition_0", "persona_001_portrait"])


def test_cache_cleared_by_load(store):
    store.persona_subjects("persona_001")
    assert store.cache
    store.load()
    assert store.cache == {}


def test_profile_card_facts(client):
    body = client.get("/profile", params={"persona": "persona_004"}).json()
    assert body["id"] == "persona_004" and body["iri"] == DATA + "persona_004"
    assert (body["name"], body["sex"], body["archetype"], body["birth"]) == ("Dana Fixture", "woman", "office_worker", "--08-19")
    assert body["home"] == {"city": "Graz", "country": "AT", "private_address": True,
                            "address": {"street": "Fixture Gasse 4", "postal_code": None, "locality": "Graz"}}
    assert body["private_fields"] == ["hasApparentAge", "hasOccupation", "nationality", "workMode"]
    assert body["hubs"][0] == {"domain": "contacts", "triples": 2}
    assert not {"unknown", "core"} & {h["domain"] for h in body["hubs"]}


def test_hubs_in_domain_order_with_counts(client):
    body = client.get("/profile", params={"persona": "persona_001"}).json()
    assert [(h["domain"], h["triples"]) for h in body["hubs"]] == [
        ("health", 8), ("contacts", 3), ("calendar", 4), ("finance", 6), ("sensors", 1)]
    assert body["private_fields"] == ["hasCondition"]


def test_profile_private_only_persona(client):
    body = client.get("/profile", params={"persona": "persona_003"}).json()
    assert body["name"] == "Carol PrivateOnly"
    assert body["sex"] is None and body["archetype"] is None and body["birth"] is None and body["home"] is None
    assert body["private_fields"] == ["hasFullName", "nationality"]
    assert body["hubs"] == [{"domain": "contacts", "triples": 1}]


def test_profile_errors(client):
    assert client.get("/profile", params={"persona": "persona_999"}).status_code == 404
    assert client.get("/profile").status_code == 422


def test_profile_private_values_with_private_source(client):
    body = client.get("/profile", params={"persona": "persona_001", "sources": "observed,private"}).json()
    rows = body["private_values"]
    assert {"predicate": "hasCondition", "label": "persona_001_condition_0", "id": DATA + "persona_001_condition_0"} in rows
    assert [r["predicate"] for r in rows] == sorted(r["predicate"] for r in rows)
    body = client.get("/profile", params={"persona": "persona_004", "sources": "observed,private"}).json()
    assert body["home"]["address"] == {"street": "Fixture Gasse 4", "postal_code": None, "locality": "Graz"}
    row = {r["predicate"]: r for r in body["private_values"]}["hasOccupation"]
    assert row["label"] == "Accountant" and row["id"] == DATA + "persona_004_occupation"


def test_profile_without_private_source_hides_values(client):
    for params in ({"persona": "persona_004", "sources": "observed"}, {"persona": "persona_004"}):
        raw = client.get("/profile", params=params).text
        body = json.loads(raw)
        assert ("private_values" in body) == ("sources" not in params)
    raw = client.get("/profile", params={"persona": "persona_004", "sources": "observed"}).text
    body = json.loads(raw)
    assert "private_values" not in body and "address" not in body["home"] and "Fixture Gasse" not in raw
    assert body["home"]["private_address"] is True and body["private_fields"]


def test_profile_bad_sources(client):
    assert client.get("/profile", params={"persona": "persona_001", "sources": "bogus"}).status_code == 422


def test_profile_no_address_without_street(client):
    body = client.get("/profile", params={"persona": "persona_005", "sources": "observed,private"}).json()
    assert "address" not in body["home"] and body["home"]["private_address"] is False


def test_store_without_portrait_root_has_no_portrait():
    from viewer.graph import StorePaths
    from viewer.profile import portrait_path
    store = GraphStore.from_paths(StorePaths(observed=FIXTURES / "observed_pkg.ttl", private=FIXTURES / "private_truth.ttl"))
    assert portrait_path(store.out_dir, "persona_001") is None
