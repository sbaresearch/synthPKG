"""Vocabulary-specific domain projections over a frozen generator state.

Every projection shares the signature

    def project(state: GeneratorState, kb: BackgroundKnowledge)
            -> ProjectionResult  # (observed, private, annotations)

reads only the frozen state (never another projection's graphs), and emits
fresh graphs. Composition is graph union, so projection order cannot change
the composed dataset — tests/test_projection_isolation.py shuffles the order
and asserts isomorphic output.

The ten domain projections are health, calendar, contacts, work, finance,
sensors, travel, commute, communication, and lifestyle (the paper's Table 5;
"commute" is implemented by generator/locations.py + lifestyle.py). ``core``
carries the persona-level scaffolding (base person, life timeline, private
ground truth, QA annotations) shared by all domains.

Deviation from the two-graph signature in the work order: projections emit a
third graph (benchmark annotations) because gold Mention annotations are
per-projection outputs in this generator.
"""
from __future__ import annotations

from rdflib import ConjunctiveGraph, Graph

from privpkg.namespaces import NAMED_GRAPHS
from privpkg.provenance import record

from . import (calendar, communication, commute, contacts, core, finance,
               health, lifestyle, sensors, travel, work)
from .state import (Backbone, BackgroundKnowledge, GeneratorState,
                    ProjectionResult, build_generator_state)

#: Canonical order (cosmetic only — composition is order-independent).
PROJECTIONS = {
    "core":          core.project,
    "health":        health.project,
    "contacts":      contacts.project,
    "calendar":      calendar.project,
    "work":          work.project,
    "finance":       finance.project,
    "sensors":       sensors.project,
    "travel":        travel.project,
    "commute":       commute.project,
    "communication": communication.project,
    "lifestyle":     lifestyle.project,
}


def run_projections(state: GeneratorState, kb: BackgroundKnowledge,
                    cg: ConjunctiveGraph, order: list[str] | None = None,
                    provenance: Graph | None = None) -> None:
    """Run every projection and union the results into cg's named graphs.

    When *provenance* is given, each projection's subjects and predicates are
    tagged with its name (see privpkg.provenance); the named graphs are not
    affected.
    """
    names = list(order) if order is not None else list(PROJECTIONS)
    assert set(names) == set(PROJECTIONS), \
        f"order must cover all projections, missing {set(PROJECTIONS) - set(names)}"
    op = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    pt = cg.get_context(NAMED_GRAPHS["private_truth"])
    ba = cg.get_context(NAMED_GRAPHS["benchmark_annotations"])
    for name in names:
        res = PROJECTIONS[name](state, kb)
        op += res.observed
        pt += res.private
        ba += res.annotations
        if provenance is not None:
            record(provenance, name, res.observed, res.private)


__all__ = [
    "Backbone", "BackgroundKnowledge", "GeneratorState", "PROJECTIONS",
    "ProjectionResult", "build_generator_state", "run_projections",
]
