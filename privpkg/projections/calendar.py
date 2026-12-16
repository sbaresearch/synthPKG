"""Calendar projection: schema.org events and recurring meetings."""
from __future__ import annotations

from rdflib import Graph

from privpkg.generator.calendar import add_work_calendar

from .state import (BackgroundKnowledge, GeneratorState, ProjectionResult,
                    apply_identity_split, pin_ambient_rng)


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    obs, priv, ann = Graph(), Graph(), Graph()
    add_work_calendar(obs, state.persona, state.narrative_for("calendar"),
                      holidays=state.backbone.holidays,
                      blocked_ranges=list(state.backbone.blocked_ranges),
                      contact_registry=list(state.registry_for_calendar),
                      ann_graph=ann,
                      project_uri=state.params["shared_project_uri"],
                      project_name=state.params["shared_project_name"],
                      busy=state.backbone.appointment_intervals,
                      places=state.backbone.places,
                      policy=state.backbone.policy, priv=priv)
    if not state.params.get("identity", True):
        apply_identity_split(obs, ann, "calendar",
                             frozenset(c["uri"] for c in state.registry))
    return ProjectionResult(obs, priv, ann)
