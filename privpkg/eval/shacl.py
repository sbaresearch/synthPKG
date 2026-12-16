"""SHACL conformance check against the SynthPKG shapes (deterministic, no LLM)."""
from __future__ import annotations

from pathlib import Path

from rdflib import Graph

_SHAPES = Path(__file__).resolve().parents[2] / "ontology" / "shapes.ttl"


def shacl_violations(data: "Graph | Path") -> int:
    """Return the number of SHACL violations of `data` against ontology/shapes.ttl.

    `data` may be an rdflib Graph (e.g. an observed_pkg context) or a Turtle path.
    Returns -1 if pyshacl is unavailable.
    """
    try:
        from pyshacl import validate
    except Exception:
        return -1

    if isinstance(data, Graph):
        data_graph = data
    else:
        data_graph = Graph()
        data_graph.parse(str(data))

    shapes_graph = Graph()
    shapes_graph.parse(str(_SHAPES))

    conforms, results_graph, _ = validate(
        data_graph,
        shacl_graph=shapes_graph,
        inference="none",
        advanced=True,
    )
    if conforms:
        return 0
    # Count sh:result nodes (one per violation)
    from rdflib import RDF, Namespace
    SH = Namespace("http://www.w3.org/ns/shacl#")
    return sum(1 for _ in results_graph.subjects(RDF.type, SH.ValidationResult))
