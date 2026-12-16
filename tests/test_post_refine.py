"""T5 — post-refinement validation stage (SHACL + privacy + forbidding SCs)."""
from __future__ import annotations

import dataclasses
import json

import pytest
from rdflib import ConjunctiveGraph, Literal, Namespace, URIRef

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.eval.post_refine import (
    MODES,
    PRIVATE_ONLY_PREDICATES,
    ModeValidation,
    privacy_violation_counts,
    update_validation_manifest,
    validate_mode,
    write_costs_csv,
)
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.metrics import MetricResult
from privpkg.namespaces import LLMP, NAMED_GRAPHS

SCHEMA = Namespace("https://schema.org/")


@pytest.fixture(scope="module")
def personas():
    gc = dataclasses.replace(
        DEFAULT_GEN_CONFIG,
        timeline=dict(DEFAULT_GEN_CONFIG.timeline, window_days=365))
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=gc)
    ps = fac.generate_batch(2)
    for i, p in enumerate(ps, 1):
        p.id = f"at_{i:03d}"
    return ps


@pytest.fixture(scope="module")
def observed_graph(personas):
    cg = ConjunctiveGraph()
    generate_persona(personas[0], cg, _build_narrative(personas[0], None, None),
                     sensor_days=10)
    return cg.get_context(NAMED_GRAPHS["observed_pkg"])


def test_generated_observed_graph_has_zero_privacy_violations(observed_graph):
    counts = privacy_violation_counts(observed_graph)
    assert set(counts) == {"home_street_address", "unmarked_sensitive",
                           "private_predicate_in_observed"}
    assert all(v == 0 for v in counts.values()), counts


def test_privacy_check_detects_injected_leaks(observed_graph):
    g = observed_graph
    person = URIRef("https://w3id.org/synthpkg/data/AT_student/leak_probe")
    home = URIRef("https://w3id.org/synthpkg/data/AT_student/leak_probe_home")
    g.add((person, LLMP["hasHomeLocation"], home))
    g.add((home, SCHEMA["streetAddress"], Literal("Floragasse 7")))
    g.add((person, PRIVATE_ONLY_PREDICATES[0], Literal("x")))
    try:
        counts = privacy_violation_counts(g)
        assert counts["home_street_address"] == 1
        assert counts["private_predicate_in_observed"] == 1
    finally:
        g.remove((person, None, None))
        g.remove((home, None, None))


def test_validate_mode_rule_pools_forbidding_constraints(personas):
    v = validate_mode(personas, "rule", sensor_days=10, do_shacl=False)
    assert isinstance(v, ModeValidation)
    assert v.mode == "rule" and v.n_personas == 2
    assert set(v.forbidding) == {"SC3", "SC4", "SC5"}
    for r in v.forbidding.values():
        assert isinstance(r, MetricResult)
        assert 0 <= r.satisfied_n <= r.applicable_n
    assert v.privacy_violations == 0


def test_validate_mode_rejects_unknown_mode(personas):
    with pytest.raises(ValueError):
        validate_mode(personas, "turbo")


def test_scgr_mode_runs_offline_without_raising(personas, tmp_path):
    # Empty cache dir + no API key: generate_refinement falls back to the
    # deterministic rule-based gap-fill patches, so the loop still applies
    # patch categories offline. The stage must complete, pool SC3-SC5, and
    # attribute any refinement-introduced violation in notes - never raise.
    v = validate_mode(personas[:1], "scgr", sensor_days=10, do_shacl=False,
                      refine_rounds=1, llm_cache_dir=tmp_path,
                      refine_cache_dir=tmp_path)
    assert v.mode == "scgr"
    assert set(v.forbidding) == {"SC3", "SC4", "SC5"}
    for note in v.notes:  # notes, if any, must carry category attribution
        assert "patch categories" in note or "no patches applied" in note


def test_manifest_and_costs_csv_cover_all_modes(tmp_path, personas):
    manifest_path = tmp_path / "validation_manifest.json"
    v = validate_mode(personas, "rule", sensor_days=10, do_shacl=False)
    manifest = update_validation_manifest(v, manifest_path)
    # merge a second mode into the same manifest
    v2 = dataclasses.replace(v, mode="oneshot")
    manifest = update_validation_manifest(v2, manifest_path)
    on_disk = json.loads(manifest_path.read_text())
    assert set(on_disk["validation"]) == {"rule", "oneshot"}
    assert on_disk["validation"]["rule"]["sc3"]["applicable_n"] >= 0

    csv_path = tmp_path / "validation_costs.csv"
    write_costs_csv(manifest, csv_path)
    text = csv_path.read_text()
    header = text.splitlines()[0].split(",")
    assert "sc3" in header and "sc3_applicable_n" in header
    assert text.count("\n") == 3  # header + two mode rows


def test_modes_constant():
    assert MODES == ("rule", "oneshot", "scgr")
