"""Social circle of one persona (GET /social): contacts with interaction counts and the domains that mention them."""
from __future__ import annotations

from rdflib import RDF, Graph, Literal, Namespace, URIRef
from rdflib.namespace import FOAF

from privpkg.namespaces import PRIVPKG, SCHEMA
from viewer.graph import GraphStore, _local

SIOC = Namespace("http://rdfs.org/sioc/ns#")
# count name -> (subject class, predicates from that subject to the contact)
COUNTS: dict[str, tuple[URIRef, tuple[URIRef, ...]]] = {
    "calls": (PRIVPKG.CallEvent, (PRIVPKG.callWith,)),
    "threads": (SIOC.Thread, (SCHEMA.sender, SCHEMA.recipient)),
    "events": (SCHEMA.Event, (SCHEMA.attendee, SCHEMA.organizer)),
    "relationships": (PRIVPKG.PersonalRelationship, (PRIVPKG.relContact,)),
}


def _count(g: Graph, contact: URIRef, cls: URIRef, preds: tuple[URIRef, ...]) -> int:
    return len({s for p in preds for s in g.subjects(p, contact) if (s, RDF.type, cls) in g})


def _text(g: Graph, s, p) -> str | None:
    v = g.value(s, p)
    return None if v is None else str(v)


def _compute(store: GraphStore, pid: str, sources: list[str]) -> dict:
    g = store.persona_graph(pid, sources)
    persona = store._iri(pid)
    attribute = store.provenance.attribute
    contacts = []
    for c in sorted(set(g.subjects(RDF.type, FOAF.Person)) - {persona}, key=str):
        domains = {attribute(c, p) for p, _ in g.predicate_objects(c) if p != RDF.type}
        domains |= {attribute(s, p) for s, p in g.subject_predicates(c)}
        contacts.append({
            "id": str(c), "name": store._label(c) or _local(str(c)),
            "layer": _text(g, c, PRIVPKG.contactLayer), "role": _text(g, c, PRIVPKG.contactRole),
            **{name: _count(g, c, cls, preds) for name, (cls, preds) in COUNTS.items()},
            "domains": sorted(domains), "cross_persona": g.value(c, PRIVPKG.crossPersonaLink) == Literal(True),
            "bridge": len(domains),
        })
    return {"contacts": contacts}


def social(store: GraphStore, pid: str, sources: list[str]) -> dict:
    """Cached per (persona, sources) until store.load()."""
    key = ("social", pid, tuple(sources))
    if key not in store.cache:
        store.cache[key] = _compute(store, pid, sources)
    return store.cache[key]
