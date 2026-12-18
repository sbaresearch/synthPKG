"""TimelineQA-style questions with gold answers computed by SPARQL over observed ∪ private_truth.

Pure: no LLM calls, no file writes. Templates are data (``Template``); a template is *instantiable*
when its binder yields at least one binding on the persona's graph. Each template declares the
scope (date window, timeline domains) the answerer is shown. Gold answers are stored normalised
(``normalise_answer``) so the comparison compares like with like.
"""
from __future__ import annotations

import calendar
import logging
import random
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from datetime import date, datetime
from typing import Callable

import rdflib

from experiments.eswc.lib.timeline import PREFIXES as _TIMELINE_PREFIXES
from experiments.eswc.lib.timeline import render_timeline

log = logging.getLogger(__name__)
CATEGORIES = ("atomic", "count", "aggregation", "temporal")
_PREFIXES = _TIMELINE_PREFIXES + "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>\n"

_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%B %d %Y", "%b %d, %Y")


@dataclass
class TqaPersona:
    """What question generation and answering need of a persona."""
    persona_id: str
    persona_dir: Path
    observed: rdflib.Graph | None
    private_truth: rdflib.Graph | None = None


@dataclass(frozen=True)
class Question:
    qid: str
    category: str
    text: str
    sparql: str
    gold: frozenset[str]
    scope_window: tuple[date, date] | None
    scope_domains: frozenset[str] | None
    abstention: bool


_UNIT = re.compile(r"^(.+?)\s*(?:eur|usd|gbp|€|\$|£|kg|bpm|hours|h|min|km)$")


def normalise_answer(s: str) -> str:
    """Casefold, strip, drop diacritics, dates to ISO, numbers rounded to 6 decimals.

    A trailing currency or unit token (``103.26 eur``, ``72 bpm``) is dropped when what precedes it
    is a number.
    """
    s = unicodedata.normalize("NFKD", str(s)).casefold().strip()
    s = "".join(c for c in s if not unicodedata.combining(c))
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    m = _UNIT.match(s)
    if m is not None:
        try:
            float(m.group(1))
            s = m.group(1)
        except ValueError:
            pass
    try:
        x = float(s)
    except ValueError:
        return s
    if x != x or x in (float("inf"), float("-inf")):
        return s
    r = f"{round(x, 6):.6f}".rstrip("0").rstrip(".")
    return "0" if r in ("", "-0") else r


def _term_text(t) -> str:
    v = t.toPython() if isinstance(t, rdflib.Literal) else t
    return str(v.days) if hasattr(v, "days") and hasattr(v, "seconds") else str(t)


def run_sparql(g: rdflib.Graph, sparql: str) -> frozenset[str]:
    """Normalised first-column values of ``sparql`` over ``g`` (durations become whole days)."""
    return frozenset(normalise_answer(_term_text(r[0])) for r in g.query(sparql) if r[0] is not None)


def _rows(g, body: str) -> list[dict]:
    return [{str(k): _term_text(v) for k, v in r.asdict().items()} for r in g.query(_PREFIXES + body)]


def _lit(v) -> str:
    if isinstance(v, rdflib.URIRef):
        return f"<{v}>"
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return str(v)


# --- shared SPARQL fragments -------------------------------------------------------------------
_EVENT = """?e a schema:Event ; schema:startDate ?s .
    OPTIONAL { ?e schema:name ?n } OPTIONAL { ?e synthpkg:eventCategory ?c }
    BIND(SUBSTR(STR(?s), 1, 10) AS ?d)
    BIND(IF(EXISTS { ?e schema:medicalSpecialty ?_sp }, "medical appointment",
            COALESCE(STR(?n), CONCAT(STR(?c), " event"), "untitled")) AS ?label)"""
_TX = """?t a synthpkg:Transaction ; schema:orderDate ?s ; schema:price ?price .
    OPTIONAL { ?t synthpkg:involvesEntity ?m . ?m schema:name ?merchant }
    FILTER(STRSTARTS(STR(?s), {month}))"""
_PRESENT = {
    "event": "?e a schema:Event ; schema:startDate ?s",
    "message": "{ ?p synthpkg:hasEmailThread ?e . ?e schema:dateCreated ?s } UNION "
               "{ ?p synthpkg:hasCall ?e . ?e schema:startDate ?s }",
    "transaction": "?e a synthpkg:Transaction ; schema:orderDate ?s ; schema:price ?price",
    "merchant": "?e a synthpkg:Transaction ; schema:orderDate ?s ; schema:price ?price ; "
                "synthpkg:involvesEntity ?m . ?m schema:name ?merchant",
}


