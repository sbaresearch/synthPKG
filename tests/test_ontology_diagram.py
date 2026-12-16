"""Every edge and every colour in the generated ontology diagram must be backed by data."""
import json
import re
import sys
from pathlib import Path

import pytest
from rdflib import RDFS, Graph

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import gen_ontology_diagram as gd  # noqa: E402

HAS_CORE = any(gd.CORE.glob("*/persona_001/persona.nq"))


def _graph():
    return gd.load_graph()


def _snapshot():
    return json.loads(gd.SNAPSHOT.read_text())


def test_all_diagram_edges_asserted_in_ontology():
    assert gd.verify(_graph()) == []


def test_dot_edges_match_ontology():
    """Parse the emitted DOT (any attribute order) and re-check each edge against the TTL."""
    g = _graph()
    dot = gd.to_dot(_snapshot())
    edges = []
    for a, b, attrs in re.findall(r'"([^"]+)" -> "([^"]+)" \[([^\]]*)\]', dot):
        label = re.search(r'label="([^"]+)"', attrs).group(1)
        edges.append((a, b, label))
    assert not any(e[2] == "closeMatch" for e in edges)
    assert sum(1 for e in edges if e[2] == "subClassOf") == len(gd.SUBCLASS)
    assert len(edges) == len(gd.SUBCLASS) + len(gd.PROPS)
    for a, b, label in edges:
        if label == "subClassOf":
            assert (gd.expand(g, a), RDFS.subClassOf, gd.expand(g, b)) in g, (a, b)
        else:
            p = gd.expand(g, label if ":" in label else "synthpkg:" + label)
            doms = gd._declared(g, p, RDFS.domain)
            rngs = gd._declared(g, p, RDFS.range)
            assert doms & gd._sup_any(g, a), (a, label)
            assert rngs & gd._sup_any(g, b), (b, label)


def test_node_count_readable():
    assert 15 <= len(gd.NODES) <= 25


def test_membership_from_fixture(tmp_path):
    """Colour comes from rdf:type instances per named graph (tiny synthetic Core)."""
    d = tmp_path / "G" / "persona_001"
    d.mkdir(parents=True)
    P, G = "https://w3id.org/synthpkg/", "https://w3id.org/synthpkg/graph/"
    T = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
    (d / "persona.nq").write_text(
        f"<urn:a> {T} <{P}Trip> <{G}observed_pkg> .\n"
        f"<urn:p> {T} <http://xmlns.com/foaf/0.1/Person> <{G}observed_pkg> .\n"
        f"<urn:p> {T} <http://xmlns.com/foaf/0.1/Person> <{G}private_truth> .\n"
        f"<urn:c> {T} <http://hl7.org/fhir/Condition> <{G}private_truth> .\n")
    bg = tmp_path / "bg.ttl"
    bg.write_text("@prefix fhir: <http://hl7.org/fhir/> . <urn:c2> a fhir:Condition .\n")
    m = gd.membership(tmp_path, bg, n=1)
    assert m["synthpkg:Trip"] == ["observed_pkg"]
    assert m["inst:persona"] == ["observed_pkg", "private_truth"]
    assert m["fhir:Condition"] == ["private_truth", "background_kg"]
    assert m["synthpkg:HousingPhase"] == []
    assert "stripes" not in gd._style(m["synthpkg:Trip"])
    assert "path picture" in gd._style(m["fhir:Condition"])


def test_snapshot_covers_all_data_nodes():
    m = _snapshot()
    for cid in gd.NODES:
        if cid.startswith(("synthpkg:", "fhir:")):
            assert m[cid], f"{cid} has no instances in any named graph"


@pytest.mark.skipif(not HAS_CORE, reason="collections/synthpkg-60 not present")
def test_snapshot_matches_core_data():
    assert gd.membership() == _snapshot()


def test_reused_llmp_properties_are_drawn_directly():
    props = {p for _, p, _ in gd.PROPS}
    assert {"llmp:hasResidenceEvent", "llmp:hasInterest"} <= props
    assert not {"synthpkg:hasHousingPhase", "synthpkg:hasInterest"} & props
