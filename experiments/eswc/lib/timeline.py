"""Render an observed PKG as dated text lines in TimelineQA's style.

Pure function from an ``rdflib.Graph`` to ``TimelineLine`` objects; one SPARQL query and one
sentence template per domain. Registers no metric.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time

import rdflib

DOMAINS = ("calendar", "communication", "transaction", "visit", "refill", "trip", "vitals", "sensors")

_PREFIXES = """
PREFIX schema:  <https://schema.org/>
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX llmp:    <https://w3id.org/llm-persona#>
PREFIX sosa:    <http://www.w3.org/ns/sosa/>
PREFIX sioc:    <http://rdfs.org/sioc/ns#>
PREFIX foaf:    <http://xmlns.com/foaf/0.1/>
PREFIX rdf:     <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
"""

_QUERIES = {
    "calendar": """SELECT ?x ?start ?end ?name ?cat ?mode WHERE {
        ?x a schema:Event ; schema:startDate ?start .
        OPTIONAL { ?x schema:endDate ?end } OPTIONAL { ?x schema:name ?name }
        OPTIONAL { ?x synthpkg:eventCategory ?cat } OPTIONAL { ?x synthpkg:meetingMode ?mode } }""",
    "attendees": """SELECT DISTINCT ?x ?an WHERE {
        ?x schema:attendee ?a . ?a a foaf:Person ; foaf:name ?an .
        FILTER NOT EXISTS { ?a a llmp:LLMPersona } }""",
    "email": """SELECT ?x ?when ?name ?sender ?n WHERE {
        ?p synthpkg:hasEmailThread ?x . ?x schema:dateCreated ?when .
        OPTIONAL { ?x schema:name ?name } OPTIONAL { ?x synthpkg:senderName ?sender }
        OPTIONAL { ?x synthpkg:messageCount ?n } }""",
    "call": """SELECT ?x ?when ?dur ?dir ?who WHERE {
        ?p synthpkg:hasCall ?x . ?x schema:startDate ?when .
        OPTIONAL { ?x synthpkg:callDuration ?dur } OPTIONAL { ?x synthpkg:callDirection ?dir }
        OPTIONAL { ?x synthpkg:contactName ?who } }""",
    "transaction": """SELECT ?x ?when ?name ?price ?cur ?cat ?merchant WHERE {
        ?x a synthpkg:Transaction ; schema:orderDate ?when .
        OPTIONAL { ?x schema:name ?name } OPTIONAL { ?x schema:price ?price }
        OPTIONAL { ?x schema:priceCurrency ?cur } OPTIONAL { ?x synthpkg:transactionCategory ?cat }
        OPTIONAL { ?x synthpkg:involvesEntity ?m . ?m schema:name ?merchant } }""",
    "visit": """SELECT ?x ?when ?place ?purpose WHERE {
        ?x a synthpkg:LocationVisit ; schema:startDate ?when .
        OPTIONAL { ?x synthpkg:visitedPlace ?pl . OPTIONAL { ?pl schema:name ?place } }
        OPTIONAL { ?x synthpkg:visitPurpose ?purpose } }""",
    "refill": """SELECT ?x ?when ?label WHERE {
        ?p synthpkg:hasMedicationRefill ?x . ?x synthpkg:refillDate ?when .
        OPTIONAL { ?x synthpkg:medicationLabel ?label } }""",
    "trip": """SELECT ?x ?when ?end ?name ?dest ?purpose WHERE {
        ?x a synthpkg:Trip ; schema:startDate ?when .
        OPTIONAL { ?x schema:endDate ?end } OPTIONAL { ?x schema:name ?name }
        OPTIONAL { ?x synthpkg:destination ?dest } OPTIONAL { ?x synthpkg:travelPurpose ?purpose } }""",
    "observation": """SELECT ?x ?when ?prop ?val WHERE {
        ?x a sosa:Observation ; sosa:observedProperty ?prop ; sosa:resultTime ?when ; sosa:hasSimpleResult ?val }""",
}

PREFIXES = _PREFIXES  # public alias for sibling modules

_MEDICAL = rdflib.URIRef("https://schema.org/MedicalClinic")
_VITAL_PROPS = ("weight", "bmi", "resting_hr")
_SENSOR_PROPS = ("steps", "sleep")


@dataclass(frozen=True)
class TimelineLine:
    date: date
    ts: datetime | None
    domain: str
    text: str


def _py(v):
    return None if v is None else v.toPython()


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _when(v) -> tuple[date, datetime | None]:
    v = _py(v)
    if isinstance(v, datetime):
        return v.date(), v
    return v, None


def _num(v) -> str:
    x = _py(v)
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _clock(ts: datetime | None) -> str:
    return f" at {ts:%H:%M}" if ts is not None and ts.time() != time.min else ""


def _sentence(text: str) -> str:
    return text.rstrip(".") + "."


def _line(domain: str, when, text: str) -> TimelineLine:
    d, ts = _when(when)
    return TimelineLine(d, ts, domain, _sentence(text))


def _order(line: TimelineLine):
    return (line.ts or datetime.combine(line.date, time.min), line.domain, line.text)


class _PerSubject:
    """One line per graph subject: OPTIONAL joins can multiply rows; the smallest rendering wins."""

    def __init__(self):
        self._by_subject: dict[str, TimelineLine] = {}

    def add(self, subject, line: TimelineLine) -> None:
        key = str(subject)
        if key not in self._by_subject or _order(line) < _order(self._by_subject[key]):
            self._by_subject[key] = line

    def lines(self) -> list[TimelineLine]:
        return list(self._by_subject.values())


def _calendar(g) -> list[TimelineLine]:
    attendees: dict[str, set[str]] = defaultdict(set)
    for row in g.query(_PREFIXES + _QUERIES["attendees"]):
        attendees[str(row.x)].add(_s(row.an))
    out = _PerSubject()
    for r in g.query(_PREFIXES + _QUERIES["calendar"]):
        d, ts = _when(r.start)
        title = _s(r.name) or (_s(r.cat).replace("_", " ") + " event" if _s(r.cat) else "untitled")
        medical = (r.x, rdflib.RDF.type, _MEDICAL) in g
        kind = "a medical appointment" if medical else "a calendar event"
        text = f"You had {kind} \"{title}\"{_clock(ts)}"
        if r.end is not None and isinstance(_py(r.end), datetime) and ts is not None:
            text += f" until {_py(r.end):%H:%M}"
        if _s(r.mode):
            text += f" ({_s(r.mode).replace('_', ' ')})"
        names = sorted(attendees[str(r.x)])
        if names:
            text += f" with {', '.join(names)}"
        out.add(r.x, TimelineLine(d, ts, "calendar", _sentence(text)))
    return out.lines()


def _communication(g) -> list[TimelineLine]:
    out = _PerSubject()
    for r in g.query(_PREFIXES + _QUERIES["email"]):
        text = f"You had an email thread \"{_s(r.name) or 'untitled'}\""
        if _s(r.sender):
            text += f" with {_s(r.sender)}"
        if r.n is not None:
            text += f" ({_num(r.n)} messages)"
        out.add(r.x, _line("communication", r.when, text))
    for r in g.query(_PREFIXES + _QUERIES["call"]):
        _, ts = _when(r.when)
        dirn = _s(r.dir)
        text = "You received a phone call" if dirn == "incoming" else "You made a phone call"
        if _s(r.who):
            text += f" {'from' if dirn == 'incoming' else 'to'} {_s(r.who)}"
        text += _clock(ts)
        if r.dur is not None:
            text += f", lasting {_num(r.dur)} seconds"
        out.add(r.x, _line("communication", r.when, text))
    return out.lines()


def _transaction(g) -> list[TimelineLine]:
    out = _PerSubject()
    for r in g.query(_PREFIXES + _QUERIES["transaction"]):
        what = _s(r.name) or (_s(r.cat).replace("_", " ") if _s(r.cat) else "an item")
        text = f"You bought {what}"
        if _s(r.merchant):
            text += f" at {_s(r.merchant)}"
        if r.price is not None:
            text += f" for {_s(r.price)}" + (f" {_s(r.cur)}" if _s(r.cur) else "")
        out.add(r.x, _line("transaction", r.when, text))
    return out.lines()


def _visit(g) -> list[TimelineLine]:
    out = _PerSubject()
    for r in g.query(_PREFIXES + _QUERIES["visit"]):
        _, ts = _when(r.when)
        text = f"You visited {_s(r.place) or 'a place'}{_clock(ts)}"
        if _s(r.purpose):
            text += f" ({_s(r.purpose).replace('_', ' ')})"
        out.add(r.x, _line("visit", r.when, text))
    return out.lines()


def _refill(g) -> list[TimelineLine]:
    out = _PerSubject()
    for r in g.query(_PREFIXES + _QUERIES["refill"]):
        out.add(r.x, _line("refill", r.when, f"You refilled your prescription for {_s(r.label) or 'a medication'}"))
    return out.lines()


def _trip(g) -> list[TimelineLine]:
    out = _PerSubject()
    for r in g.query(_PREFIXES + _QUERIES["trip"]):
        text = f"You started a trip to {_s(r.dest) or _s(r.name) or 'an unknown destination'}"
        if _s(r.purpose):
            text += f" ({_s(r.purpose).replace('_', ' ')})"
        if r.end is not None:
            text += f", returning on {_py(r.end):%Y/%m/%d}"
        out.add(r.x, _line("trip", r.when, text))
    return out.lines()


def _daily(g) -> list[TimelineLine]:
    """Vitals (weight, bmi, resting_hr) and sensors (steps, sleep): one summary line per day each."""
    per_day: dict[tuple[str, date], dict[str, str]] = defaultdict(dict)
    for r in g.query(_PREFIXES + _QUERIES["observation"]):
        prop = _s(r.prop).rsplit("/", 1)[-1]
        domain = "vitals" if prop in _VITAL_PROPS else "sensors" if prop in _SENSOR_PROPS else None
        if domain is not None:
            per_day[(domain, _when(r.when)[0])][prop] = _num(r.val)
    templates = {
        "vitals": [("weight", "weight {} kg"), ("bmi", "BMI {}"), ("resting_hr", "resting heart rate {} bpm")],
        "sensors": [("steps", "{} steps"), ("sleep", "{} hours of sleep")],
    }
    out = []
    for (domain, d), vals in per_day.items():
        parts = [tpl.format(vals[p]) for p, tpl in templates[domain] if p in vals]
        verb = "Your vitals were" if domain == "vitals" else "Your activity was"
        out.append(TimelineLine(d, None, domain, _sentence(f"{verb}: {', '.join(parts)}")))
    return out


_RENDERERS = {
    "calendar": _calendar, "communication": _communication, "transaction": _transaction,
    "visit": _visit, "refill": _refill, "trip": _trip,
}


def render_timeline(observed: rdflib.Graph, *, window: tuple[date, date] | None = None,
                    domains: frozenset[str] | None = None, max_lines: int | None = None) -> list[TimelineLine]:
    """Dated lines for ``observed``, sorted by (ts or date, domain, text); truncation keeps the earliest."""
    if domains is not None and not domains <= set(DOMAINS):
        raise ValueError(f"unknown timeline domains: {sorted(domains - set(DOMAINS))}")
    wanted = set(DOMAINS) if domains is None else set(domains)
    lines: list[TimelineLine] = []
    for name, fn in _RENDERERS.items():
        if name in wanted:
            lines += fn(observed)
    if wanted & {"vitals", "sensors"}:
        lines += [x for x in _daily(observed) if x.domain in wanted]
    if window is not None:
        lo, hi = window
        lines = [x for x in lines if lo <= x.date <= hi]
    lines = sorted(lines, key=_order)
    return lines if max_lines is None else lines[:max_lines]


def format_lines(lines: list[TimelineLine]) -> str:
    """``YYYY/MM/DD, <sentence>.`` per line."""
    return "\n".join(f"{x.date:%Y/%m/%d}, {x.text}" for x in lines)