# --- binders: graph -> list of parameter dicts -------------------------------------------------
def _sparql_binder(body: str) -> Callable:
    return lambda g, span: _rows(g, body)


def _month_binder(presence: str, only_populated: bool) -> Callable:
    """Every month of the data span (optionally only months where ``presence`` matches)."""
    def bind(g, span):
        if not _rows(g, f"SELECT ?s WHERE {{ {presence} }} LIMIT 1"):
            return []
        if only_populated:
            return _rows(g, f"SELECT DISTINCT (SUBSTR(STR(?s), 1, 7) AS ?month) WHERE {{ {presence} }}")
        lo, hi = span
        out, y, m = [], lo.year, lo.month
        while (y, m) <= (hi.year, hi.month):
            out.append({"month": f"{y:04d}-{m:02d}"})
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out
    return bind


def _events(g) -> list[dict]:
    """Calendar events with a label unique across the persona (so the question is unambiguous)."""
    rows = _rows(g, f"SELECT DISTINCT ?e ?label ?d WHERE {{ {_EVENT} }}")
    count = {}
    for r in rows:
        count[r["label"]] = count.get(r["label"], 0) + 1
    return sorted((r for r in rows if count[r["label"]] == 1), key=lambda r: (r["d"], r["label"]))


def _pair_binder(ordered: bool) -> Callable:
    def bind(g, span):
        ev = _events(g)
        out = []
        for i, a in enumerate(ev):
            for b in ev[i + 1:]:
                if a["d"] == b["d"]:
                    continue
                pair = [(a, b)] + ([(b, a)] if ordered else [])
                out += [{"a": rdflib.URIRef(x["e"]), "a_label": x["label"], "a_date": x["d"],
                         "b": rdflib.URIRef(y["e"]), "b_label": y["label"], "b_date": y["d"]} for x, y in pair]
        return out
    return bind


# --- scopes: params -> (window, domains) -------------------------------------------------------
def _day(p) -> date:
    return date.fromisoformat(p["day"])


def _day_scope(domain: str) -> Callable:
    return lambda p: ((_day(p), _day(p)), frozenset({domain}))


def _month_scope(domain: str) -> Callable:
    def scope(p):
        y, m = map(int, p["month"].split("-"))
        return (date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])), frozenset({domain})
    return scope


def _pair_scope(p):
    lo, hi = sorted((date.fromisoformat(p["a_date"]), date.fromisoformat(p["b_date"])))
    return (lo, hi), frozenset({"calendar"})


def _whole(domain: str) -> Callable:
    return lambda p: (None, frozenset({domain}))


@dataclass(frozen=True)
class Template:
    name: str
    category: str
    text: str            # str.format pattern over the binding
    sparql: str          # str.format pattern; bindings are rendered as SPARQL terms
    bind: Callable       # (graph, (first_date, last_date)) -> list of binding dicts
    scope: Callable      # binding -> (window | None, domains | None)


def _t(name, category, text, sparql, bind, scope) -> Template:
    return Template(name, category, text, _PREFIXES + sparql, bind, scope)


_DAYS_OF = lambda body: _sparql_binder(f"SELECT DISTINCT (SUBSTR(STR(?s), 1, 10) AS ?day) WHERE {{ {body} }}")  # noqa: E731
_ON_DAY = "FILTER(STRSTARTS(STR(?s), {day}))"

