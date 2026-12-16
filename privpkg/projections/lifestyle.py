"""Lifestyle projection: POI visits, orders, utilities, affiliations, birthdays."""
from __future__ import annotations

from rdflib import Graph

from privpkg.generator.llmp_persona import add_dietary_preference
from privpkg.generator.lifestyle import (
    add_birthdays, add_entertainment_preferences, add_identity_documents,
    add_online_orders, add_utility_bills)

from .state import (BackgroundKnowledge, GeneratorState, ProjectionResult,
                    apply_identity_split, pin_ambient_rng)


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    p = state.persona
    obs, priv, ann = Graph(), Graph(), Graph()
    add_identity_documents(priv, p)
    add_online_orders(obs, p, state.narrative, policy=state.backbone.policy, priv=priv,
                      budget=state.backbone.budget)
    add_utility_bills(obs, p, state.narrative)
    add_entertainment_preferences(obs, p, state.narrative)
    add_dietary_preference(priv, p)
    add_birthdays(obs, p, state.narrative, ann_graph=ann, registry=state.registry)
    if not state.params.get("identity", True):
        apply_identity_split(obs, ann, "lifestyle",
                             frozenset(c["uri"] for c in state.registry))
    return ProjectionResult(obs, priv, ann)
