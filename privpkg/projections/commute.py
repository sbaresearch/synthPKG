"""Commute projection: home/work/clinic locations, OSRM route, visits.

This is the paper's "commute" projection (Table 5); the underlying emitters
live in privpkg/generator/locations.py and lifestyle.py.
"""
from __future__ import annotations

from rdflib import Graph

from privpkg.generator.lifestyle import add_appointment_visits, add_commute_pattern, add_location_visits
from privpkg.generator.locations import add_locations

from .state import BackgroundKnowledge, GeneratorState, ProjectionResult, pin_ambient_rng


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    p = state.persona
    obs, priv, ann = Graph(), Graph(), Graph()
    add_locations(priv, p, state.narrative, include_private_home=True)
    add_locations(obs, p, state.narrative, include_private_home=False)
    blocked = list(state.backbone.blocked_ranges)
    flares = state.backbone.immobile_flare_dates or frozenset()
    add_location_visits(obs, p, state.narrative, blocked_ranges=blocked,
                        active_skip_dates=flares,
                        rest_days=state.backbone.visit_rest_days,
                        places=state.backbone.places,
                        policy=state.backbone.policy, priv=priv)
    add_appointment_visits(obs, p, state.backbone.appointments)
    meetings: dict = {}
    for start, end in state.backbone.in_person_meetings:
        meetings.setdefault(start.date(), []).append((start, end))
    add_commute_pattern(obs, p, state.narrative,
                        holidays=state.backbone.holidays,
                        blocked_ranges=blocked,
                        meetings=meetings,
                        active_skip_dates=flares)
    return ProjectionResult(obs, priv, ann)
