"""GET /rhythm: weekday x hour grids for calls and events, weekday counts for messages, visits and transactions."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.rhythm import daily, hour_of, hourly

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def _cells(grid):
    return [(w, h, c) for w, row in enumerate(grid) for h, c in enumerate(row) if c]


def test_rhythm_of_persona_005(client):
    body = client.get("/rhythm", params={"persona": "persona_005"}).json()
    calls, events = body["hourly"]
    assert (calls["kind"], calls["total"], calls["peak"], _cells(calls["grid"])) == (
        "calls", 3, {"weekday": 0, "hour": 10, "count": 2}, [(0, 10, 2), (1, 18, 1)])
    assert (events["kind"], events["total"], events["peak"], _cells(events["grid"])) == (
        "events", 2, {"weekday": 0, "hour": 9, "count": 1}, [(0, 9, 1), (5, 19, 1)])
    assert [(d["kind"], d["counts"], d["total"], d["peak"]) for d in body["daily"]] == [
        ("messages", [0, 0, 1, 0, 0, 0, 0], 1, {"weekday": 2, "count": 1}),
        ("visits", [1, 1, 0, 0, 0, 1, 1], 4, {"weekday": 0, "count": 1}),
        ("transactions", [0, 0, 2, 0, 1, 0, 2], 5, {"weekday": 2, "count": 2}),
    ], "weekday 0 = Monday; ties go to the earliest weekday"


def test_date_only_and_bad_values_are_not_hourly():
    assert [hour_of(v) for v in ("2024-06-03T10:30:00", "2024-06-03", "2024-06-03T25:00:00", "2024-06-03Txx")] == [10, None, None, None]
    h = hourly(["2024-06-03", "2024-06-04T00:30:00", "--08-19"])
    assert h["total"] == 1 and h["peak"] == {"weekday": 1, "hour": 0, "count": 1}
    assert daily(["--08-19", "2024-02-30"]) == {"counts": [0] * 7, "total": 0, "peak": None}


def test_rhythm_empty_persona_and_errors(client):
    body = client.get("/rhythm", params={"persona": "persona_003"}).json()
    assert [h["total"] for h in body["hourly"]] == [0, 0] and all(h["peak"] is None for h in body["hourly"])
    assert len(body["hourly"][0]["grid"]) == 7 and len(body["hourly"][0]["grid"][0]) == 24
    assert client.get("/rhythm", params={"persona": "persona_999"}).status_code == 404
