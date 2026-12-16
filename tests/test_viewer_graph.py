# tests/test_viewer_graph.py
"""GraphStore: loads the three graphs, walks persona neighbourhoods, tags domain and source."""
from pathlib import Path

import pytest

from viewer.graph import GraphStore, StorePaths, UnknownPersona

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
ALL_SOURCES = ["observed", "private", "background"]


@pytest.fixture(scope="module")
def store():
    return GraphStore(FIXTURES)


def _node(data, local):
    return next(n for n in data["nodes"] if n["id"].endswith("/" + local))


def _links(data, predicate):
    return [l for l in data["links"] if l["predicate"] == predicate]


def test_missing_file_fails_fast(tmp_path):
    with pytest.raises(FileNotFoundError, match="observed_pkg.ttl"):
        GraphStore(tmp_path)


def test_unparsable_file_fails_fast(tmp_path):
    for name in ("observed_pkg.ttl", "private_truth.ttl", "background_kg.ttl"):
        (tmp_path / name).write_text("this is not turtle <<<")
    with pytest.raises(ValueError, match="observed_pkg.ttl"):
        GraphStore(tmp_path)


def test_personas_lists_union_of_sources(store):
    ids = [p["id"] for p in store.personas()]
    assert ids == ["persona_001", "persona_002", "persona_003", "persona_004", "persona_005"]
    alice = store.personas()[0]
    assert alice["label"] == "Alice Fixture"
    assert alice["counts"]["observed"] > alice["counts"]["private"] > 0
    assert next(p for p in store.personas() if p["id"] == "persona_002")["counts"]["background"] >= 1


def test_persona_only_in_private_is_listed(store):
    carol = next(p for p in store.personas() if p["id"] == "persona_003")
    assert carol["counts"] == {"observed": 0, "private": 4, "background": 0}  # 2 types + name + nationality
    data = store.neighbourhood(["persona_003"], ALL_SOURCES, None, depth=2)
    assert _node(data, "persona_003")["props"]["nationality"] == "AT"


def test_unknown_persona_raises(store):
    with pytest.raises(UnknownPersona):
        store.neighbourhood(["persona_999"], ALL_SOURCES, None, depth=1)


def test_single_persona_depth_one(store):
    data = store.neighbourhood(["persona_001"], ["observed"], None, depth=1)
    ids = {n["id"].rsplit("/", 1)[1] for n in data["nodes"]}
    assert "persona_001_tx_0" in ids
    assert "tx_followup" not in ids, "depth 1 must not reach two hops"
    persona = _node(data, "persona_001")
    assert persona["type"] == "Persona"
    assert persona["domain"] == "core"
    assert persona["props"]["hasFullName"] == "Alice Fixture"
    assert persona["personas"] == ["persona_001"]


def test_depth_two_reaches_second_hop(store):
    data = store.neighbourhood(["persona_001"], ["observed"], None, depth=2)
    assert _node(data, "tx_followup")["domain"] == "finance"


def test_links_carry_domain_and_source(store):
    data = store.neighbourhood(["persona_001"], ALL_SOURCES, None, depth=1)
    med = _links(data, "hasMedication")[0]
    assert med["domain"] == "health" and med["source_graph"] == ["observed"]
    cond = _links(data, "hasCondition")[0]
    assert cond["domain"] == "health" and cond["source_graph"] == ["private"]
    tx = _links(data, "hasTransaction")
    assert len(tx) == 1 and sorted(tx[0]["source_graph"]) == ["observed", "private"]
    assert _links(data, "zzzUnmappedPredicate")[0]["domain"] == "unknown"


def test_node_source_overlap(store):
    data = store.neighbourhood(["persona_001"], ALL_SOURCES, None, depth=1)
    assert sorted(_node(data, "persona_001")["source"]) == ["observed", "private"]
    assert _node(data, "persona_001_condition_0")["source"] == ["private"]


def test_two_personas_share_a_node_once(store):
    data = store.neighbourhood(["persona_001", "persona_002"], ["observed"], None, depth=1)
    shared = [n for n in data["nodes"] if n["id"].endswith("/contact_shared")]
    assert len(shared) == 1
    assert sorted(shared[0]["personas"]) == ["persona_001", "persona_002"]
    assert shared[0]["domain"] == "contacts"


def test_cycle_terminates_and_dedupes_links(store):
    data = store.neighbourhood(["persona_001"], ["observed"], None, depth=3)
    knows = [(l["source"], l["target"]) for l in _links(data, "knows")]
    assert len(knows) == len(set(knows))
    assert sum(1 for s, t in knows if s.endswith("/persona_001")) == 1


def test_domain_filter(store):
    data = store.neighbourhood(["persona_001"], ["observed"], ["finance"], depth=2)
    assert {l["domain"] for l in data["links"]} == {"finance"}
    assert _node(data, "persona_001")["type"] == "Persona", "type folding ignores the filter"


def test_domain_filter_excluding_all_keeps_personas(store):
    data = store.neighbourhood(["persona_001", "persona_002"], ["observed"], ["travel"], depth=2)
    assert data["links"] == []
    assert sorted(n["id"].rsplit("/", 1)[1] for n in data["nodes"]) == ["persona_001", "persona_002"]


def test_empty_source_returns_persona_node_only(store):
    data = store.neighbourhood(["persona_002"], ["private"], None, depth=2)
    assert data["links"] == []
    assert [n["id"].rsplit("/", 1)[1] for n in data["nodes"]] == ["persona_002"]


def test_background_source_adds_context(store):
    data = store.neighbourhood(["persona_002"], ["observed", "background"], None, depth=2)
    assert _links(data, "worksFor")[0]["source_graph"] == ["background"]


