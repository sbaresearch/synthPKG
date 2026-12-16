"""Byte-stable Turtle output."""
from __future__ import annotations

import re
from pathlib import Path

from rdflib import Graph, URIRef
from rdflib.namespace import split_uri

# Conventional prefixes, bound whenever a graph uses the namespace (instead of rdflib's ns1, ns2, ...).
STANDARD_PREFIXES = {
    "synthpkg": "https://w3id.org/synthpkg/", "llmp": "https://w3id.org/llm-persona#",
    "llmpv": "https://w3id.org/llm-persona/vocab/", "fhir": "http://hl7.org/fhir/", "schema": "https://schema.org/",
    "dpv": "https://w3id.org/dpv#", "foaf": "http://xmlns.com/foaf/0.1/", "prov": "http://www.w3.org/ns/prov#",
    "time": "http://www.w3.org/2006/time#", "sosa": "http://www.w3.org/ns/sosa/", "ssn": "http://www.w3.org/ns/ssn/",
    "bio": "http://purl.org/vocab/bio/0.1/", "rel": "http://purl.org/vocab/relationship/",
    "sioc": "http://rdfs.org/sioc/ns#", "skos": "http://www.w3.org/2004/02/skos/core#",
    "dcterms": "http://purl.org/dc/terms/", "odrl": "http://www.w3.org/ns/odrl/2/",
    "graph": "https://w3id.org/synthpkg/graph/", "bg": "https://w3id.org/synthpkg/data/background/",
}
_BY_NS = {v: k for k, v in STANDARD_PREFIXES.items()}
_DATA_ROOT = "https://w3id.org/synthpkg/data/"


def _prefix_for(ns: str, own: dict[str, str]) -> str | None:
    if ns in _BY_NS:
        return _BY_NS[ns]
    if ns.startswith(_DATA_ROOT) and ns[len(_DATA_ROOT):].count("/") == 1 and not ns.endswith("/background/"):
        return "data"   # the persona's instance namespace
    p = own.get(ns)
    return p if p and not re.fullmatch(r"ns\d+", p) else None


def serialize_turtle(graph: Graph, path: Path | str | None = None) -> str | None:
    """Turtle with deterministic prefixes: conventional ones (STANDARD_PREFIXES, ``data:`` for the persona's
    instance namespace), the graph's own named bindings, and ns1, ns2, ... (sorted) for the rest. rdflib
    numbers unbound namespaces in set-iteration order, which changes with PYTHONHASHSEED and breaks
    byte-identical regeneration. Writes to `path`, or returns the text when `path` is None."""
    own = {str(ns): p for p, ns in graph.namespaces()}
    used = set()
    for term in {t for triple in graph for t in triple if isinstance(t, URIRef)}:
        try:
            used.add(split_uri(term)[0])
        except Exception:
            continue
    out = Graph(bind_namespaces="core")
    auto = []
    for ns in sorted(used):
        prefix = _prefix_for(ns, own)
        if prefix is None:
            auto.append(ns)
        else:
            out.bind(prefix, ns, override=True, replace=True)
    for i, ns in enumerate(auto, 1):
        out.bind(f"ns{i}", ns, override=False)
    for triple in graph:
        out.add(triple)
    if path is None:
        return out.serialize(format="turtle")
    out.serialize(path, format="turtle")
    return None
