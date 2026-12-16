"""Contacts projection: FOAF persons and social layers from the registry."""
from __future__ import annotations

from rdflib import Graph

from privpkg.generator.contacts import add_contacts

from .state import BackgroundKnowledge, GeneratorState, ProjectionResult, pin_ambient_rng


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    obs, priv, ann = Graph(), Graph(), Graph()
    # add_contacts deterministically rebuilds the same registry recorded in
    # state.registry (same persona, narrative, timeline); its return value is
    # intentionally ignored here — projections consume the registry via state.
    add_contacts(obs, state.persona, state.narrative_for("contacts"),
                 timeline=state.backbone.timeline,
                 contact_attention=state.backbone.policy.contact_attention)
    return ProjectionResult(obs, priv, ann)