def test_commute_label_from_renamed_rules(store):
    data = store.neighbourhood(["persona_002"], ["observed"], None, depth=1)
    assert _links(data, "hasLocationVisit")[0]["domain"] == "commute"


def test_stats(store):
    s = store.stats(["persona_001", "persona_002"], depth=3)
    assert s["domains"][:10] == [
        "health", "contacts", "calendar", "work", "finance",
        "sensors", "travel", "commute", "communication", "lifestyle",
    ]
    assert s["personas"]["persona_001"]["observed"]["health"] >= 1
    assert s["personas"]["persona_001"]["private"]["health"] >= 1
    assert s["personas"]["persona_001"]["observed"]["unknown"] >= 1
    assert s["personas"]["persona_002"]["observed"]["commute"] >= 1
    assert s["personas"]["persona_002"]["private"] == {d: 0 for d in s["domains"]}
    assert sum(s["personas"]["persona_002"]["background"].values()) >= 1
    assert s["personas"]["persona_001"]["observed"]["commute"] == 0


def test_domain_filter_prunes_islands(store):
    # persona -unknown-> mystery -finance-> mystery_tx: with a finance filter the
    # mystery edge is dropped, so mystery_tx must not float unconnected.
    data = store.neighbourhood(["persona_001"], ["observed"], ["finance"], depth=2)
    ids = {n["id"].rsplit("/", 1)[1] for n in data["nodes"]}
    assert "mystery_tx" not in ids and "persona_001_mystery" not in ids
    assert "tx_followup" in ids, "finance chain connected to the persona stays"
    unfiltered = store.neighbourhood(["persona_001"], ["observed"], None, depth=2)
    assert "mystery_tx" in {n["id"].rsplit("/", 1)[1] for n in unfiltered["nodes"]}






def test_frontier_node_gets_its_type(store):
    # persona_002 is reached at depth 2 through contact_shared; its own rdf:type
    # triple is one hop further, but the node must still be typed.
    data = store.neighbourhood(["persona_001"], ["observed"], None, depth=2)
    assert _node(data, "persona_002")["type"] == "Persona"














def test_multi_typed_node_gets_alphabetically_first_class(store):
    data = store.neighbourhood(["persona_001"], ["observed"], None, depth=1)
    assert _node(data, "persona_001_gadget")["type"] == "Device"




def test_unselected_persona_reached_via_contact_is_typed_persona(store):
    data = store.neighbourhood(["persona_001"], ["observed"], None, depth=2)
    n = _node(data, "persona_002")
    assert n["type"] == "Persona" and "persona_001" in n["personas"]




def test_dpv_objects_are_props_not_nodes(store):
    data = store.neighbourhood(["persona_001"], ALL_SOURCES, None, depth=2)
    assert not [n for n in data["nodes"] if n["id"].startswith("https://w3id.org/dpv#")]
    assert not [l for l in data["links"] if l["predicate"] == "hasSensitivityLevel"]
    assert _node(data, "persona_001_condition_0")["props"]["hasSensitivityLevel"] == "SensitivePersonalData"


def test_from_paths_without_background(tmp_path):
    f = FIXTURES
    store = GraphStore.from_paths(StorePaths(observed=f/"observed_pkg.ttl", private=f/"private_truth.ttl"))
    assert len(store.graphs["background"]) == 0
    assert "no background graph" in store.warnings
    assert "no source projection" in store.warnings
    assert store.annotations is None
    assert [p["id"] for p in store.personas()][:1] == ["persona_001"]


def test_from_paths_given_but_missing_background_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        GraphStore.from_paths(StorePaths(observed=FIXTURES/"observed_pkg.ttl",
                                         private=FIXTURES/"private_truth.ttl",
                                         background=tmp_path/"nope.ttl"))


def test_flat_constructor_has_no_warnings():
    assert GraphStore(FIXTURES).warnings == []


def test_from_paths_reload_rereads_same_paths():
    store = GraphStore.from_paths(StorePaths(observed=FIXTURES/"observed_pkg.ttl", private=FIXTURES/"private_truth.ttl"))
    n = len(store.graphs["observed"]); store.load(); assert len(store.graphs["observed"]) == n


def test_personas_carry_country_and_archetype_in_flat_mode(tmp_path):
    """Flat folder: each persona gets its own country (nationality or address) and archetype from the graphs."""
    pre = ('@prefix synthpkg: <https://w3id.org/synthpkg/> .\n@prefix llmp: <https://w3id.org/llm-persona#> .\n'
           '@prefix schema: <https://schema.org/> .\n@prefix foaf: <http://xmlns.com/foaf/0.1/> .\n')
    (tmp_path / "private_truth.ttl").write_text(pre + (
        '<urn:x#pa> a llmp:LLMPersona ; synthpkg:archetype "healthcare_worker" ; llmp:hasNationality <urn:data:country_AT> .\n'
        '<urn:x#pb> a llmp:LLMPersona ; synthpkg:archetype "entrepreneur" .\n'))
    (tmp_path / "observed_pkg.ttl").write_text(pre + (
        '<urn:x#pb> a llmp:LLMPersona ; schema:address <urn:addr_b> .\n<urn:addr_b> schema:addressCountry "US" .\n'))
    (tmp_path / "background_kg.ttl").write_text(pre)
    rows = {p["iri"]: p for p in GraphStore(tmp_path).personas()}
    assert (rows["urn:x#pa"]["country"], rows["urn:x#pa"]["archetype"]) == ("AT", "healthcare worker")
    assert (rows["urn:x#pb"]["country"], rows["urn:x#pb"]["archetype"]) == ("US", "entrepreneur")
