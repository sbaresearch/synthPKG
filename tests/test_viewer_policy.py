"""GET /policy: policy_report.json joined with synthpkg:motivatedBy actions."""
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app
from viewer.policy import read_report

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
POLICY = Path(__file__).parent / "fixtures" / "viewer_policy"
DATA = "https://w3id.org/synthpkg/data/AT_student/"
EMPTY = {"available": False, "enabled": None, "preferences": [], "intents": [], "unmapped": [], "dropped": [], "questions": {}}


@pytest.fixture(scope="module")
def flat_dir(tmp_path_factory):
    copy = tmp_path_factory.mktemp("flat") / "viewer"
    shutil.copytree(FIXTURES, copy)
    with (copy / "private_truth.ttl").open("a", encoding="utf-8") as f:
        f.write("\n" + (POLICY / "motivations.ttl").read_text(encoding="utf-8"))
    shutil.copy(POLICY / "policy_report.json", copy / "policy_report.json")
    return copy


@pytest.fixture(scope="module")
def flat(flat_dir):
    return TestClient(create_app(flat_dir))


@pytest.fixture()
def run_client(viewer_run, tmp_path):
    run = tmp_path / "run"
    shutil.copytree(viewer_run, run)
    report = {"persona": "persona_001", "enabled": False, "mapped": [], "unmapped": [], "intents": [],
              "behaviour_questions": {"written": 0, "skipped_ambiguous": 0, "skipped_empty": 0}}
    (run / "out" / "persona_001" / "policy_report.json").write_text(json.dumps(report), encoding="utf-8")
    c = TestClient(create_app())
    assert c.post("/run", json={"path": str(run)}).status_code == 200
    assert c.post("/run/persona/persona_001").status_code == 200
    return c


def test_policy_preferences_with_actions(flat):
    body = flat.get("/policy", params={"persona": "persona_005"}).json()
    assert body["available"] is True and body["enabled"] is True
    goal = body["preferences"][0]
    assert goal["count"] == 2 and goal["keys"] == ["cafe"] and goal["polarity"] == ""
    assert goal["actions"] == [
        {"id": DATA + "persona_005_visit_0", "label": "Cafe Eins", "type": "LocationVisit", "date": "2024-06-01"},
        {"id": DATA + "persona_005_visit_2", "label": "Cafe Eins", "type": "LocationVisit", "date": "2024-06-03"}]
    assert body["preferences"][1]["count"] == 0 and body["preferences"][1]["actions"] == []


def test_policy_intents_unused_and_questions(flat):
    body = flat.get("/policy", params={"persona": "persona_005"}).json()
    assert [(i["key"], i["realised"], i["unrealised"]) for i in body["intents"]] == [("cafe", 2, False), ("gym", 0, True)]
    assert body["unmapped"] == [{"facet": "need", "source": DATA + "persona_005_need_0", "text": "Quiet mornings"}]
    assert body["dropped"] == [{"facet": "goals[1]", "text": "Learn pottery", "tag": "pottery"}]
    assert body["questions"] == {"written": 2, "skipped_ambiguous": 1, "skipped_empty": 0}


def test_policy_missing_report_is_empty_state(flat):
    c = TestClient(create_app(FIXTURES))
    r = c.get("/policy", params={"persona": "persona_005"})
    assert r.status_code == 200 and r.json() == EMPTY
    assert flat.get("/policy", params={"persona": "persona_001"}).json() == EMPTY


def test_policy_bad_json_is_422(tmp_path):
    copy = tmp_path / "viewer"
    shutil.copytree(FIXTURES, copy)
    (copy / "policy_report.json").write_text("{not json", encoding="utf-8")
    r = TestClient(create_app(copy)).get("/policy", params={"persona": "persona_005"})
    assert r.status_code == 422


def test_policy_unknown_persona_404(flat):
    assert flat.get("/policy", params={"persona": "persona_999"}).status_code == 404


def test_policy_run_folder_single_persona_report(run_client):
    body = run_client.get("/policy", params={"persona": "persona_001"}).json()
    assert body["available"] is True and body["enabled"] is False and body["preferences"] == []
    assert body["dropped"] == [], "older reports without dropped_activity_tags read as empty"


def test_read_report_shapes(tmp_path):
    path = tmp_path / "policy_report.json"
    assert read_report(path, "persona_001") is None
    path.write_text(json.dumps({"persona": "persona_001", "enabled": True}), encoding="utf-8")
    assert read_report(path, "persona_001") == {"persona": "persona_001", "enabled": True}
    assert read_report(path, "persona_002") is None
    path.write_text(json.dumps({"persona_001": {"enabled": True}}), encoding="utf-8")
    assert read_report(path, "persona_001") == {"enabled": True}
    assert read_report(path, "persona_002") is None
    path.write_text("{nope", encoding="utf-8")
    with pytest.raises(ValueError):
        read_report(path, "persona_001")


def test_policy_refaceted_constraint_uses_source_node(flat):
    rule = flat.get("/policy", params={"persona": "persona_005"}).json()["preferences"][2]
    assert rule["facet"] == "must_not_do" and rule["text"] == "must not Skip medication refills"


def test_policy_action_labels_are_names(flat):
    rule = flat.get("/policy", params={"persona": "persona_005"}).json()["preferences"][2]
    assert [(a["type"], a["label"]) for a in rule["actions"]] == [("CallEvent", "Dr Alvarez"), ("Order", "Corner Pharmacy")]


def test_policy_private_source_off(flat):
    body = flat.get("/policy", params={"persona": "persona_005", "sources": "observed"}).json()
    assert body["available"] is False and body["reason"] == "private source off" and body["preferences"] == []
    assert flat.get("/policy", params={"persona": "persona_005", "sources": "observed,private"}).json()["available"] is True
