"""Weekly rhythm of one persona (GET /rhythm): weekday x hour grids for timed kinds, weekday counts for dated kinds."""
from __future__ import annotations

from datetime import date

from rdflib import RDF, Graph, Namespace, URIRef

from privpkg.namespaces import PRIVPKG, SCHEMA
from viewer.graph import GraphStore, iso_day

SIOC = Namespace("http://rdfs.org/sioc/ns#")
# (kind, subject class, date predicate); weekday 0 = Monday
HOURLY: tuple[tuple[str, URIRef, URIRef], ...] = (
    ("calls", PRIVPKG.CallEvent, SCHEMA.startDate),
    ("events", SCHEMA.Event, SCHEMA.startDate),
)
DAILY: tuple[tuple[str, URIRef, URIRef], ...] = (
    ("messages", SIOC.Thread, SCHEMA.dateCreated),
    ("visits", PRIVPKG.LocationVisit, SCHEMA.startDate),
    ("transactions", PRIVPKG.Transaction, SCHEMA.orderDate),
)


def _values(g: Graph, cls: URIRef, pred: URIRef) -> list[str]:
    return [str(v) for s in g.subjects(RDF.type, cls) for v in [g.value(s, pred)] if v is not None]


def hour_of(value: str) -> int | None:
    """Hour of a YYYY-MM-DDTHH:MM dateTime string; None for a plain date or anything unparsable."""
    if len(value) < 13 or value[10] != "T" or not value[11:13].isdigit():
        return None
    hour = int(value[11:13])
    return hour if hour < 24 else None


def hourly(values: list[str]) -> dict:
    grid = [[0] * 24 for _ in range(7)]
    for v in values:
        day, hour = iso_day(v), hour_of(v)
        if day is not None and hour is not None:
            grid[date.fromisoformat(day).weekday()][hour] += 1
    total = sum(map(sum, grid))
    peak = None
    if total:
        count, wd, hr = max((grid[w][h], -w, -h) for w in range(7) for h in range(24))
        peak = {"weekday": -wd, "hour": -hr, "count": count}
    return {"grid": grid, "total": total, "peak": peak}


def daily(values: list[str]) -> dict:
    counts = [0] * 7
    for v in values:
        day = iso_day(v)
        if day is not None:
            counts[date.fromisoformat(day).weekday()] += 1
    total = sum(counts)
    peak = None
    if total:
        count, wd = max((c, -w) for w, c in enumerate(counts))
        peak = {"weekday": -wd, "count": count}
    return {"counts": counts, "total": total, "peak": peak}


def _compute(store: GraphStore, pid: str, sources: list[str]) -> dict:
    g = store.persona_graph(pid, sources)
    return {
        "hourly": [{"kind": kind, **hourly(_values(g, cls, pred))} for kind, cls, pred in HOURLY],
        "daily": [{"kind": kind, **daily(_values(g, cls, pred))} for kind, cls, pred in DAILY],
    }


def rhythm(store: GraphStore, pid: str, sources: list[str]) -> dict:
    """Cached per (persona, sources) until store.load()."""
    key = ("rhythm", pid, tuple(sources))
    if key not in store.cache:
        store.cache[key] = _compute(store, pid, sources)
    return store.cache[key]
