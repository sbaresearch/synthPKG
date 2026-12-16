"""Finance projection: transactions, salary, loans, refills, merchants."""
from __future__ import annotations

import dataclasses
import datetime as _dt
import random
import re

from rdflib import Graph

from privpkg.generator.finance import (
    add_financial_liabilities, add_medication_refills, cap_merchant_purchases, add_payment_visits, add_place_purchases, add_salary_income,
    add_transactions, add_travel_bookings, add_weekend_transactions, onset_event_indices)
from privpkg.namespaces import DATA, PRIVPKG, SCHEMA

from privpkg.generator.finance import NEUTRAL_BUDGET as NEUTRAL
from .state import (BackgroundKnowledge, GeneratorState, ProjectionResult,
                    emit_derivation, pin_ambient_rng)

_SALARY_CATS = ("salary", "pension", "scholarship", "invoice_income")


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    p = state.persona
    nar_fin = state.narrative_for("finance")
    obs, priv, ann = Graph(), Graph(), Graph()
    # same slots (IRI, destination) as the travel projection; dates follow the
    # gated ranges so a severed backbone books against decoy dates
    gated = state.backbone.travel_blocks
    if len(gated) < len(state.backbone.trips):
        raise ValueError(
            f"backbone has {len(state.backbone.trips)} trip slots but only "
            f"{len(gated)} gated travel ranges")
    trips = tuple(dataclasses.replace(t, start=gated[t.index][0], end=gated[t.index][1])
                  for t in state.backbone.trips)
    budget = state.backbone.budget
    add_transactions(obs, p, nar_fin, places=state.backbone.places,
                     policy=state.backbone.policy, priv=priv, budget=budget or NEUTRAL)
    add_salary_income(obs, p, state.narrative, private_truth_graph=priv,
                      places=state.backbone.places, budget=budget or NEUTRAL)
    add_financial_liabilities(obs, priv, p, state.narrative,
                              rng=random.Random(p.seed + 480))
    add_medication_refills(obs, p, state.narrative,
                           blocked_ranges=list(state.backbone.travel_blocks),
                           places=state.backbone.places,
                           policy=state.backbone.policy, priv=priv)
    add_travel_bookings(
        obs, p, state.narrative, trips=trips,
        lead_days_factor=state.backbone.policy.decision.lead_days_factor)
    add_weekend_transactions(obs, p, nar_fin, places=state.backbone.places,
                             policy=state.backbone.policy, priv=priv, budget=budget or NEUTRAL)
    add_place_purchases(obs, p, nar_fin, places=state.backbone.places, budget=budget or NEUTRAL,
                        policy=state.backbone.policy)
    # no merchant above its yearly cap, whichever sources its purchases came from
    cap_merchant_purchases(obs, p, priv)
    # every in-person card payment is a visit to the shop that day
    add_payment_visits(obs, p, places=state.backbone.places, travel_blocks=state.backbone.travel_blocks)

    _add_derivations(ann, obs, state)
    return ProjectionResult(obs, priv, ann)


def _add_derivations(ann: Graph, obs: Graph, state: GeneratorState) -> None:
    """Layer-2 derivation provenance (annotations only).

    Refills exist because of the withheld condition; travel bookings exist
    because of the travel-interval event; post-job-change salary deposits are
    in their regime because of the withheld job-change life event.
    """
    p = state.persona
    person = DATA[p.id]

    onsets = onset_event_indices(p, state.narrative)
    refill_re = re.compile(
        rf"{re.escape(str(DATA))}{re.escape(p.id)}_refill_(\d+)_")
    for refill in set(obs.objects(person, PRIVPKG["hasMedicationRefill"])):
        m = refill_re.match(str(refill))
        if m:
            idx = int(m.group(1))
            if idx < len(p.health_profiles):
                source = DATA[f"{p.id}_condition_{idx}"]
            else:   # a condition that starts in the window exists as its life-event node
                source = DATA[f"{p.id}_life_event_{onsets[idx - len(p.health_profiles)]}"]
            emit_derivation(ann, refill, source, "finance")

    booking_re = re.compile(
        rf"{re.escape(str(DATA))}{re.escape(p.id)}_booking_(?:transport|hotel)_(\d+)")
    for booking in set(obs.subjects()):
        m = booking_re.match(str(booking))
        if m:
            trip = DATA[f"{p.id}_trip_{m.group(1)}"]
            emit_derivation(ann, booking, trip, "finance")

    # Salary regime after the job change derives from the life-event node.
    gc = p.generation_config
    start_date = gc.timeline_anchor + _dt.timedelta(days=p.appt_offset_days)
    for i, ev in enumerate(getattr(state.narrative, "life_events", None) or []):
        if ev.get("type") != "job_change":
            continue
        change = start_date + _dt.timedelta(days=ev.get("date_offset_days", 0))
        life_event = DATA[f"{p.id}_life_event_{i}"]
        for tx, cat in obs.subject_objects(PRIVPKG["transactionCategory"]):
            if str(cat) not in _SALARY_CATS:
                continue
            for d in obs.objects(tx, SCHEMA["orderDate"]):
                try:
                    if _dt.date.fromisoformat(str(d)[:10]) >= change:
                        emit_derivation(ann, tx, life_event, "finance")
                except (ValueError, TypeError):
                    pass
        break
