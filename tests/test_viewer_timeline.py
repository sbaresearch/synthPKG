"""GET /timeline: dated items of a persona, one rule per (types, start predicate, end predicate)."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.graph import _local
from viewer.timeline import RULES

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def _ids(client, **params):
    return [i["id"].rsplit("/", 1)[-1] for i in client.get("/timeline", params={"persona": "persona_004", **params}).json()["items"]]


def test_rules_use_the_predicates_found_in_out():
    assert {_local(str(p)) for _, p, _ in RULES} == {
        "startDate", "dateCreated", "refillDate", "orderDate", "dateModified", "resultTime", "onsetDate", "lifeEventDate", "validFrom"}


def test_items_of_persona_004(client):
    items = client.get("/timeline", params={"persona": "persona_004"}).json()["items"]
    assert [(i["id"].rsplit("/", 1)[-1], i["domain"], i["start"], i["end"]) for i in items] == [
        ("persona_004_salary_0", "finance", "2024-03-01", None),
        ("persona_004_trip_0", "travel", "2024-06-01", "2024-06-10"),
        ("persona_004_refill_0", "finance", "2024-06-05", None),
    ], "the refill (a Transaction with refillDate and orderDate) appears once"
    trip = items[1]
    assert trip["label"] == "Lisbon trip" and trip["type"] == "Interval" and trip["source"] == ["observed"]


def test_visa_is_a_dated_interval(client):
    items = client.get("/timeline", params={"persona": "persona_002"}).json()["items"]
    assert [(i["id"].rsplit("/", 1)[-1], i["type"], i["start"], i["end"], i["source"]) for i in items] == [
        ("persona_002_visa_0", "Visa", "2022-03-11", "2024-12-31", ["private"])]


def test_from_to_keep_overlapping_items(client):
    assert _ids(client, **{"from": "2024-06-02"}) == ["persona_004_trip_0", "persona_004_refill_0"]
    assert _ids(client, to="2024-05-31") == ["persona_004_salary_0"]
    assert _ids(client, **{"from": "2024-06-06", "to": "2024-06-09"}) == ["persona_004_trip_0"]


def test_persona_without_dated_items(client):
    assert client.get("/timeline", params={"persona": "persona_003"}).json() == {"items": []}


def test_timeline_errors(client):
    assert client.get("/timeline", params={"persona": "persona_999"}).status_code == 404
    assert client.get("/timeline", params={"persona": "persona_004", "from": "June"}).status_code == 422


def test_hubs_of_persona_004_include_dated_domains(client):
    hubs = client.get("/profile", params={"persona": "persona_004"}).json()["hubs"]
    assert [(h["domain"], h["triples"]) for h in hubs] == [("contacts", 2), ("finance", 15), ("travel", 12)]
