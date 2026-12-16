"""Task-input-view SHACL validation (supervisor comments O11/E4): observed + background only."""
from __future__ import annotations

from rdflib import Dataset, Graph, URIRef

from privpkg.eval import shacl_views as sv
from privpkg.namespaces import NAMED_GRAPHS

PRE = """@prefix llmp: <https://w3id.org/llm-persona#> . @prefix synthpkg: <https://w3id.org/synthpkg/> .
@prefix foaf: <http://xmlns.com/foaf/0.1/> . @prefix ex: <http://example.org/> .
"""
PERSONA = """ex:p a llmp:LLMPersona, foaf:Person ; llmp:hasFullName "Ana Test"@en ; synthpkg:archetype "student" ;
    llmp:hasGender ex:female .
"""
OCCUPATION = "ex:p llmp:hasOccupation ex:job ."


def _dataset(observed: str, private: str = "", annotations: str = "", background: str = "") -> Dataset:
    ds = Dataset()
    for key, ttl in (("observed_pkg", observed), ("private_truth", private),
                     ("benchmark_annotations", annotations), ("background_kg", background)):
        ds.graph(NAMED_GRAPHS[key]).parse(data=PRE + ttl, format="turtle")
    return ds


def test_required_property_only_in_private_fails_input_view_but_passes_union():
    ds = _dataset(PERSONA, private=OCCUPATION)
    union = sv.validate_view(ds, "full_dataset")
    view = sv.validate_view(ds, "input_view")
    assert union["conforms"] and union["violations"] == 0
    assert not view["conforms"]
    assert view["violations_by_shape"] == {"PersonaShape": 1}
    assert view["examples"]["PersonaShape"] == "http://example.org/p"


def test_conforming_persona_passes_both_views():
    ds = _dataset(PERSONA + OCCUPATION)
    assert sv.validate_view(ds, "input_view")["conforms"]
    assert sv.validate_view(ds, "full_dataset")["conforms"]


def test_input_view_sees_only_observed_and_background():
    g = sv.view_graph(_dataset(PERSONA, private=OCCUPATION, annotations="ex:a ex:b ex:c .", background="ex:bg ex:b ex:c ."), "input_view")
    assert (URIRef("http://example.org/p"), URIRef("https://w3id.org/llm-persona#hasOccupation"), None) not in g
    assert len(g) == len(Graph().parse(data=PRE + PERSONA, format="turtle")) + 1
    full = sv.view_graph(_dataset(PERSONA, private=OCCUPATION, background="ex:bg ex:b ex:c ."), "full_dataset")
    assert len(full) == len(g) + 1                       # plus the one private triple
    assert sv.GRAPH_SCOPE["input_view"] == ["observed_pkg", "background_kg"]
    assert sv.GRAPH_SCOPE["full_dataset"] == ["observed_pkg", "private_truth", "benchmark_annotations", "background_kg"]


def test_excluded_shapes_are_private_or_annotation_only_and_exist():
    shapes = sv.shapes_graph("full_dataset")
    names = {s.split("#")[-1] for s in sv.node_shapes(shapes)}
    assert set(sv.INPUT_VIEW_EXCLUDED) <= names
    assert all(sv.INPUT_VIEW_EXCLUDED.values())           # every exclusion has a documented reason
    kept = {s.split("#")[-1] for s in sv.node_shapes(sv.shapes_graph("input_view"))}
    assert kept == names - set(sv.INPUT_VIEW_EXCLUDED)
    assert "PersonaShape" in kept and "TransactionShape" in kept


def test_focus_nodes_and_active_shapes_reported():
    r = sv.validate_view(_dataset(PERSONA + OCCUPATION, private="ex:q a synthpkg:BehaviourConstraint ."), "input_view")
    assert r["focus_nodes"]["PersonaShape"] == 1
    assert "BehaviourConstraintShape" not in r["focus_nodes"]
    r2 = sv.validate_view(_dataset(PERSONA + OCCUPATION, private="ex:q a synthpkg:BehaviourConstraint ."), "full_dataset")
    assert r2["focus_nodes"]["BehaviourConstraintShape"] == 1
    assert r["shapes_applied"] == len(sv.node_shapes(sv.shapes_graph("input_view")))


def test_aggregate_reports_scope_file_and_reasoning():
    ds = _dataset(PERSONA, private=OCCUPATION)
    per = {"p1": {v: sv.validate_view(ds, v) for v in sv.GRAPH_SCOPE}}
    agg = sv.aggregate(per, inference="none")
    iv = agg["input_view"]
    assert iv["conforms"] is False and iv["personas_conforming"] == 0 and iv["personas_total"] == 1
    assert iv["graph_scope"] == ["observed_pkg", "background_kg"]
    assert iv["shapes_file"] == "ontology/shapes.ttl" and iv["reasoning"] == "none"
    assert iv["violations_by_shape"] == {"PersonaShape": 1} and iv["violations"] == 1
    assert iv["active_shapes"] >= 1 and iv["example_focus_nodes"]["PersonaShape"] == "p1: http://example.org/p"
    assert agg["full_dataset"]["conforms"] is True


def test_collection_driver_merges_per_collection(tmp_path):
    import json
    from experiments.eswc import shacl_input_view as drv
    g = tmp_path / "CT" / "smoke" / "AT_x" / "persona_001"
    g.mkdir(parents=True)
    ds = _dataset(PERSONA, private=OCCUPATION)
    ds.serialize(str(g / "persona.nq"), format="nquads")
    (g.parent / "background_kg.ttl").write_text(PRE + "ex:bg ex:b ex:c .")
    out = tmp_path / "o.json"
    drv.main(["CT", "--root", str(tmp_path), "--out", str(out)])
    r = json.loads(out.read_text())["CT"]
    assert r["input_view"]["violations_by_shape"] == {"PersonaShape": 1} and r["full_dataset"]["conforms"]
    assert r["input_view"]["excluded_shapes_with_input_focus_nodes"] == {}
    assert list(r["personas"]) == ["smoke/persona_001"] or len(r["personas"]) == 1
