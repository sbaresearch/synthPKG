"""T3 — every projection reads only the frozen state; composition is union.

Asserts the uniform ``project(state, kb)`` signature (no projection accepts a
Graph), that GeneratorState is immutable, and that running the projections in
shuffled orders yields an identical composed dataset across 20 shuffles.
"""
from __future__ import annotations

import dataclasses
import inspect
import random

import pytest
from rdflib import ConjunctiveGraph

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import NAMED_GRAPHS
from privpkg.projections import (
    PROJECTIONS,
    BackgroundKnowledge,
    build_generator_state,
    run_projections,
)


@pytest.fixture(scope="module")
def state_and_kb():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    nar = _build_narrative(p, None, None)
    state = build_generator_state(p, nar, sensor_days=7)
    kb = BackgroundKnowledge(locale_config=p.locale_config,
                             generation_config=p.generation_config)
    return state, kb


def test_every_projection_has_the_uniform_signature():
    for name, project in PROJECTIONS.items():
        params = list(inspect.signature(project).parameters)
        assert params == ["state", "kb"], f"{name}: {params}"
        for pname, param in inspect.signature(project).parameters.items():
            assert "Graph" not in str(param.annotation), \
                f"{name}.{pname} accepts a Graph"


def test_projection_count_covers_the_ten_domains_plus_core():
    assert set(PROJECTIONS) == {
        "core", "health", "calendar", "contacts", "work", "finance",
        "sensors", "travel", "commute", "communication", "lifestyle"}


def test_generator_state_is_immutable(state_and_kb):
    state, _ = state_and_kb
    with pytest.raises(dataclasses.FrozenInstanceError):
        state.seed = 1
    with pytest.raises(dataclasses.FrozenInstanceError):
        state.backbone.holidays = frozenset()
    assert isinstance(state.registry, tuple)
    assert isinstance(state.backbone.travel_blocks, tuple)
    with pytest.raises(TypeError):
        state.params["sensor_days"] = 99          # MappingProxyType
    if state.registry:
        with pytest.raises(TypeError):
            state.registry[0]["name"] = "Mallory"  # MappingProxyType


def _composed_signature(state, kb, order):
    cg = ConjunctiveGraph()
    run_projections(state, kb, cg, order=order)
    parts = []
    for name in ("observed_pkg", "private_truth", "benchmark_annotations"):
        g = cg.get_context(NAMED_GRAPHS[name])
        parts.append("\n".join(sorted(g.serialize(format="nt").splitlines())))
    return "\x00".join(parts)


def test_shuffled_projection_order_composes_identically(state_and_kb):
    state, kb = state_and_kb
    baseline = _composed_signature(state, kb, list(PROJECTIONS))
    rng = random.Random(7)
    names = list(PROJECTIONS)
    for i in range(20):
        rng.shuffle(names)
        assert _composed_signature(state, kb, names) == baseline, \
            f"shuffle {i} ({names}) changed the composed dataset"


def test_run_projections_requires_complete_order(state_and_kb):
    state, kb = state_and_kb
    with pytest.raises(AssertionError):
        run_projections(state, kb, ConjunctiveGraph(), order=["core", "health"])
