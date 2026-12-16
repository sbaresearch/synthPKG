"""Deterministic, non-LLM structural-coherence metrics (SC1-SC7).

Each metric is `fraction of applicable cases in which the cross-domain invariant
holds`, computed per persona from the observed graph + private_truth + the
deterministically-recomputed causal skeleton (flare days, travel ranges, holidays).
No LLM, no randomness. ``score`` is None for a metric when the persona has no
applicable cases (so runners can skip it).

Discriminators (skeleton-mediated, expected to drop under --no-skeleton):
  SC1 flare -> depressed sensor steps on flare days
  SC3 travel-block -> no recurring work meeting inside travel ranges
  SC4 travel-block -> medication refills avoid travel ranges
  SC5 holiday -> recurring work meetings avoid public holidays
Invariants (expected to hold regardless of ablation; reported honestly):
  SC2 active condition -> care signal exists (pharmacy tx and/or appointment)
  SC6 job-change life event -> salary amount shifts at the change date
  SC7 weekend salary -> deposits roll to a weekday (deterministic)
"""
from __future__ import annotations

import datetime as _dt

from rdflib import Namespace

from privpkg.generator.sensors import (compute_flare_dates,
                                        compute_immobilising_flare_dates)
from privpkg.generator.travel import get_travel_date_ranges

from .base import Metric, MetricResult

SOSA = Namespace("http://www.w3.org/ns/sosa/")
PRIVPKG = Namespace("https://w3id.org/synthpkg/")
SCHEMA = Namespace("https://schema.org/")

# Conditions whose flare lowers step count (universal step_fraction effect).
_FLARE_STEP_CONDITIONS = {"migraine", "anxiety", "depression", "insomnia",
                          "hypertension", "diabetes"}


def _q(g, sparql):
    # No except-to-empty: a failing metric query must raise, never score as
    # zero — silent zeros look like findings (see timeout_scope_audit.md).
    return list(g.query(sparql))


def _date(s):
    return _dt.date.fromisoformat(str(s)[:10])


# --- observed-graph extractors ----------------------------------------------

_Q_STEPS = """
PREFIX sosa: <http://www.w3.org/ns/sosa/>
PREFIX synthpkg: <https://w3id.org/synthpkg/>
SELECT ?ts ?v WHERE {
  ?o sosa:observedProperty synthpkg:steps ; sosa:hasSimpleResult ?v ; sosa:resultTime ?ts . }
"""

# Note: category/eventCategory literals are stored as xsd:string; rdflib SPARQL
# does not reliably match a plain "x" against "x"^^xsd:string, so we compare via
# STR() which is datatype-agnostic.
_Q_RECURRING_MEETINGS = """
PREFIX schema: <https://schema.org/>
PREFIX synthpkg: <https://w3id.org/synthpkg/>
SELECT ?dt WHERE {
  ?e schema:attendee ?p .
  ?e synthpkg:eventCategory ?cat ; synthpkg:isRecurring true ; schema:startDate ?dt .
  FILTER(STR(?cat) = "work") }
"""

_Q_PHARMACY_TX = """
PREFIX schema: <https://schema.org/>
PREFIX synthpkg: <https://w3id.org/synthpkg/>
SELECT ?d WHERE {
  ?p synthpkg:hasTransaction ?t .
  ?t synthpkg:transactionCategory ?cat ; schema:orderDate ?d .
  FILTER(STR(?cat) = "pharmacy") }
"""

# SC4's obligation is about medication REFILLS (Table 4: "medication refills
# shifted outside travel") — routine prescription pickups, which the finance
# projection deliberately shifts out of travel. Ordinary pharmacy-category
# purchases can legitimately happen while traveling (at the destination), so
# they are NOT part of the applicable predicate. The transaction query above
# remains the care-signal source for SC2 and the legacy fallback for archives
# that predate refill nodes.
_Q_REFILLS = """
PREFIX synthpkg: <https://w3id.org/synthpkg/>
SELECT ?d WHERE {
  ?p synthpkg:hasMedicationRefill ?r .
  ?r synthpkg:refillDate ?d . }
"""