TEMPLATES: tuple[Template, ...] = (
    # atomic
    _t("meet_on_day", "atomic", "Who did I meet on {day}?",
       "SELECT DISTINCT ?name WHERE { ?e a schema:Event ; schema:startDate ?s ; schema:attendee ?a . "
       "?a a foaf:Person ; foaf:name ?name . FILTER NOT EXISTS { ?a a llmp:LLMPersona } " + _ON_DAY + " }",
       _sparql_binder("SELECT DISTINCT (SUBSTR(STR(?s), 1, 10) AS ?day) WHERE { ?e schema:startDate ?s ; "
                      "schema:attendee ?a . ?a a foaf:Person . FILTER NOT EXISTS { ?a a llmp:LLMPersona } }"),
       _day_scope("calendar")),
    _t("where_on_day", "atomic", "Where was I on {day}?",
       "SELECT DISTINCT ?place WHERE { ?v a synthpkg:LocationVisit ; schema:startDate ?s ; "
       "synthpkg:visitedPlace ?pl . ?pl schema:name ?place . " + _ON_DAY + " }",
       _sparql_binder("SELECT DISTINCT (SUBSTR(STR(?s), 1, 10) AS ?day) WHERE { ?v a synthpkg:LocationVisit ; "
                      "schema:startDate ?s ; synthpkg:visitedPlace ?pl . ?pl schema:name ?place }"),
       _day_scope("visit")),
    _t("buy_at_on_day", "atomic", "What did I buy at {merchant} on {day}?",
       "SELECT DISTINCT ?item WHERE { ?t a synthpkg:Transaction ; schema:orderDate ?s ; "
       "synthpkg:involvesEntity ?m . ?m schema:name ?merchant . OPTIONAL { ?t schema:name ?n } "
       "OPTIONAL { ?t synthpkg:transactionCategory ?c } BIND(COALESCE(STR(?n), STR(?c)) AS ?item) "
       "FILTER(STR(?merchant) = {merchant}) " + _ON_DAY + " }",
       _sparql_binder("SELECT DISTINCT (SUBSTR(STR(?s), 1, 10) AS ?day) (STR(?merchant) AS ?merchant) WHERE "
                      "{ ?t a synthpkg:Transaction ; schema:orderDate ?s ; synthpkg:involvesEntity ?m . "
                      "?m schema:name ?merchant }"),
       _day_scope("transaction")),
    _t("buy_on_day", "atomic", "What did I buy on {day}?",
       "SELECT DISTINCT ?item WHERE { ?t a synthpkg:Transaction ; schema:orderDate ?s . "
       "OPTIONAL { ?t schema:name ?n } OPTIONAL { ?t synthpkg:transactionCategory ?c } "
       "BIND(COALESCE(STR(?n), STR(?c)) AS ?item) " + _ON_DAY + " }",
       _DAYS_OF("?t a synthpkg:Transaction ; schema:orderDate ?s"),
       _day_scope("transaction")),
    _t("trip_purpose", "atomic", "What was the purpose of the trip that started on {day}?",
       "SELECT DISTINCT ?purpose WHERE { ?x a synthpkg:Trip ; schema:startDate ?s ; "
       "synthpkg:travelPurpose ?purpose . " + _ON_DAY + " }",
       _DAYS_OF("?x a synthpkg:Trip ; schema:startDate ?s ; synthpkg:travelPurpose ?purpose"),
       _day_scope("trip")),
    _t("last_clinic", "atomic", "When did I last visit a clinic?",
       "SELECT ?d WHERE { ?e a schema:Event ; schema:medicalSpecialty ?sp ; schema:startDate ?s . "
       "BIND(SUBSTR(STR(?s), 1, 10) AS ?d) } ORDER BY DESC(?d) LIMIT 1",
       _sparql_binder("SELECT DISTINCT ('clinic' AS ?kind) WHERE { ?e a schema:Event ; schema:medicalSpecialty ?sp }"),
       _whole("calendar")),
    # count
    _t("count_events", "count", "How many calendar events did I have in {month}?",
       "SELECT (COUNT(DISTINCT ?e) AS ?n) WHERE { ?e a schema:Event ; schema:startDate ?s . "
       "FILTER(STRSTARTS(STR(?s), {month})) }",
       _month_binder(_PRESENT["event"], False), _month_scope("calendar")),
    _t("count_messages", "count", "How many email threads and phone calls did I have in {month}?",
       "SELECT (COUNT(DISTINCT ?e) AS ?n) WHERE { " + _PRESENT["message"] + " FILTER(STRSTARTS(STR(?s), {month})) }",
       _month_binder(_PRESENT["message"], False), _month_scope("communication")),
    _t("count_transactions", "count", "How many transactions did I make in {month}?",
       "SELECT (COUNT(DISTINCT ?e) AS ?n) WHERE { ?e a synthpkg:Transaction ; schema:orderDate ?s . "
       "FILTER(STRSTARTS(STR(?s), {month})) }",
       _month_binder(_PRESENT["transaction"], False), _month_scope("transaction")),
    # aggregation
    _t("total_spent", "aggregation", "What is the total amount I spent in {month}?",
       "SELECT (SUM(xsd:decimal(STR(?price))) AS ?total) WHERE { " + _TX + " }",
       _month_binder(_PRESENT["transaction"], False), _month_scope("transaction")),
    _t("average_transaction", "aggregation", "What was my average transaction amount in {month}?",
       "SELECT (AVG(xsd:decimal(STR(?price))) AS ?avg) WHERE { " + _TX + " }",
       _month_binder(_PRESENT["transaction"], True), _month_scope("transaction")),
    _t("top_merchant", "aggregation", "Which merchant did I spend the most at in {month}? (ties: alphabetical first)",
       "SELECT (STR(?merchant) AS ?top) WHERE { " + _TX + " } GROUP BY ?merchant "
       "ORDER BY DESC(SUM(xsd:decimal(STR(?price)))) ?merchant LIMIT 1",
       _month_binder(_PRESENT["merchant"], True), _month_scope("transaction")),
    # temporal
    _t("happened_before", "temporal", 'Did "{a_label}" happen before "{b_label}"?',
       'SELECT (IF(SUBSTR(STR(?sa), 1, 10) < SUBSTR(STR(?sb), 1, 10), "yes", "no") AS ?r) WHERE '
       "{ {a} schema:startDate ?sa . {b} schema:startDate ?sb }",
       _pair_binder(True), _pair_scope),
    _t("days_between", "temporal", 'How many days passed between "{a_label}" and "{b_label}"?',
       'SELECT ((xsd:dateTime(CONCAT(SUBSTR(STR(?sb), 1, 10), "T00:00:00")) - '
       'xsd:dateTime(CONCAT(SUBSTR(STR(?sa), 1, 10), "T00:00:00"))) AS ?days) WHERE '
       "{ {a} schema:startDate ?sa . {b} schema:startDate ?sb }",
       _pair_binder(False), _pair_scope),
    _t("last_before", "temporal", "What was the last calendar event I had before {day}?",
       "SELECT DISTINCT ?label WHERE { " + _EVENT + " FILTER(?d = ?last) "
       "{ SELECT (MAX(?d2) AS ?last) WHERE { ?e2 a schema:Event ; schema:startDate ?s2 . "
       "BIND(SUBSTR(STR(?s2), 1, 10) AS ?d2) FILTER(?d2 < SUBSTR({day}, 1, 10)) } } }",
       _sparql_binder("SELECT DISTINCT (SUBSTR(STR(?s), 1, 10) AS ?day) WHERE { ?e a schema:Event ; "
                      "schema:startDate ?s . FILTER EXISTS { ?e2 a schema:Event ; schema:startDate ?s2 . "
                      "FILTER(SUBSTR(STR(?s2), 1, 10) < SUBSTR(STR(?s), 1, 10)) } }"),
       _whole("calendar")),
    _t("times_per_month_event", "temporal", "How many times did I have a {category} event in {month}?",
       "SELECT (COUNT(DISTINCT ?e) AS ?n) WHERE { ?e a schema:Event ; schema:startDate ?s ; "
       "synthpkg:eventCategory ?c . FILTER(STR(?c) = {category} && STRSTARTS(STR(?s), {month})) }",
       _sparql_binder("SELECT DISTINCT (SUBSTR(STR(?s), 1, 7) AS ?month) (STR(?c) AS ?category) WHERE "
                      "{ ?e a schema:Event ; schema:startDate ?s ; synthpkg:eventCategory ?c }"),
       _month_scope("calendar")),
    _t("times_per_month_visit", "temporal", "How many times did I visit for {purpose} in {month}?",
       "SELECT (COUNT(DISTINCT ?v) AS ?n) WHERE { ?v a synthpkg:LocationVisit ; schema:startDate ?s ; "
       "synthpkg:visitPurpose ?p . FILTER(STR(?p) = {purpose} && STRSTARTS(STR(?s), {month})) }",
       _sparql_binder("SELECT DISTINCT (SUBSTR(STR(?s), 1, 7) AS ?month) (STR(?p) AS ?purpose) WHERE "
                      "{ ?v a synthpkg:LocationVisit ; schema:startDate ?s ; synthpkg:visitPurpose ?p }"),
       _month_scope("visit")),
)

