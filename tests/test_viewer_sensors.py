"""GET /sensors: daily series, activity intervals and the before/during/after summary."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.sensors import KINDS, epoch_day, summarize, window_means

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def test_window_means_on_a_hand_made_series():
    pts = {d: float(d) for d in range(10, 21)}          # day 10..20, value = day
    assert window_means(pts, 15, 16) == (12.0, 15.5, 18.5)  # 8..14 (8, 9 missing), 15..16, 17..23 (21..23 missing)
    assert window_means(pts, 30, 30) == (None, None, None)


def test_summarize_averages_occurrences_and_skips_empty_rows():
    series = {"steps": {d: 1000.0 * d for d in range(1, 11)}, "weight": {}}   # epoch days 1..10
    # gym on day 3: (1500, 3000, 7000); gym on day 7: (3500, 7000, 9000); the 1971 trip and weight have no values
    intervals = [{"kind": "gym", "start": "1970-01-04", "end": "1970-01-04"},
                 {"kind": "gym", "start": "1970-01-08", "end": "1970-01-08"},
                 {"kind": "trip", "start": "1971-01-01", "end": "1971-01-02"}]
    assert summarize(series, intervals) == [
        {"kind": "gym", "property": "steps", "n": 2, "before": 2500.0, "during": 5000.0, "after": 8000.0}]


def test_summary_handles_missing_windows():
    """An interval at the start of a series has no 'before' values: None, not 0 or NaN."""
    rows = summarize({"steps": {0: 10.0, 1: 20.0}}, [{"kind": "trip", "start": "1970-01-01", "end": "1970-01-01"}])
    assert rows == [{"kind": "trip", "property": "steps", "n": 1, "before": None, "during": 10.0, "after": 20.0}]


def test_sensors_of_persona_005(client):
    body = client.get("/sensors", params={"persona": "persona_005"}).json()
    assert [(s["property"], s["unit"], len(s["points"])) for s in body["series"]] == [("sleep", "hours", 10), ("steps", "steps/day", 10)]
    assert body["series"][1]["points"][0] == [epoch_day("2024-06-01"), 1000.0]
    assert [(i["kind"], i["id"].rsplit("/", 1)[-1], i["label"], i["start"], i["end"], i["source"]) for i in body["intervals"]] == [
        ("gym", "persona_005_visit_3", "Gym: City Sports Club", "2024-06-04", "2024-06-04", "observed"),
        ("sports_purchase", "persona_005_tx_0", "Sports purchase: SportX", "2024-04-10", "2024-04-10", "observed"),
        ("sports_purchase", "persona_005_tx_1", "Sports purchase: SportX", "2024-06-09", "2024-06-09", "observed"),
        ("trip", "persona_005_trip_0", "Vienna trip", "2024-06-06", "2024-06-07", "observed"),
        ("sick_leave", "persona_005_sickleave_0", "sick leave", "2024-06-05", "2024-06-05", "private"),
    ]
    steps = {r["kind"]: (r["n"], r["before"], r["during"], r["after"]) for r in body["summary"] if r["property"] == "steps"}
    assert steps == {"gym": (1, 2000.0, 4000.0, 7500.0), "sports_purchase": (2, 5000.0, 9000.0, 10000.0),
                     "trip": (1, 3000.0, 6500.0, 9000.0), "sick_leave": (1, 2500.0, 5000.0, 8000.0)}
    assert [r["kind"] for r in body["summary"]] == [k for k in KINDS[:4] for _ in (0, 1)], "kinds in KINDS order, sleep then steps"


def test_private_intervals_need_the_private_source(client):
    body = client.get("/sensors", params={"persona": "persona_005", "sources": "observed"}).json()
    assert "sick_leave" not in {i["kind"] for i in body["intervals"]}


def test_sensors_errors_and_empty(client):
    assert client.get("/sensors", params={"persona": "persona_999"}).status_code == 404
    assert client.get("/sensors", params={"persona": "persona_003"}).json() == {"series": [], "intervals": [], "summary": []}
