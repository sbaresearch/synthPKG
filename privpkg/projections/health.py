"""Health projection: FHIR conditions, medications, appointments, documents."""
from __future__ import annotations

import re

from rdflib import Graph, RDF

from privpkg.generator.places import clinic_iris, place_of_type
from privpkg.generator.health import add_observed_signals, add_private_truth, is_medical_appointment  # noqa: F401 (re-exported)
from privpkg.generator.realism import medication_owner
from privpkg.namespaces import DATA, SCHEMA

from .state import (BackgroundKnowledge, GeneratorState, ProjectionResult,
                    apply_identity_split, emit_derivation, pin_ambient_rng)


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    p = state.persona
    obs, priv, ann = Graph(), Graph(), Graph()
    add_private_truth(priv, p)
    add_observed_signals(obs, p, state.narrative,
                         blocked_ranges=list(state.backbone.travel_blocks),
                         clinic_iri=(_c.iri if (_c := place_of_type(state.backbone.places, "clinic")) else None),
                         policy=state.backbone.policy, priv=priv,
                         clinics=clinic_iris(state.backbone.places))

    # Layer-2 derivation provenance (annotations only): medications and
    # condition-specific appointments exist because of the withheld condition.
    owner = medication_owner(p.health_profiles, p.generation_config.health["conditions"],
                             p.generation_config.realism)
    for i in range(len(p.health_profiles)):
        cond = DATA[f"{p.id}_condition_{i}"]
        med = DATA[f"{p.id}_medication_{owner[i]}"]       # one drug may treat two conditions
        if (med, None, None) in obs:
            emit_derivation(ann, med, cond, "health")
    appt_re = re.compile(rf"{re.escape(str(DATA))}{re.escape(p.id)}_appt_(\d+)_")
    for appt in obs.subjects(RDF.type, SCHEMA["Event"]):
        if not is_medical_appointment(obs, appt):
            continue
        m = appt_re.match(str(appt))
        if m:
            emit_derivation(ann, appt,
                            DATA[f"{p.id}_condition_{m.group(1)}"], "health")
    if not state.params.get("identity", True):
        apply_identity_split(obs, ann, "health",
                             frozenset(c["uri"] for c in state.registry))
    return ProjectionResult(obs, priv, ann)