_Q_APPOINTMENTS = """
PREFIX schema: <https://schema.org/>
SELECT ?dt WHERE { ?appt schema:medicalSpecialty ?s ; schema:startDate ?dt . }
"""

_Q_SALARY = """
PREFIX schema: <https://schema.org/>
PREFIX synthpkg: <https://w3id.org/synthpkg/>
SELECT ?d ?amt WHERE {
  ?p synthpkg:hasTransaction ?t .
  ?t synthpkg:transactionCategory ?cat ; schema:orderDate ?d ; schema:price ?amt .
  FILTER(STR(?cat) IN ("salary", "pension", "scholarship", "invoice_income")) }
"""

_Q_LIFE_EVENTS = """
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX llmp: <https://w3id.org/llm-persona#>
SELECT ?type ?d WHERE {
  ?p synthpkg:hasPrivateLifeEvent ?e .
  ?e synthpkg:lifeEventType ?type ; synthpkg:lifeEventDate ?d . }
"""

# Travel intervals via the OWL-Time structure the travel projection emits —
# SC3/SC4 read these instead of recomputing approximate ranges or comparing
# raw literals.
_Q_TRAVEL_INTERVALS = """
PREFIX time: <http://www.w3.org/2006/time#>
PREFIX synthpkg: <https://w3id.org/synthpkg/>
SELECT ?b ?e WHERE {
  ?t a synthpkg:Trip ;
     time:hasBeginning ?bi ;
     time:hasEnd ?ei .
  ?bi time:inXSDDateTimeStamp ?b .
  ?ei time:inXSDDateTimeStamp ?e . }
"""


def extract_travel_intervals(observed) -> list:
    """Sorted (start, end) date pairs from the graph's time:Interval trips."""
    return sorted((_date(b), _date(e))
                  for b, e in _q(observed, _Q_TRAVEL_INTERVALS))


STRUCTURAL_METRICS: list[Metric] = [
    Metric(
        id="SC1", key="SC1_flare_sensors",
        name="SC1 flare -> depressed steps",
        form="requires",
        applicability_query=_Q_STEPS + "# applicable: flare dates (recomputed from persona) with a step observation",
        predicate_query="# satisfied: steps on the flare date < 0.6 * median of non-flare steps",
        numerator="flare dates whose observed step count falls below 0.6x the non-flare median",
        denominator="flare dates inside the sensor window (persona has a step-affecting condition)",
        obligation="condition-specific sensor values change on flare dates",
        backbone_event_type="health_flare",
        participating_projections=("health", "sensors"),
    ),
    Metric(
        id="SC2", key="SC2_condition_care",
        name="SC2 condition -> care signal",
        form="requires",
        applicability_query=_Q_PHARMACY_TX + "# plus appointments query; applicable: each active health condition",
        predicate_query="# satisfied: persona has >=1 pharmacy transaction or medical appointment",
        numerator="active conditions accompanied by a care signal (pharmacy tx and/or appointment)",
        denominator="active health conditions of the persona",
        obligation="a care signal exists for the condition",
        backbone_event_type="health_condition",
        participating_projections=("health", "finance"),
    ),
    Metric(
        id="SC3", key="SC3_travel_calendar",
        name="SC3 travel-block -> no meeting inside",
        form="forbids",
        applicability_query=_Q_TRAVEL_INTERVALS + "# applicable: each time:Interval trip in the observed graph",
        predicate_query=_Q_RECURRING_MEETINGS + "# satisfied: the interval contains no recurring work-meeting date",
        numerator="travel ranges containing zero recurring office meetings",
        denominator="travel ranges (personas with recurring meetings)",
        obligation="no office meeting inside a travel interval",
        backbone_event_type="travel_interval",
        participating_projections=("travel", "calendar"),
    ),
    Metric(
        id="SC4", key="SC4_travel_refills",
        name="SC4 travel-block -> refills avoid travel",
        form="forbids",
        applicability_query=_Q_TRAVEL_INTERVALS + "# applicable: each time:Interval trip in the observed graph",
        predicate_query=_Q_REFILLS + "# satisfied: the interval contains no medication-refill date",
        numerator="travel ranges containing zero medication refills",
        denominator="travel ranges (personas with medication refills)",
        obligation="medication refills shifted outside travel",
        backbone_event_type="travel_interval",
        participating_projections=("travel", "finance"),
    ),
    Metric(
        id="SC5", key="SC5_holiday_calendar",
        name="SC5 holiday -> meetings avoid holidays",
        form="forbids",
        applicability_query=_Q_RECURRING_MEETINGS + "# applicable: weekday public holidays inside the observed meeting window",
        predicate_query="# satisfied: no recurring work meeting lands on the holiday",
        numerator="weekday holidays in the meeting window with no recurring meeting on them",
        denominator="weekday public holidays inside the observed meeting window",
        obligation="recurring office meetings avoid holidays",
        backbone_event_type="public_holiday",
        participating_projections=("calendar", "work"),
    ),
    Metric(
        id="SC6", key="SC6_lifeevent_salary",
        name="SC6 job-change -> salary shift",
        form="requires",
        applicability_query=_Q_LIFE_EVENTS + "# over private_truth; applicable: first job_change event, given >=2 salary deposits",
        predicate_query="# satisfied: mean salary before vs after the change date differs by > 1.0",
        numerator="job-change events where the post-change mean salary differs from the pre-change mean",
        denominator="job-change life events with salary deposits on both sides",
        obligation="employment state and salary change from one onset date",
        backbone_event_type="job_change",
        participating_projections=("private_truth", "work", "finance"),
    ),
    Metric(
        id="SC7", key="SC7_weekend_salary",
        name="SC7 weekend salary -> weekday roll",
        form="intra_domain",
        applicability_query=_Q_SALARY,
        predicate_query="# satisfied: the deposit date is a weekday (Mon-Fri)",
        numerator="salary deposits landing on a weekday",
        denominator="salary deposits",
        obligation="weekend salary dates roll to a business day",
        backbone_event_type="scheduled_pay_date",
        participating_projections=("finance",),
    ),
]