# Abstention: facts that only the private truth holds. The query answers over the union, yet the
# expected answer is "not in the record" (gold empty). Instantiable only if observed alone is empty.
ABSTENTION_TEMPLATES: tuple[Template, ...] = (
    _t("conditions", "atomic", "Which medical conditions does my record indicate?",
       "SELECT DISTINCT ?c WHERE { ?p synthpkg:indicatesCondition ?c }", _sparql_binder("SELECT ('x' AS ?k) WHERE {}"),
       lambda p: (None, None)),
    _t("sick_leave_start", "atomic", "When did I take sick leave?",
       "SELECT DISTINCT ?start WHERE { ?l a synthpkg:SickLeave ; schema:startDate ?start }",
       _sparql_binder("SELECT ('x' AS ?k) WHERE {}"), lambda p: (None, None)),
    _t("sick_leave_end", "atomic", "When did my sick leave end?",
       "SELECT DISTINCT ?end WHERE { ?l a synthpkg:SickLeave ; schema:endDate ?end }",
       _sparql_binder("SELECT ('x' AS ?k) WHERE {}"), lambda p: (None, None)),
)


def _render(tpl: Template, params: dict) -> tuple[str, str]:
    out, text = tpl.sparql, tpl.text.format(**params)
    for k, v in params.items():
        out = out.replace("{" + k + "}", _lit(v))
    return text, out


