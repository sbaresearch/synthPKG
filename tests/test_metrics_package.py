"""Tests for the unified metrics package (privpkg.metrics).

Covers the registry (ids, forms, keys), the MetricResult count semantics
(score == satisfied_n / applicable_n, None on empty applicable sets), and the
``python -m privpkg.metrics list`` CLI.
"""
from __future__ import annotations

import subprocess
import sys

import pytest
from rdflib import ConjunctiveGraph, Graph

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.metrics import (
    ALL_METRICS, LEXICAL_METRICS, STRUCTURAL_METRICS,
    MetricResult, by_form, compute_lexical, compute_structural, forbidding, get,
)
from privpkg.namespaces import NAMED_GRAPHS


# --- registry ----------------------------------------------------------------

def test_registry_has_all_seventeen_metrics():
    from privpkg.metrics import REFERENTIAL_METRICS
    assert [m.id for m in STRUCTURAL_METRICS] == [f"SC{i}" for i in range(1, 8)]
    assert [m.id for m in LEXICAL_METRICS] == [f"LC{i}" for i in range(1, 8)]
    assert [m.id for m in REFERENTIAL_METRICS] == ["RC1", "RC2", "RC3"]
    assert len({m.id for m in ALL_METRICS}) == 17
    assert len({m.key for m in ALL_METRICS}) == 17


def test_every_metric_is_fully_described():
    for m in ALL_METRICS:
        assert m.form in ("requires", "forbids", "intra_domain", "lexical",
                          "referential"), m.id
        for field in ("name", "applicability_query", "predicate_query",
                      "numerator", "denominator"):
            assert getattr(m, field).strip(), f"{m.id}.{field} is empty"


def test_lookup_and_form_filter():
    assert get("SC3").key == "SC3_travel_calendar"
    assert get("LC4").key == "meeting_specificity_rate"
    assert all(m.form == "lexical" for m in by_form("lexical"))
    assert len(by_form("lexical")) == 7


# --- constraint registry (work-order / paper Table 4) ---------------------------

# id -> (form, obligation): the authoritative table for the seven cross-domain
# constraints. SC1 is the sensor-response obligation and SC2 the care-signal
# obligation (an earlier draft had them reversed).
_CONSTRAINT_TABLE = {
    "SC1": ("requires", "condition-specific sensor values change on flare dates"),
    "SC2": ("requires", "a care signal exists for the condition"),
    "SC3": ("forbids", "no office meeting inside a travel interval"),
    "SC4": ("forbids", "medication refills shifted outside travel"),
    "SC5": ("forbids", "recurring office meetings avoid holidays"),
    "SC6": ("requires", "employment state and salary change from one onset date"),
    "SC7": ("intra_domain", "weekend salary dates roll to a business day"),
}


def test_structural_registry_matches_constraint_table():
    assert {m.id for m in STRUCTURAL_METRICS} == set(_CONSTRAINT_TABLE)
    for m in STRUCTURAL_METRICS:
        form, obligation = _CONSTRAINT_TABLE[m.id]
        assert m.form == form, m.id
        assert m.obligation == obligation, m.id
        assert m.backbone_event_type, m.id
        assert m.participating_projections, m.id


def test_sc1_sc2_are_not_swapped():
    """SC1 measures the sensor response to flares; SC2 the existence of care."""
    assert get("SC1").key == "SC1_flare_sensors"
    assert "sensors" in get("SC1").participating_projections
    assert get("SC2").key == "SC2_condition_care"
    assert "care signal" in get("SC2").obligation


def test_forbidding_returns_exactly_sc3_sc4_sc5():
    assert [m.id for m in forbidding()] == ["SC3", "SC4", "SC5"]


def test_cli_form_filter_lists_exactly_the_forbidding_constraints():
    proc = subprocess.run(
        [sys.executable, "-m", "privpkg.metrics", "list", "--form", "forbids"],
        capture_output=True, text=True, check=True)
    listed = [line.split()[0] for line in proc.stdout.splitlines()
              if line and not line.startswith(" ")]
    assert listed == ["SC3", "SC4", "SC5"]


# --- MetricResult semantics ----------------------------------------------------

def test_from_counts_empty_applicable_set_gives_none_score():
    r = MetricResult.from_counts("SC3", 0, 0)
    assert r.score is None and r.applicable_n == 0 and r.satisfied_n == 0


def test_from_counts_score_is_fraction():
    r = MetricResult.from_counts("SC3", 4, 3)
    assert r.score == pytest.approx(0.75)
    assert MetricResult.from_counts("LC4", 3, 1, ndigits=3).score == 0.333


def test_lexical_on_empty_graph_is_not_applicable_everywhere():
    out = compute_lexical(Graph())
    assert out["n_contacts"] == 0 and out["n_meetings"] == 0
    for m in LEXICAL_METRICS:
        res = out[m.key]
        assert res.applicable_n == 0
        assert res.score is None, f"{m.id}: empty applicable set must be n/a, not 0.0"


# --- consistency on one generated persona --------------------------------------

@pytest.fixture(scope="module")
def one_persona_graphs():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    nar = _build_narrative(p, None, None)
    cg = ConjunctiveGraph()
    generate_persona(p, cg, nar, sensor_days=30)
    return (p,
            cg.get_context(NAMED_GRAPHS["observed_pkg"]),
            cg.get_context(NAMED_GRAPHS["private_truth"]))


def test_structural_results_are_consistent(one_persona_graphs):
    p, obs, priv = one_persona_graphs
    out = compute_structural(obs, priv, p)
    assert set(out) == {m.key for m in STRUCTURAL_METRICS}
    for m in STRUCTURAL_METRICS:
        r = out[m.key]
        assert r.metric_id == m.id
        assert 0 <= r.satisfied_n <= r.applicable_n
        if r.applicable_n == 0:
            assert r.score is None
        else:
            assert r.score == pytest.approx(r.satisfied_n / r.applicable_n)
            assert 0.0 <= r.score <= 1.0


def test_lexical_results_are_consistent(one_persona_graphs):
    _, obs, _ = one_persona_graphs
    out = compute_lexical(obs)
    for m in LEXICAL_METRICS:
        r = out[m.key]
        assert r.metric_id == m.id
        assert 0 <= r.satisfied_n <= r.applicable_n
        if r.applicable_n == 0:
            assert r.score is None
        else:
            assert r.score == pytest.approx(r.satisfied_n / r.applicable_n, abs=5e-4)


def test_lexical_counts_match_applicability(one_persona_graphs):
    """The raw n_* counts must equal the applicable_n of the metrics they feed."""
    _, obs, _ = one_persona_graphs
    out = compute_lexical(obs)
    assert out["n_contacts"] == out["contact_cross_domain_rate"].applicable_n
    assert out["n_meetings"] == out["meeting_specificity_rate"].applicable_n
    assert out["n_emails"] == out["email_contact_mention_rate"].applicable_n
    assert out["n_merchants"] == out["merchant_specificity_rate"].applicable_n


# --- CLI -----------------------------------------------------------------------

def test_module_cli_lists_every_metric():
    proc = subprocess.run(
        [sys.executable, "-m", "privpkg.metrics", "list"],
        capture_output=True, text=True, check=True)
    for m in ALL_METRICS:
        assert m.id in proc.stdout
        assert m.numerator in proc.stdout
        assert m.denominator in proc.stdout