_BY_KEY = {m.key: m for m in STRUCTURAL_METRICS}


def _in_any_range(d, ranges):
    return any(s <= d <= e for s, e in ranges)


def compute_structural(observed, private_truth, persona) -> dict[str, MetricResult]:
    """Return {metric_key: MetricResult} for one persona/condition."""
    counts: dict[str, tuple[int, int]] = {}  # key -> (applicable_n, satisfied_n)

    # Recompute the deterministic skeleton from the persona. Travel ranges
    # come from the observed graph's OWL-Time interval structure (single
    # source of truth with the emitted trips); recomputation is only a
    # fallback for pre-OWL-Time archived datasets.
    flare_dates = compute_flare_dates(persona)
    immobile_dates = compute_immobilising_flare_dates(persona)
    travel = (extract_travel_intervals(observed)
              or get_travel_date_ranges(persona, _NarrShim(persona)))
    try:
        holidays = (persona.locale_config.get_holidays(
            persona.generation_config.timeline_anchor.year)
            if persona.locale_config else frozenset())
    except Exception:
        holidays = frozenset()

    # --- observed extractions ---
    steps_by_date = {}
    for ts, v in _q(observed, _Q_STEPS):
        try:
            steps_by_date[_date(ts)] = float(v)
        except (ValueError, TypeError):
            pass
    meeting_dates = [_date(r[0]) for r in _q(observed, _Q_RECURRING_MEETINGS)]
    pharmacy_dates = [_date(r[0]) for r in _q(observed, _Q_PHARMACY_TX)]
    # refill nodes proper; pharmacy transactions only as a legacy fallback
    refill_dates = ([_date(r[0]) for r in _q(observed, _Q_REFILLS)]
                    or pharmacy_dates)
    appt_dates = [_date(r[0]) for r in _q(observed, _Q_APPOINTMENTS)]
    salary = sorted((_date(d), float(a)) for d, a in _q(observed, _Q_SALARY))

    # ---- SC1 flare -> depressed steps ----
    primary = persona.health_profile
    counts["SC1_flare_sensors"] = (0, 0)
    if primary in _FLARE_STEP_CONDITIONS and steps_by_date:
        win_flares = [d for d in immobile_dates if d in steps_by_date]
        non_flare = [v for d, v in steps_by_date.items() if d not in flare_dates]
        if win_flares and non_flare:
            med = sorted(non_flare)[len(non_flare) // 2]
            thresh = 0.6 * med
            sat = sum(1 for d in win_flares if steps_by_date[d] < thresh)
            counts["SC1_flare_sensors"] = (len(win_flares), sat)

    # ---- SC2 active condition -> care signal ----
    conditions = list(persona.health_profiles or [])
    if conditions:
        has_care = (len(pharmacy_dates) > 0) or (len(appt_dates) > 0)
        # one applicable case per condition; care signal is persona-level, so all
        # conditions share the same satisfied flag (honest condition-driven invariant)
        counts["SC2_condition_care"] = (
            len(conditions), len(conditions) if has_care else 0)
    else:
        counts["SC2_condition_care"] = (0, 0)

    # Observed timeline span (for restricting applicable holidays).
    if meeting_dates:
        win_lo, win_hi = min(meeting_dates), max(meeting_dates)
    else:
        win_lo = win_hi = None
    meeting_set = set(meeting_dates)

    # ---- SC3 travel-block -> no recurring meeting inside (per travel range) ----
    # Applicable case = each travel range; satisfied if it contains no recurring
    # work meeting. (Spec framing: fraction of ranges with zero meetings inside.)
    if travel and meeting_dates:
        sat = sum(1 for s, e in travel
                  if not any(s <= m <= e for m in meeting_dates))
        counts["SC3_travel_calendar"] = (len(travel), sat)
    else:
        counts["SC3_travel_calendar"] = (0, 0)

    # ---- SC4 travel-block -> refills avoid travel (per travel range) ----
    if travel and refill_dates:
        sat = sum(1 for s, e in travel
                  if not any(s <= d <= e for d in refill_dates))
        counts["SC4_travel_refills"] = (len(travel), sat)
    else:
        counts["SC4_travel_refills"] = (0, 0)

    # ---- SC5 holiday -> recurring meetings avoid holidays (per weekday holiday) ----
    # Applicable case = each public holiday that is a weekday within the meeting
    # window (meetings only ever occur on weekdays); satisfied if no recurring
    # meeting lands on it.
    counts["SC5_holiday_calendar"] = (0, 0)
    if holidays and win_lo is not None:
        applic = [h for h in holidays if win_lo <= h <= win_hi and h.weekday() < 5]
        if applic:
            sat = sum(1 for h in applic if h not in meeting_set)
            counts["SC5_holiday_calendar"] = (len(applic), sat)

    # ---- SC6 job-change -> salary shift at change date ----
    life_events = [(str(t), _date(d)) for t, d in _q(private_truth, _Q_LIFE_EVENTS)]
    jc = [d for t, d in life_events if t == "job_change"]
    counts["SC6_lifeevent_salary"] = (0, 0)
    if jc and len(salary) >= 2:
        change = jc[0]
        before = [a for d, a in salary if d < change]
        after = [a for d, a in salary if d >= change]
        if before and after:
            # satisfied if the post-change salary amount differs (multiplier applied)
            shifted = abs(
                (sum(after) / len(after)) - (sum(before) / len(before))) > 1.0
            counts["SC6_lifeevent_salary"] = (1, 1 if shifted else 0)

    # ---- SC7 weekend salary -> rolled to weekday ----
    if salary:
        sat = sum(1 for d, _ in salary if d.weekday() < 5)
        counts["SC7_weekend_salary"] = (len(salary), sat)
    else:
        counts["SC7_weekend_salary"] = (0, 0)

    return {key: MetricResult.from_counts(_BY_KEY[key].id, app, sat)
            for key, (app, sat) in counts.items()}


class _NarrShim:
    """Minimal narrative stand-in so get_travel_date_ranges can recompute travel
    ranges from the persona alone (it reads narrative.travel_destinations). We use
    an empty destination list — travel *dates* depend only on persona seed/archetype
    and timeline, not on destination identities, so the ranges are reproduced."""
    def __init__(self, persona):
        self.travel_destinations = []


# Ordered metric keys + labels for tables.
METRIC_KEYS = [(m.key, m.name) for m in STRUCTURAL_METRICS]
