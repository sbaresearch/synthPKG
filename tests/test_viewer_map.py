"""GET /map: placed places, visits in time order, commute routes, unplaced places, the private home only with private."""
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.graph import iso_day

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
DATA = "https://w3id.org/synthpkg/data/AT_student/"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def _local(iri):
    return iri.rsplit("/", 1)[-1]


def test_places_visits_routes_unplaced(client):
    body = client.get("/map", params={"persona": "persona_005"}).json()
    assert [(_local(p["id"]), p["name"], p["type"], p["visits"], p["first"], p["last"], p["private"]) for p in body["places"]] == [
        ("persona_005_location_home", "Home", "home", 0, None, None, True),
        ("persona_005_place_cafe", "Cafe Eins", "cafe", 2, "2024-06-01", "2024-06-03", False),
        ("persona_005_place_park", "Stadtpark", "park", 1, "2024-06-02T08:15:00", "2024-06-02T08:15:00", False),
    ]
    cafe = body["places"][1]
    assert (cafe["lat"], cafe["lon"]) == (46.6, 13.85)
    assert [(_local(v["id"]), _local(v["place"]), v["time"], v["purpose"], v["source"]) for v in body["visits"]] == [
        ("persona_005_visit_0", "persona_005_place_cafe", "2024-06-01", "cafe", "observed"),
        ("persona_005_visit_1", "persona_005_place_park", "2024-06-02T08:15:00", "leisure", "observed"),
        ("persona_005_visit_2", "persona_005_place_cafe", "2024-06-03", "cafe", "observed"),
    ], "only visits with a placed place, sorted by time"
    assert body["routes"] == [{"id": DATA + "persona_005_commute_route", "name": "persona_005_commute_route",
                               "points": [[46.6, 13.85], [46.61, 13.865], [46.62, 13.88]]}], "waypoints by waypointOrder"
    assert body["unplaced"] == [{"place": DATA + "persona_005_place_gym", "name": "City Sports Club", "type": "gym", "visits": 1}]
    assert body["span"] == {"start": "2024-06-01", "end": "2024-06-03"}


def test_private_home_only_with_private_source(client):
    body = client.get("/map", params={"persona": "persona_005", "sources": "observed"}).json()
    assert [_local(p["id"]) for p in body["places"]] == ["persona_005_place_cafe", "persona_005_place_park"]


def test_map_persona_without_visits(client):
    assert client.get("/map", params={"persona": "persona_003"}).json() == {
        "places": [], "visits": [], "routes": [], "unplaced": [], "span": {"start": None, "end": None}}


def test_map_errors(client):
    assert client.get("/map", params={"persona": "persona_999"}).status_code == 404
    assert client.get("/map", params={"persona": "persona_005", "sources": "observed,nope"}).status_code == 422
    assert client.get("/map").status_code == 422


def test_map_cached_until_reload(tmp_path):
    d = tmp_path / "viewer"
    shutil.copytree(FIXTURES, d)
    c = TestClient(create_app(d))
    first = c.get("/map", params={"persona": "persona_005"}).json()
    with open(d / "observed_pkg.ttl", "a") as f:
        f.write('\ndata:persona_005_visit_9 a synthpkg:LocationVisit ; schema:startDate "2024-06-09"^^xsd:date ;\n'
                '    synthpkg:visitedPlace data:persona_005_place_park .\n')
    assert c.get("/map", params={"persona": "persona_005"}).json() == first, "cached until reload"
    c.post("/reload")
    again = c.get("/map", params={"persona": "persona_005"}).json()
    assert len(again["visits"]) == 4 and again["span"]["end"] == "2024-06-09"


def test_iso_day():
    assert [iso_day(v) for v in ("2024-06-02T08:15:00", "2024-06-01", "--08-19", "2024-02-30", None, "")] == [
        "2024-06-02", "2024-06-01", None, None, None, None]
