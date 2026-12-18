import json

import pytest
from rdflib import Graph

from viewer.graph import GraphStore, StorePaths
from viewer.private import GROUP_ORDER, private_knowledge
from viewer.run import load_persona, open_run


@pytest.fixture(scope="module")
def store(viewer_run):
    return load_persona(open_run(viewer_run), "persona_001")


@pytest.fixture(scope="module")
def groups(store):
    return {g["group"]: g["items"] for g in private_knowledge(store, "persona_001")}


def test_groups_and_order(store):
    names = [g["group"] for g in private_knowledge(store, "persona_001")]
    assert names == [g for g in GROUP_ORDER if g in names]
    assert "Health" in names and "Finance" in names


def test_health_items(groups):
    labels = [i["label"] for i in groups["Health"]]
    assert "Insomnia" in labels and "Body" in labels
    ins = next(i for i in groups["Health"] if i["label"] == "Insomnia")
    assert "active" in ins["detail"] and "mild" in ins["detail"] and ins["since"] == "2020-10-13"
    anx = next(i for i in groups["Health"] if i["label"] == "Anxiety Disorder")
    assert "6 active/remission cycles" in anx["detail"]
    body = next(i for i in groups["Health"] if i["label"] == "Body")
    assert body["detail"] == "BMI 31.7 · 180 cm · 102.7 kg"


def test_other_groups(groups):
    assert groups["Finance"] == [{"label": "Salary", "detail": "22800.0 EUR", "since": None}]
    assert groups["Beliefs"][0]["label"] == "Roman Catholic"
    assert groups["Beliefs"][0]["detail"] == "Religion"
    assert groups["Relationships"] == [{"label": "married", "detail": None, "since": "2024-01-01"}]
    assert groups["Documents"] == [
        {"label": "pension_statement.pdf", "detail": "confidential", "since": None}]
    loc = groups["Location"][0]
    assert loc["label"] == "Home coordinates" and loc["detail"] == "48.3770, 16.3280"


def test_no_iris_and_no_card_duplicates(store):
    text = json.dumps(private_knowledge(store, "persona_001"))
    assert "http://" not in text and "https://" not in text
    assert "Goal" not in text and "Portrait" not in text


def test_empty_private_graph(store, tmp_path):
    private = tmp_path / "private_truth.ttl"
    private.write_text(
        "@prefix data: <https://w3id.org/synthpkg/data/AT_student/> .\n"
        "@prefix llmp: <https://w3id.org/llm-persona#> .\n"
        "data:persona_001 a llmp:LLMPersona .\n")
    empty = GraphStore.from_paths(StorePaths(observed=store.paths.observed, private=private))
    assert private_knowledge(empty, "persona_001") == []


_LIFE_EVENT_TTL = (
    "@prefix data: <https://w3id.org/synthpkg/data/AT_student/> .\n"
    "@prefix llmp: <https://w3id.org/llm-persona#> .\n"
    "@prefix dpv: <https://w3id.org/dpv#> .\n"
    "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n"
    "@prefix synthpkg: <https://w3id.org/synthpkg/> .\n"
    "data:persona_001 a llmp:LLMPersona ; synthpkg:hasPrivateLifeEvent data:ev_empty, data:ev_full .\n"
    "data:ev_empty a synthpkg:LifeEvent ; dpv:hasSensitivityLevel dpv:SensitivePersonalData .\n"
    "data:ev_full a synthpkg:LifeEvent ; dpv:hasSensitivityLevel dpv:SensitivePersonalData ;\n"
    "  synthpkg:lifeEventType \"condition_onset\" ; synthpkg:lifeEventDate \"2024-11-15\"^^xsd:date .\n")


def test_life_events_show_only_real_information(store, tmp_path):
    private = tmp_path / "private_truth.ttl"
    private.write_text(_LIFE_EVENT_TTL)
    s = GraphStore.from_paths(StorePaths(observed=store.paths.observed, private=private))
    items = [i for grp in private_knowledge(s, "persona_001") if grp["group"] == "Other" for i in grp["items"]]
    assert items == [{"label": "Life event", "detail": "Health condition began · 2024-11-15", "since": None}]


def test_condition_onset_event_names_the_condition(store, tmp_path):
    private = tmp_path / "private_truth.ttl"
    private.write_text(_LIFE_EVENT_TTL.replace(
        'synthpkg:lifeEventType "condition_onset" ;', 'synthpkg:lifeEventType "condition_onset" ; synthpkg:onsetCondition "insomnia" ;'))
    s = GraphStore.from_paths(StorePaths(observed=store.paths.observed, private=private))
    items = [i for grp in private_knowledge(s, "persona_001") if grp["group"] == "Other" for i in grp["items"]]
    assert items[0]["detail"] == "Health condition began: insomnia · 2024-11-15"


def test_life_event_without_information_leaves_no_group(store, tmp_path):
    private = tmp_path / "private_truth.ttl"
    private.write_text(_LIFE_EVENT_TTL.replace(
        "  synthpkg:lifeEventType \"condition_onset\" ; synthpkg:lifeEventDate \"2024-11-15\"^^xsd:date .\n", "  .\n"))
    s = GraphStore.from_paths(StorePaths(observed=store.paths.observed, private=private))
    assert all(g["group"] != "Other" for g in private_knowledge(s, "persona_001"))


def test_detail_never_equals_label(groups):
    for items in groups.values():
        for i in items:
            assert i["detail"] != i["label"]
