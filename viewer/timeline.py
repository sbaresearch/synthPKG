"""Dated items of one persona for the Timeline tab (GET /timeline).

One rule per (subject types, start predicate, end predicate). Verified against out/ on 2026-10-14:
reminders do not occur and are dropped; EducationPhase carries schema:startDate and is included;
medication refills are synthpkg:Transaction with both refillDate and orderDate, so the first matching
rule wins and each subject yields one item.
"""
from __future__ import annotations

from rdflib import RDF, Namespace, URIRef

from viewer.graph import GraphStore, _local

SCHEMA = Namespace("https://schema.org/")
PRIVPKG = Namespace("https://w3id.org/synthpkg/")
SIOC = Namespace("http://rdfs.org/sioc/ns#")
SOSA = Namespace("http://www.w3.org/ns/sosa/")
TIME = Namespace("http://www.w3.org/2006/time#")
FHIR = Namespace("http://hl7.org/fhir/")

_STARTED = frozenset({
    SCHEMA.Event, TIME.Interval, PRIVPKG.Trip, SCHEMA.LodgingReservation, PRIVPKG.LocationVisit, PRIVPKG.CallEvent,
    PRIVPKG.ConditionPhase, PRIVPKG.SickLeave, SCHEMA.EmployeeRole, PRIVPKG.HousingPhase, PRIVPKG.EducationPhase,
    PRIVPKG.PersonalRelationship, PRIVPKG.RelationshipStatus, PRIVPKG.LifePhase,
})
RULES: tuple[tuple[frozenset[URIRef], URIRef, URIRef | None], ...] = (
    (_STARTED, SCHEMA.startDate, SCHEMA.endDate),
    (frozenset({SIOC.Thread, PRIVPKG.UtilityBill}), SCHEMA.dateCreated, None),
    (frozenset({PRIVPKG.Transaction}), PRIVPKG.refillDate, None),
    (frozenset({PRIVPKG.Transaction, SCHEMA.Order}), SCHEMA.orderDate, None),
    (frozenset({SCHEMA.DigitalDocument}), SCHEMA.dateModified, None),
    (frozenset({SOSA.Observation}), SOSA.resultTime, None),
    (frozenset({FHIR.Condition}), PRIVPKG.onsetDate, None),
    (frozenset({PRIVPKG.LifeEvent}), PRIVPKG.lifeEventDate, None),
    (frozenset({PRIVPKG.Visa}), SCHEMA.validFrom, SCHEMA.validThrough),
)


def _first(graphs, s, p) -> str | None:
    for g in graphs.values():
        v = g.value(s, p)
        if v is not None:
            return str(v)
    return None


def _items(store: GraphStore, pid: str) -> list[dict]:
    graphs = store.graphs
    out = []
    for s in store.persona_subjects(pid):
        types = {t for g in graphs.values() for t in g.objects(s, RDF.type)}
        for kinds, p_start, p_end in RULES:
            if not types & kinds:
                continue
            begin = _first(graphs, s, p_start)
            if begin is None:
                continue
            out.append({
                "id": str(s), "label": store._label(s) or _local(str(s)), "type": store._type_of(s, graphs),
                "domain": store.provenance.node_domain(s, store.provenance.attribute(s, p_start)),
                "source": [name for name, g in graphs.items() if (s, None, None) in g],
                "start": begin, "end": _first(graphs, s, p_end) if p_end is not None else None,
            })
            break
    out.sort(key=lambda i: (i["start"], i["id"]))
    return out


def timeline(store: GraphStore, pid: str, start: str | None = None, end: str | None = None) -> dict:
    """Items sorted by start; ``start``/``end`` (YYYY-MM-DD) keep the items overlapping that range."""
    key = ("timeline", pid)
    if key not in store.cache:
        store.cache[key] = _items(store, pid)
    items = store.cache[key]
    if start:
        items = [i for i in items if (i["end"] or i["start"])[:10] >= start]
    if end:
        items = [i for i in items if i["start"][:10] <= end]
    return {"items": items}