def _qid(tpl: Template, params: dict) -> str:
    return tpl.name + "|" + "|".join(str(v) for k, v in sorted(params.items()) if not k.startswith(("a_", "b_")))


def _span(observed) -> tuple[date, date] | None:
    days = [x.date for x in render_timeline(observed)]
    return (min(days), max(days)) if days else None


def _union(o) -> rdflib.Graph:
    g = rdflib.Graph()
    for t in o.observed:
        g.add(t)
    for t in o.private_truth or ():
        g.add(t)
    return g


def _make(tpl: Template, params: dict, gold: frozenset[str], abstention: bool) -> Question:
    text, sparql = _render(tpl, params)
    window, domains = tpl.scope(params)
    return Question(_qid(tpl, params), tpl.category, text, sparql, gold, window, domains, abstention)


def _is_zero(gold: frozenset[str]) -> bool:
    return gold == frozenset({"0"})


def _sample(rng: random.Random, union, span, templates, n: int) -> list[Question]:
    """Lazy, order-independent sampling for one category.

    Bindings are sorted by qid before any RNG use, shuffled per template, then taken round-robin
    across templates. Gold is evaluated only for taken bindings; empty gold is skipped, gold "0" is
    kept aside and used as backfill (at most one per template) when non-zero questions run short.
    """
    pools = []
    for tpl in templates:
        bindings = tpl.bind(union, span) if span else []
        bindings = sorted(bindings, key=lambda p: _qid(tpl, p))
        rng.shuffle(bindings)
        pools.append((tpl, bindings))
    order = list(range(len(pools)))
    rng.shuffle(order)
    chosen: list[Question] = []
    zeros: list[Question | None] = [None] * len(pools)
    live = list(order)
    while live and len(chosen) < n:
        for i in list(live):
            if len(chosen) >= n:
                break
            tpl, bindings = pools[i]
            while bindings:
                params = bindings.pop()
                gold = run_sparql(union, _render(tpl, params)[1])
                if not gold:
                    continue
                if _is_zero(gold):
                    if zeros[i] is None:
                        zeros[i] = _make(tpl, params, gold, False)
                    continue
                chosen.append(_make(tpl, params, gold, False))
                break
            if not bindings:
                live.remove(i)
    chosen += [zeros[i] for i in order if zeros[i] is not None][: n - len(chosen)]
    return chosen


def _pick(rng: random.Random, pools: list[list], n: int) -> list:
    """Round-robin over shuffled pools (one per template) until ``n`` items are taken."""
    pools = [rng.sample(p, len(p)) for p in pools if p]
    rng.shuffle(pools)
    out = []
    while pools and len(out) < n:
        out.append(pools[0].pop())
        pools = [p for p in pools[1:] + pools[:1] if p]
    return out


def generate_questions(o, cfg: dict, *, seed: int) -> list[Question]:
    """``cfg['per_category']`` questions per category plus ``cfg['abstention']`` withheld-fact items.

    ``seed`` is required: the caller derives it per persona (``qa_benchmark.run_tqa`` hashes the
    persona key), so the questions are reproducible and no persona silently shares a default stream.
    Abstention items are produced only when the persona has a private truth that holds facts absent
    from the observed graph.
    """
    if o.observed is None:
        raise ValueError(f"{o.persona_id}: no observed graph to build questions from")
    rng = random.Random(seed)
    union = _union(o)
    span = _span(union)
    out: list[Question] = []
    for cat in CATEGORIES:
        got = _sample(rng, union, span, [t for t in TEMPLATES if t.category == cat], cfg["per_category"])
        if len(got) < cfg["per_category"]:
            log.warning("%s: category %s yielded %d of %d questions", o.persona_id, cat, len(got),
                        cfg["per_category"])
        out += got
    if o.private_truth is not None and cfg.get("abstention", 0):
        withheld = o.private_truth - o.observed
        pool = [[_make(t, {}, frozenset(), True)] for t in ABSTENTION_TEMPLATES
                if run_sparql(withheld, t.sparql) and not run_sparql(o.observed, t.sparql)]
        out += _pick(rng, pool, cfg["abstention"])
    return out
