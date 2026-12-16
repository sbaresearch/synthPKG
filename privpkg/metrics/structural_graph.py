"""Graph-only twin of the structural-coherence metrics SC3-SC5.

Scores a generator's output from the graph and a locale code alone (no persona,
seed or generator internals), so external generators that ship only
``persona.nq`` are scored identically to SynthPKG. ``private_truth`` is accepted
for signature symmetry with ``compute_structural`` but is unused by SC3-SC5.

Metrics (date semantics as in structural.py: calendar day = first 10 chars of
the literal, inclusive ranges, no tolerance windows):
  SC3  applicable: each trip interval (needs >=1 recurring work meeting)
       forbidden:  a recurring work meeting dated inside the trip
  SC4  applicable: each trip interval (needs >=1 refill, or pharmacy tx fallback)
       forbidden:  a medication refill dated inside the trip
  SC5  applicable: weekday public holidays in [min(meeting), max(meeting)],
                   for every calendar year touched by that window
       forbidden:  a recurring work meeting on the holiday

Graph patterns read (all in the observed_pkg named graph):

| pattern | class / predicate | named graph |
|---|---|---|
| trip interval | ``?t a synthpkg:Trip ; time:hasBeginning/time:inXSDDateTimeStamp ?b ; time:hasEnd/time:inXSDDateTimeStamp ?e`` | observed_pkg |
| recurring work meeting | ``?e schema:attendee ?p ; synthpkg:eventCategory "work" ; synthpkg:isRecurring true ; schema:startDate ?dt`` | observed_pkg |
| medication refill | ``?p synthpkg:hasMedicationRefill ?r . ?r synthpkg:refillDate ?d`` | observed_pkg |
| pharmacy transaction (SC4 fallback) | ``?p synthpkg:hasTransaction ?t . ?t synthpkg:transactionCategory "pharmacy" ; schema:orderDate ?d`` | observed_pkg |
| holidays | not in graph; ``privpkg/config/locales/<cc>.yaml`` via ``get_locale(locale).get_holidays(year)`` | - |

Contract notes: ``synthpkg:hasTrip`` is not read. ``schema:attendee`` must be present
(any IRI) for the meeting query to match; ``hasMedicationRefill`` / ``hasTransaction``
subjects are likewise unconstrained. One persona per ``persona.nq`` is assumed: every
Trip, recurring work event and refill in observed_pkg is pooled regardless of owner.
``synthpkg:isRecurring`` must be an ``xsd:boolean`` literal (a plain string "true"
matches nothing and makes SC3/SC5 silently n/a).

Prefixes: privpkg <https://w3id.org/synthpkg/>, schema <https://schema.org/>,
time <http://www.w3.org/2006/time#>.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from rdflib import Dataset, Graph, URIRef

from privpkg.config.locale_config import get_locale

from .base import MetricResult
from .structural import (_BY_KEY, _Q_PHARMACY_TX, _Q_RECURRING_MEETINGS,
                         _Q_REFILLS, _date, _q, extract_travel_intervals)

_OBSERVED_IRI = URIRef("https://w3id.org/synthpkg/graph/observed_pkg")
_PRIVATE_IRI = URIRef("https://w3id.org/synthpkg/graph/private_truth")


def extract_meeting_dates(observed: Graph) -> list[date]:
    return [_date(r[0]) for r in _q(observed, _Q_RECURRING_MEETINGS)]


def extract_refill_dates(observed: Graph) -> list[date]:
    """Refill nodes; legacy pharmacy transactions only when there are none."""
    return ([_date(r[0]) for r in _q(observed, _Q_REFILLS)]
            or [_date(r[0]) for r in _q(observed, _Q_PHARMACY_TX)])


def holidays_for_window(locale: str, lo: date, hi: date) -> frozenset[date]:
    """Public holidays of ``locale`` within [lo, hi]; an unknown locale raises."""
    cfg = get_locale(locale)
    return frozenset(h for y in range(lo.year, hi.year + 1)
                     for h in cfg.get_holidays(y) if lo <= h <= hi)


def _travel_counts(travel, dates) -> tuple[int, int]:
    if not travel or not dates:
        return (0, 0)
    sat = sum(1 for s, e in travel if not any(s <= d <= e for d in dates))
    return (len(travel), sat)


def sc3_counts(travel, meeting_dates) -> tuple[int, int]:
    return _travel_counts(travel, meeting_dates)


def sc4_counts(travel, refill_dates) -> tuple[int, int]:
    return _travel_counts(travel, refill_dates)


def sc5_counts(meeting_dates, holidays) -> tuple[int, int]:
    if not meeting_dates or not holidays:
        return (0, 0)
    lo, hi = min(meeting_dates), max(meeting_dates)
    applic = [h for h in holidays if lo <= h <= hi and h.weekday() < 5]
    meeting_set = set(meeting_dates)
    return (len(applic), sum(1 for h in applic if h not in meeting_set))


def compute_structural_graph_only(observed: Graph, private_truth: Graph,
                                  locale: str) -> dict[str, MetricResult]:
    """SC3-SC5 from the graph and locale alone; ``private_truth`` is unused."""
    get_locale(locale)  # fail fast on an unknown locale, even without meetings
    travel = extract_travel_intervals(observed)
    meetings = extract_meeting_dates(observed)
    refills = extract_refill_dates(observed)
    holidays = (holidays_for_window(locale, min(meetings), max(meetings))
                if meetings else frozenset())
    counts = {
        "SC3_travel_calendar": sc3_counts(travel, meetings),
        "SC4_travel_refills": sc4_counts(travel, refills),
        "SC5_holiday_calendar": sc5_counts(meetings, holidays),
    }
    return {key: MetricResult.from_counts(_BY_KEY[key].id, app, sat)
            for key, (app, sat) in counts.items()}


def load_persona_nq(path: Path) -> tuple[Graph, Graph]:
    """Split a persona N-Quads file into (observed_pkg, private_truth) graphs."""
    ds = Dataset()
    ds.parse(data=Path(path).read_text(encoding="utf-8"), format="nquads")
    observed, private = Graph(), Graph()
    seen = set()
    for s, p, o, c in ds.quads((None, None, None, None)):
        iri = getattr(c, "identifier", c)
        seen.add(str(iri))
        if iri == _OBSERVED_IRI:
            observed.add((s, p, o))
        elif iri == _PRIVATE_IRI:
            private.add((s, p, o))
    if len(observed) == 0:
        raise ValueError(f"no triples under {_OBSERVED_IRI} in {path}; "
                         f"context IRIs found: {sorted(seen)}")
    return observed, private
