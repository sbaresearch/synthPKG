"""GET /finance: spending per category and month, income, merchants, salary deposits and job changes."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.finance import month_range

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
DATA = "https://w3id.org/synthpkg/data/AT_student/"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def test_finance_of_persona_005(client):
    body = client.get("/finance", params={"persona": "persona_005"}).json()
    assert body["months"] == ["2024-04", "2024-05", "2024-06"]
    assert body["by_category"] == [{"category": "grocery", "values": [0.0, 0.0, 30.0]},
                                   {"category": "sports", "values": [50.0, 0.0, 30.0]}], "income is not spending"
    assert body["income"] == [0.0, 0.0, 2000.0] and body["spending"] == [50.0, 0.0, 60.0]
    assert body["merchants"] == [{"id": DATA + "persona_005_merchant_sportx", "name": "SportX", "count": 2, "sum": 80.0, "category": "sports"}]
    assert body["salary"] == [{"id": DATA + "persona_005_tx_4", "date": "2024-06-28", "amount": 2000.0}]
    assert body["job_changes"] == [{"id": DATA + "persona_005_life_event_0", "date": "2024-05-15"}]


def test_finance_months_are_contiguous():
    assert month_range("2023-11", "2024-02") == ["2023-11", "2023-12", "2024-01", "2024-02"]
    assert month_range("2024-05", "2024-05") == ["2024-05"]


def test_job_changes_need_the_private_source(client):
    assert client.get("/finance", params={"persona": "persona_005", "sources": "observed"}).json()["job_changes"] == []


def test_finance_empty_persona_and_errors(client):
    assert client.get("/finance", params={"persona": "persona_003"}).json() == {
        "months": [], "by_category": [], "income": [], "spending": [], "merchants": [], "salary": [], "job_changes": []}
    assert client.get("/finance", params={"persona": "persona_999"}).status_code == 404
