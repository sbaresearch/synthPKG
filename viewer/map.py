"""Places, visits and commute routes of one persona for the Map tab (GET /map)."""
from __future__ import annotations

from rdflib import RDF, Graph, URIRef
from rdflib.term import Node

from privpkg.namespaces import PRIVPKG, SCHEMA
from viewer.graph import GraphStore, _local


def _text(g: Graph, s: Node, p: URIRef) -> str | None:
    v = g.value(s, p)
    return None if v is None else str(v)


def coords(g: Graph, node: Node) -> tuple[float, float] | None:
    """(lat, lon) of a place through schema:geo, or of a GeoCoordinates node itself; None if either is missing."""
    geo = g.value(node, SCHEMA.geo)
    target = geo if geo is not None else node
    lat, lon = g.value(target, SCHEMA.latitude), g.value(target, SCHEMA.longitude)
    try:
        return (float(lat), float(lon)) if lat is not None and lon is not None else None
    except (TypeError, ValueError):
        return None


def _place(store: GraphStore, g: Graph, place: Node, xy: tuple[float, float]) -> dict:
    return {"id": str(place), "name": store._label(place) or _local(str(place)), "type": _text(g, place, PRIVPKG.placeType),
            "lat": xy[0], "lon": xy[1], "visits": 0, "first": None, "last": None,
            "private": (place, None, None) not in store.graphs["observed"]}


def _routes(store: GraphStore, g: Graph) -> list[dict]:
    out = []
    for r in sorted(g.subjects(RDF.type, PRIVPKG.CommuteRoute), key=str):
        wps = sorted(g.objects(r, PRIVPKG.routeWaypoint), key=lambda w: (int(g.value(w, PRIVPKG.waypointOrder) or 0), str(w)))
        points = [list(xy) for xy in (coords(g, w) for w in wps) if xy is not None]
        if len(points) >= 2:
            out.append({"id": str(r), "name": store._label(r) or _local(str(r)), "points": points})
    return out


def _compute(store: GraphStore, pid: str, sources: list[str]) -> dict:
    g = store.persona_graph(pid, sources)
    places: dict[str, dict] = {}
    unplaced: dict[str, dict] = {}
    visits: list[dict] = []
    for v in g.subjects(RDF.type, PRIVPKG.LocationVisit):
        place, when = g.value(v, PRIVPKG.visitedPlace), g.value(v, SCHEMA.startDate)
        if place is None or when is None:
            continue
        xy = coords(g, place)
        if xy is None:
            rec = unplaced.setdefault(str(place), {"place": str(place), "name": store._label(place) or _local(str(place)),
                                                   "type": _text(g, place, PRIVPKG.placeType), "visits": 0})
            rec["visits"] += 1
            continue
        rec = places.get(str(place)) or places.setdefault(str(place), _place(store, g, place, xy))
        time = str(when)
        rec["visits"] += 1
        rec["first"] = min(rec["first"] or time, time)
        rec["last"] = max(rec["last"] or time, time)
        visits.append({"id": str(v), "place": str(place), "time": time,
                       "purpose": _text(g, v, PRIVPKG.visitPurpose), "source": store.source_of(v, sources)})
    home = URIRef(str(store._iri(pid)) + "_location_home")
    home_xy = coords(g, home) if "private" in sources else None
    if home_xy is not None and str(home) not in places:
        places[str(home)] = {**_place(store, g, home, home_xy), "name": store._label(home) or "Home", "type": "home"}
    visits.sort(key=lambda x: (x["time"], x["id"]))
    return {
        "places": sorted(places.values(), key=lambda p: p["id"]),
        "visits": visits,
        "routes": _routes(store, g),
        "unplaced": sorted(unplaced.values(), key=lambda u: (-u["visits"], u["name"])),
        "span": {"start": visits[0]["time"][:10] if visits else None, "end": visits[-1]["time"][:10] if visits else None},
    }


def map_data(store: GraphStore, pid: str, sources: list[str]) -> dict:
    """Cached per (persona, sources) until store.load()."""
    key = ("map", pid, tuple(sources))
    if key not in store.cache:
        store.cache[key] = _compute(store, pid, sources)
    return store.cache[key]
