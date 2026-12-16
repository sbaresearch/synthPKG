"""GET /exposure: benchmark questions run on observed vs observed + private, and the derived-from map."""
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer import exposure as X
from viewer.app import create_app
from viewer.graph import GraphStore, load_annotations

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
DATA = "https://w3id.org/synthpkg/data/AT_student/"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def test_only_the_annotations_graph_is_loaded():
    g = load_annotations(FIXTURES / "dataset.nq")
    assert len(g) == 40, "6 questions x 6 triples + 2 derived x 2; the observed_pkg quad is skipped"
    assert load_annotations(FIXTURES / "missing.nq") is None


def test_verdict_rules():
    assert X.verdict([["a"]], [["a"]]) == "exposed"
    assert X.verdict([["a"]], [["a"], ["b"]]) == "partial"
    assert X.verdict([["3"]], [["5"]]) == "partial", "a differing aggregate counts as partial"
    assert X.verdict([], [["b"]]) == "hidden"
    assert X.verdict([], []) == "empty"


def test_exposure_of_persona_005(client):
    body = client.get("/exposure", params={"persona": "persona_005"}).json()
    assert body["available"] is True
    got = [(q["id"].rsplit("/", 1)[-1], q["verdict"], q["observed"], q["full"]) for q in body["questions"]]
    anna, ben = DATA + "persona_005_contact_anna", DATA + "persona_005_contact_ben"
    places = [[DATA + f"persona_005_place_{p}"] for p in ("cafe", "gym", "park")]
    assert got == [
        ("persona_005_qa_0", "exposed", [[anna], [ben]], [[anna], [ben]]),
        ("persona_005_qa_1", "hidden", [], [["2024-05-15"]]),
        ("persona_005_qa_2", "partial", places, [[DATA + "persona_005_location_home"]] + places),
        ("persona_005_qa_3", "empty", [], []),
        ("persona_005_qa_4", "error", [], []),
    ]
    q0, q4 = body["questions"][0], body["questions"][4]
    assert q0["entities"] == [anna, ben] and q0["question"] == "Who does Eve know?" and q0["domain"] == "contacts"
    assert q0["answer_type"] == "table" and "message" not in q0
    assert q4["message"], "the parser error is kept"
    assert body["counts"] == {"exposed": 1, "partial": 1, "hidden": 1, "empty": 1, "error": 1}
    assert body["derived"] == [{"private": DATA + "persona_005_life_event_0", "label": "persona_005_life_event_0", "observed": [
        {"id": DATA + "persona_005_event_0", "label": "Team sync", "projection": "calendar"},
        {"id": DATA + "persona_005_tx_4", "label": "Salary", "projection": "finance"}]}]


def test_questions_are_filtered_by_persona(client):
    body = client.get("/exposure", params={"persona": "persona_001"}).json()
    assert [(q["id"].rsplit("/", 1)[-1], q["verdict"]) for q in body["questions"]] == [("persona_001_qa_0", "hidden")]
    assert body["derived"] == []


def test_missing_dataset_nq_is_reported(tmp_path):
    d = tmp_path / "viewer"
    shutil.copytree(FIXTURES, d)
    (d / "dataset.nq").unlink()
    body = TestClient(create_app(d)).get("/exposure", params={"persona": "persona_005"}).json()
    assert body == {"available": False, "questions": [], "derived": [],
                    "counts": {"exposed": 0, "partial": 0, "hidden": 0, "empty": 0, "error": 0}}


def test_unparsable_dataset_nq_fails_fast(tmp_path):
    d = tmp_path / "viewer"
    shutil.copytree(FIXTURES, d)
    with open(d / "dataset.nq", "a") as f:
        f.write("<broken <https://w3id.org/synthpkg/graph/benchmark_annotations> .\n")
    with pytest.raises(ValueError, match="dataset.nq"):
        GraphStore(d)


def test_exposure_concurrent_does_not_race():
    """/exposure runs under one SPARQL lock; first requests in parallel must all succeed."""
    store = GraphStore(FIXTURES)
    jobs = [lambda: X.exposure(store, "persona_005"), lambda: X.exposure(store, "persona_004"),
            lambda: X.exposure(store, "persona_001"), lambda: X.exposure(store, "persona_005")]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda f: f(), jobs))
    assert results[0]["counts"]["exposed"] == 1 and results[2]["counts"]["hidden"] == 1


def test_exposure_errors(client):
    assert client.get("/exposure", params={"persona": "persona_999"}).status_code == 404
