"""Schema summary for E-QA: the classes and properties actually used in a graph, with ontology
labels, domain and range. Terms the graph does not use are never listed."""
from __future__ import annotations

from collections import Counter

from rdflib import RDF, RDFS, Graph, Literal, URIRef
from rdflib.namespace import SKOS

PREFIXES = {
    "synthpkg": "https://w3id.org/synthpkg/", "schema": "https://schema.org/",
    "fhir": "http://hl7.org/fhir/", "foaf": "http://xmlns.com/foaf/0.1/", "dpv": "https://w3id.org/dpv#",
    "llmp": "https://w3id.org/llm-persona#", "rel": "http://purl.org/vocab/relationship/",
    "xsd": "http://www.w3.org/2001/XMLSchema#", "time": "http://www.w3.org/2006/time#",
    "sosa": "http://www.w3.org/ns/sosa/", "bio": "http://purl.org/vocab/bio/0.1/",
}
_SCHEMA_DOMAIN, _SCHEMA_RANGE = URIRef(PREFIXES["schema"] + "domainIncludes"), URIRef(PREFIXES["schema"] + "rangeIncludes")
CHARS_PER_TOKEN = 4          # conservative estimate used for the budget


def short(iri) -> str:
    s = str(iri)
    for p, ns in PREFIXES.items():
        if s.startswith(ns):
            return f"{p}:{s[len(ns):]}"
    return f"<{s}>"


def _label(onto: Graph, term) -> str | None:
    for pred in (RDFS.label, SKOS.prefLabel):
        for o in onto.objects(term, pred):
            if isinstance(o, Literal) and (not o.language or o.language == "en"):
                return str(o)
    return None


def _names(onto: Graph, term, preds) -> str:
    vals = sorted({short(o) for p in preds for o in onto.objects(term, p) if isinstance(o, URIRef)})
    return ", ".join(vals)


def usage(observed: Graph) -> tuple[Counter, Counter]:
    """(class -> instance count, property -> triple count) for URIRef classes / non-type predicates."""
    classes = Counter(o for o in observed.objects(None, RDF.type) if isinstance(o, URIRef))
    props = Counter(p for p in observed.predicates() if p != RDF.type)
    return classes, props


def schema_summary(ontologies: Graph, observed: Graph, max_tokens: int = 4000) -> str:
    """Used classes and properties, most frequent first, ties by IRI (deterministic: the text is part of the cache key), trimmed to ``max_tokens`` (len/4 estimate)."""
    classes, props = usage(observed)
    lines: list[str] = []
    for c, n in sorted(classes.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        label = _label(ontologies, c)
        lines.append(f"class {short(c)}" + (f" - {label}" if label else "") + f" ({n} instances)")
    for p, n in sorted(props.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        dom = _names(ontologies, p, (RDFS.domain, _SCHEMA_DOMAIN))
        rng = _names(ontologies, p, (RDFS.range, _SCHEMA_RANGE))
        label = _label(ontologies, p)
        line = f"property {short(p)}" + (f" - {label}" if label else "")
        if dom:
            line += f"; domain: {dom}"
        if rng:
            line += f"; range: {rng}"
        lines.append(line)
    budget, out, used = max_tokens * CHARS_PER_TOKEN, [], 0
    for ln in lines:
        if used + len(ln) + 1 > budget:
            break
        out.append(ln)
        used += len(ln) + 1
    return "\n".join(out)
