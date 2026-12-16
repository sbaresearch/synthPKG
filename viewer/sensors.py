"""Sensor series, activity intervals and before/during/after means of one persona (GET /sensors)."""
from __future__ import annotations

from datetime import date

from rdflib import RDF, Graph, Namespace

from privpkg.namespaces import PRIVPKG, SCHEMA
from viewer.graph import GraphStore, _local, iso_day

SOSA = Namespace("http://www.w3.org/ns/sosa/")
KINDS: tuple[str, ...] = ("gym", "sports_purchase", "trip", "sick_leave", "condition_phase")
SPORTS_CATEGORIES = frozenset({"sports", "fitness"})
WINDOW = 7   # days before the start and after the end of an interval
_EPOCH = date(1970, 1, 1).toordinal()


def epoch_day(day: str) -> int:
    """Days since 1970-01-01 of a YYYY-MM-DD string."""
    return date.fromisoformat(day).toordinal() - _EPOCH


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def window_means(points: dict[int, float], start: int, end: int, window: int = WINDOW) -> tuple:
    """Mean of the daily values in [start-window, start-1], [start, end] and [end+1, end+window]; None where no value."""
    def mean_in(a: int, b: int) -> float | None:
        return _mean([points[d] for d in range(a, b + 1) if d in points])
    return mean_in(start - window, start - 1), mean_in(start, end), mean_in(end + 1, end + window)


def summarize(series: dict[str, dict[int, float]], intervals: list[dict]) -> list[dict]:
    """One row per kind x property: window means averaged over the kind's occurrences (n), rounded to 2 decimals.

    A row is left out when no occurrence has a value in any window; a window without values is None.
    """
    rows = []
    for kind in KINDS:
        occurrences = [i for i in intervals if i["kind"] == kind]
        if not occurrences:
            continue
        for prop in sorted(series):
            means = [window_means(series[prop], epoch_day(i["start"]), epoch_day(i["end"])) for i in occurrences]
            cols = [_mean([m[k] for m in means if m[k] is not None]) for k in range(3)]
            if all(c is None for c in cols):
                continue
            rows.append({"kind": kind, "property": prop, "n": len(occurrences),
                         **{name: None if c is None else round(c, 2) for name, c in zip(("before", "during", "after"), cols)}})
    return rows


def _series(g: Graph) -> tuple[dict[str, dict[int, float]], dict[str, str]]:
    by: dict[str, dict[int, float]] = {}
    units: dict[str, str] = {}
    for o in sorted(g.subjects(RDF.type, SOSA.Observation), key=str):
        prop, value = g.value(o, SOSA.observedProperty), g.value(o, SOSA.hasSimpleResult)
        day = iso_day(g.value(o, PRIVPKG.resultDate) or g.value(o, SOSA.resultTime))
        if prop is None or value is None or day is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        name = _local(str(prop))
        by.setdefault(name, {})[epoch_day(day)] = number
        units.setdefault(name, str(g.value(o, PRIVPKG.unit) or ""))
    return by, units


def _interval(store: GraphStore, kind: str, node, label: str, start: str, end: str, sources: list[str]) -> dict:
    return {"kind": kind, "id": str(node), "label": label, "start": start, "end": end, "source": store.source_of(node, sources)}


def _intervals(store: GraphStore, g: Graph, sources: list[str]) -> list[dict]:
    out: list[dict] = []
    gym: dict[str, tuple] = {}
    for v in sorted(g.subjects(RDF.type, PRIVPKG.LocationVisit), key=str):
        place = g.value(v, PRIVPKG.visitedPlace)
        day = iso_day(g.value(v, SCHEMA.startDate))
        if place is not None and day and str(g.value(place, PRIVPKG.placeType) or "") == "gym":
            gym.setdefault(day, (v, place))
    for day, (v, place) in sorted(gym.items()):
        out.append(_interval(store, "gym", v, f"Gym: {store._label(place) or _local(str(place))}", day, day, sources))
    buys: dict[str, object] = {}
    for t in sorted(g.subjects(RDF.type, PRIVPKG.Transaction), key=str):
        day = iso_day(g.value(t, SCHEMA.orderDate))
        if day and str(g.value(t, PRIVPKG.transactionCategory) or "") in SPORTS_CATEGORIES:
            buys.setdefault(day, t)
    for day, t in sorted(buys.items()):
        out.append(_interval(store, "sports_purchase", t, f"Sports purchase: {store._label(t) or _local(str(t))}", day, day, sources))
    for kind, cls in (("trip", PRIVPKG.Trip), ("sick_leave", PRIVPKG.SickLeave), ("condition_phase", PRIVPKG.ConditionPhase)):
        for s in sorted(g.subjects(RDF.type, cls), key=str):
            start, end = iso_day(g.value(s, SCHEMA.startDate)), iso_day(g.value(s, SCHEMA.endDate))
            if start is None:
                continue
            end = end if end and end >= start else start
            out.append(_interval(store, kind, s, store._label(s) or kind.replace("_", " "), start, end, sources))
    return out


def _compute(store: GraphStore, pid: str, sources: list[str]) -> dict:
    g = store.persona_graph(pid, sources)
    by, units = _series(g)
    intervals = _intervals(store, g, sources)
    return {
        "series": [{"property": p, "unit": units[p], "points": [[d, v] for d, v in sorted(by[p].items())]} for p in sorted(by)],
        "intervals": intervals,
        "summary": summarize(by, intervals),
    }


def sensors(store: GraphStore, pid: str, sources: list[str]) -> dict:
    """Cached per (persona, sources) until store.load()."""
    key = ("sensors", pid, tuple(sources))
    if key not in store.cache:
        store.cache[key] = _compute(store, pid, sources)
    return store.cache[key]
