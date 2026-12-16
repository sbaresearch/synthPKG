"""Travel projection: trips and their purposes."""
from __future__ import annotations

from rdflib import Graph

from privpkg.generator.travel import add_travel
from privpkg.namespaces import DATA

from .state import (BackgroundKnowledge, GeneratorState, ProjectionResult,
                    emit_derivation, pin_ambient_rng, travel_purpose_weights)


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    p = state.persona
    obs, priv, ann = Graph(), Graph(), Graph()
    # Trips are emitted at exactly the (ungated) backbone ranges, so the
    # OWL-Time intervals in the graph ARE the ranges the calendar blocks and
    # the SC3/SC4 metrics read. The skeleton ablation withholds these dates
    # from OTHER domains; the trips themselves always exist.
    add_travel(obs, p, state.narrative,
               travel_ranges=list(state.backbone.travel_blocks_raw),
               purpose_weights=travel_purpose_weights(p, state.backbone.policy))

    # Layer-2 derivation provenance (annotations only): the calendar block of
    # each trip exists and is timed because of the travel-interval event.
    prefix = str(DATA)
    for cal in set(obs.subjects()):
        s = str(cal)
        if s.startswith(prefix) and s.endswith("_cal"):
            trip = DATA[s[len(prefix):-len("_cal")]]
            if (trip, None, None) in obs:
                emit_derivation(ann, cal, trip, "travel")
    return ProjectionResult(obs, priv, ann)
