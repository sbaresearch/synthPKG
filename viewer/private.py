"""Private knowledge of one persona: sensitive facts selected from private_truth.ttl.

The private graph also repeats the LLMP card, portrait provenance and the birth
event; none of that is private knowledge, so selection is explicit by class.
"""
from __future__ import annotations

from rdflib import RDF, RDFS, Literal, URIRef
from rdflib.namespace import FOAF, PROV, SKOS

from privpkg.namespaces import BIO, DPV, FHIR, LLMP, PRIVPKG, SCHEMA
from viewer.card import Labels
from viewer.graph import GraphStore, iso_day

GROUP_ORDER = ("Health", "Finance", "Beliefs", "Relationships", "Documents", "Location", "Other")

_EXCLUDED_TYPES = {FOAF.Image, BIO.Birth, PROV.Activity, SKOS.Concept}
_SENSITIVE = (DPV.hasSensitivityLevel, DPV.hasPersonalDataCategory)


def _first(g, s, *preds):
    """Smallest value of the first predicate that has any (deterministic when several)."""
    for p in preds:
        values = sorted(g.objects(s, p), key=str)
        if values:
            return values[0]
    return None


def _str(value) -> str | None:
    return None if value is None else str(value)


def _condition(store, labels, g, node) -> dict:
    parts = [_str(_first(g, node, PRIVPKG.conditionStatus)), _str(_first(g, node, PRIVPKG.severityLevel))]
    doctor = _first(g, node, PRIVPKG.treatedBy)
    if doctor is not None:
        name = store._label(doctor)
        if name:
            parts.append(f"treated by {name}")
    phases = sum(1 for _ in g.objects(node, PRIVPKG.hasConditionPhase))
    if phases:
        parts.append(f"{phases} active/remission cycle{'s' if phases != 1 else ''}")
    return {"label": _str(_first(g, node, RDFS.label)) or labels.label(node, g),
            "detail": ", ".join(p for p in parts if p) or None,
            "since": _str(_first(g, node, PRIVPKG.onsetDate, PRIVPKG.diagnosisDate))}


def _body(g, persona) -> dict | None:
    bmi, height, weight = (_first(g, persona, p) for p in (PRIVPKG.bodyMassIndex, PRIVPKG.heightCm, PRIVPKG.weightKg))
    parts = [f"{prefix}{value}{suffix}" for prefix, value, suffix in
             (("BMI ", bmi, ""), ("", height, " cm"), ("", weight, " kg")) if value is not None]
    return {"label": "Body", "detail": " · ".join(parts), "since": None} if parts else None


def _salary(g, node) -> dict:
    price, cur = _first(g, node, SCHEMA.price), _first(g, node, SCHEMA.priceCurrency)
    detail = " ".join(str(v) for v in (price, cur) if v is not None) or None
    return {"label": "Salary", "detail": detail, "since": None}


def _belief(labels, g, node) -> dict:
    cat = _first(g, node, DPV.hasPersonalDataCategory)
    return {"label": _str(_first(g, node, SCHEMA.name)) or labels.label(node, g),
            "detail": labels.label(cat) if cat is not None else None, "since": None}


def _relationship(labels, g, node) -> dict:
    return {"label": _str(_first(g, node, PRIVPKG.relationshipStatusValue)) or labels.label(node, g),
            "detail": None, "since": _str(_first(g, node, SCHEMA.startDate))}


def _is_private_document(g, node) -> bool:
    if any(bool(v) for v in g.objects(node, PRIVPKG.isConfidential) if isinstance(v, Literal)):
        return True
    level = _first(g, node, PRIVPKG.documentSensitivity)
    return level is not None and str(level) != "normal"


def _document(labels, g, node) -> dict:
    return {"label": _str(_first(g, node, SCHEMA.name)) or labels.label(node, g),
            "detail": _str(_first(g, node, PRIVPKG.documentSensitivity)), "since": None}


def _coordinates(g, node) -> dict | None:
    lat, lon = _first(g, node, SCHEMA.latitude), _first(g, node, SCHEMA.longitude)
    if lat is None or lon is None:
        return None
    return {"label": "Home coordinates", "detail": f"{float(lat):.4f}, {float(lon):.4f}", "since": None}


def private_knowledge(store: GraphStore, pid: str) -> list[dict]:
    g = store.graphs["private"]
    labels = Labels.load()
    persona = store._iri(pid)
    buckets: dict[str, list[dict]] = {name: [] for name in GROUP_ORDER}

    def add(group: str, item: dict | None) -> None:
        if item is not None:
            buckets[group].append(item)

    add("Health", _body(g, persona))
    placed: set = set()
    linked = sorted({o for o in g.objects(persona, None) if isinstance(o, URIRef)}, key=str)
    for node in linked:
        types = set(g.objects(node, RDF.type))
        if types & _EXCLUDED_TYPES or any(str(t).startswith(str(LLMP)) for t in types):
            continue
        if FHIR.Condition in types and (persona, PRIVPKG.hasCondition, node) in g:
            add("Health", _condition(store, labels, g, node))
        elif PRIVPKG.SalaryFact in types:
            add("Finance", _salary(g, node))
        elif PRIVPKG.ReligiousAffiliation in types:
            add("Beliefs", _belief(labels, g, node))
        elif PRIVPKG.RelationshipStatus in types:
            add("Relationships", _relationship(labels, g, node))
        elif SCHEMA.DigitalDocument in types:
            if _is_private_document(g, node):
                add("Documents", _document(labels, g, node))
        elif SCHEMA.GeoCoordinates in types:
            if _is_sensitive(g, node):
                add("Location", _coordinates(g, node))
        elif _is_sensitive(g, node) and (node, SCHEMA.geo, None) not in g:
            add("Other", _other(store, labels, g, node, types))
        else:
            continue
        placed.add(node)
    # Coordinates sit one hop further: persona -> Place -> schema:geo.
    for place in linked:
        for geo in sorted(g.objects(place, SCHEMA.geo), key=str):
            if geo not in placed and _is_sensitive(g, geo):
                add("Location", _coordinates(g, geo))
                placed.add(geo)
    return [{"group": name, "items": sorted(buckets[name], key=lambda i: i["label"])}
            for name in GROUP_ORDER if buckets[name]]


def _is_sensitive(g, node) -> bool:
    return any((node, p, None) in g for p in _SENSITIVE)


def _life_event(store, g, node) -> dict | None:
    """A life event shows only what it says: its own label, type and date; nothing to say -> no item."""
    own = store._label(node)
    kind = _str(_first(g, node, PRIVPKG.lifeEventType))
    day = _str(_first(g, node, PRIVPKG.lifeEventDate))
    if kind == "condition_onset":
        cond = _str(_first(g, node, PRIVPKG.onsetCondition))
        what = f"Health condition began: {cond}" if cond else "Health condition began"
    else:
        what = kind.replace("_", " ").capitalize() if kind else None
    parts = [what, iso_day(day) or day]
    detail = " \u00b7 ".join(p for p in parts if p) or None
    if own is None and detail is None:
        return None
    return {"label": own or "Life event", "detail": detail, "since": None}


def _other(store, labels, g, node, types) -> dict | None:
    if PRIVPKG.LifeEvent in types:
        return _life_event(store, g, node)
    kind = labels.label(sorted(types, key=str)[0]) if types else None
    label = store._label(node) or kind or labels.label(node)
    return {"label": label, "detail": None if kind == label else kind, "since": None}


