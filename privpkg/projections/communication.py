"""Communication projection: email threads and call records.

The anchor events (appointments, work meetings, refills) that emails
reference are read from ``state.backbone`` — materialized before any
projection ran — never from another projection's graph.
"""
from __future__ import annotations

from rdflib import Graph

from privpkg.generator.communication import (add_call_log, add_email_threads, call_total,
                                             channel_transfer, email_thread_total)

from .state import (BackgroundKnowledge, GeneratorState, ProjectionResult,
                    apply_identity_split, pin_ambient_rng)


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    p = state.persona
    nar_com = state.narrative_for("communication")
    registry = list(state.registry_for_communication)
    obs, priv, ann = Graph(), Graph(), Graph()
    policy = state.backbone.policy
    # The channel mix moves k records from email to calls; the sum is preserved.
    k = channel_transfer(email_thread_total(p, nar_com), call_total(p, nar_com),
                         policy.channel_mix)
    add_email_threads(obs, p, nar_com,
                      contact_registry=registry,
                      blocked_ranges=list(state.backbone.blocked_ranges),
                      holidays=state.backbone.holidays,
                      ann_graph=ann,
                      project_uri=state.params["shared_project_uri"],
                      project_name=state.params["shared_project_name"],
                      placed_events=([dict(a) for a in state.backbone.appointments],
                                     [dict(m) for m in state.backbone.work_meetings],
                                     [dict(r) for r in state.backbone.refills]),
                      n_total_delta=-k, policy=policy, priv=priv,
                      records=state.backbone.email_records, places=state.backbone.places)
    add_call_log(obs, p, nar_com, contact_registry=registry,
                 n_calls_delta=k, policy=policy, priv=priv)
    if not state.params.get("identity", True):
        apply_identity_split(obs, ann, "communication",
                             frozenset(c["uri"] for c in state.registry))
    return ProjectionResult(obs, priv, ann)
