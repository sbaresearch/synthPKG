"""Sensors projection: SOSA observations for steps, heart rate, sleep, BP, weight."""
from __future__ import annotations

import datetime as _dt

from rdflib import Graph

from privpkg.generator.sensors import add_sensor_observations
from privpkg.namespaces import DATA, PRIVPKG

from .state import (BackgroundKnowledge, GeneratorState, ProjectionResult,
                    emit_derivation, pin_ambient_rng)


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    p = state.persona
    obs, priv, ann = Graph(), Graph(), Graph()
    flares = state.backbone.flare_dates
    add_sensor_observations(obs, p, state.narrative,
                            days=state.params["sensor_days"],
                            flare_dates=flares,
                            immobile_flare_dates=state.backbone.immobile_flare_dates,
                            rest_days=state.backbone.sensor_rest_days,
                            policy=state.backbone.policy)

    # Layer-2 derivation provenance (annotations only): observations whose
    # VALUES the flare regime determined derive from the withheld condition.
    # Under the backbone-severing ablation the flare set is the decoy draw,
    # so these edges legitimately differ between conditions (targeted
    # content, reported explicitly by the operator-invariance check).
    if flares:
        cond0 = DATA[f"{p.id}_condition_0"]
        for node, d in obs.subject_objects(PRIVPKG["resultDate"]):
            try:
                if _dt.date.fromisoformat(str(d)) in flares:
                    emit_derivation(ann, node, cond0, "sensors")
            except (ValueError, TypeError):
                pass
    return ProjectionResult(obs, priv, ann)
