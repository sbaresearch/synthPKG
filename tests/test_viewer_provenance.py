from pathlib import Path
from fastapi.testclient import TestClient
from rdflib import Graph, URIRef, Literal, XSD, RDF
from privpkg.namespaces import LLMP, PRIVPKG
from privpkg.provenance import ALL_LABELS, SIDECAR_NAME, EMITTED_BY, SOURCE_PROJECTION
from viewer.app import create_app
from viewer.graph import GraphStore

EX = "https://w3id.org/synthpkg/data/AT_student/"


def _fixture(tmp_path: Path, with_sidecar: bool) -> Path:
    person = URIRef(EX + "persona_001"); trip = URIRef(EX + "persona_001_trip_0")
    obs = Graph()
    obs.add((person, RDF.type, LLMP.LLMPersona)); obs.add((person, PRIVPKG.hasTrip, trip))
    obs.add((trip, RDF.type, PRIVPKG.Trip))
    obs.serialize(tmp_path / "observed_pkg.ttl", format="turtle")
    Graph().serialize(tmp_path / "private_truth.ttl", format="turtle")
    Graph().serialize(tmp_path / "background_kg.ttl", format="turtle")
    if with_sidecar:
        prov = Graph()
        prov.add((PRIVPKG.hasTrip, EMITTED_BY, Literal("travel", datatype=XSD.string)))
        prov.add((trip, SOURCE_PROJECTION, Literal("travel", datatype=XSD.string)))
        prov.serialize(tmp_path / SIDECAR_NAME, format="turtle")
    return tmp_path


def _by_label(store):
    data = store.neighbourhood(["persona_001"], ["observed"], None, 1)
    return {n["type"]: n["domain"] for n in data["nodes"] if n["type"]}


def test_domains_come_from_sidecar(tmp_path):
    store = GraphStore(_fixture(tmp_path, True))
    assert store.provenance.available
    by_label = _by_label(store)
    assert by_label["Trip"] == "travel"
    assert by_label["Persona"] == "core"


def test_missing_sidecar_reports_unknown_not_guess(tmp_path):
    store = GraphStore(_fixture(tmp_path, False))
    assert store.provenance.available is False
    assert _by_label(store)["Trip"] == "unknown"


def test_status_endpoint_reports_provenance(tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    with_s = TestClient(create_app(_fixture(tmp_path / "a", True)))
    assert with_s.get("/status").json() == {"provenance": True, "labels": list(ALL_LABELS)}
    without = TestClient(create_app(_fixture(tmp_path / "b", False)))
    assert without.get("/status").json() == {"provenance": False, "labels": list(ALL_LABELS)}


def test_domains_module_is_gone():
    import importlib, pytest
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("privpkg.domains")


def test_node_domain_rule():
    from privpkg.provenance import Provenance
    g = Graph()
    one, two = URIRef(EX + "one"), URIRef(EX + "two")
    g.add((one, SOURCE_PROJECTION, Literal("travel", datatype=XSD.string)))
    g.add((two, SOURCE_PROJECTION, Literal("travel", datatype=XSD.string)))
    g.add((two, SOURCE_PROJECTION, Literal("health", datatype=XSD.string)))
    pv = Provenance(g)
    assert pv.node_domain(one, "finance") == "travel"
    assert pv.node_domain(two, "cross_domain") == "cross_domain"
    assert pv.node_domain(URIRef(EX + "none"), "unknown") == "unknown"


def test_node_coloured_by_own_projection_not_by_introducing_triple(tmp_path):
    person = URIRef(EX + "persona_001"); trip = URIRef(EX + "persona_001_trip_0")
    obs = Graph()
    obs.add((person, RDF.type, LLMP.LLMPersona)); obs.add((person, PRIVPKG.hasTrip, trip))
    obs.add((trip, RDF.type, PRIVPKG.Trip))
    obs.serialize(tmp_path / "observed_pkg.ttl", format="turtle")
    Graph().serialize(tmp_path / "private_truth.ttl", format="turtle")
    Graph().serialize(tmp_path / "background_kg.ttl", format="turtle")
    prov = Graph()
    for name in ("travel", "commute"):  # predicate shared -> link is cross_domain
        prov.add((PRIVPKG.hasTrip, EMITTED_BY, Literal(name, datatype=XSD.string)))
    prov.add((trip, SOURCE_PROJECTION, Literal("travel", datatype=XSD.string)))
    prov.serialize(tmp_path / SIDECAR_NAME, format="turtle")
    data = GraphStore(tmp_path).neighbourhood(["persona_001"], ["observed"], None, 1)
    assert {n["id"]: n["domain"] for n in data["nodes"]}[str(trip)] == "travel"
    assert [l["domain"] for l in data["links"]] == ["cross_domain"]


def test_bad_sidecar_on_reload_keeps_previous_state(tmp_path):
    import pytest
    store = GraphStore(_fixture(tmp_path, True))
    old_graphs, old_prov = store.graphs, store.provenance
    (tmp_path / SIDECAR_NAME).write_text("this is not turtle {{{")
    with pytest.raises(ValueError, match="source_projection.ttl"):
        store.load()
    assert store.graphs is old_graphs and store.provenance is old_prov
    with pytest.raises(ValueError):
        GraphStore(tmp_path)
