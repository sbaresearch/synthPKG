"""Tests for the --no-coherence ablation mode (Experiment A).

Verifies the ablation is deterministic, changes the observed graph, preserves
RDF validity (SHACL), and reduces cross-domain entity coherence.
"""
from __future__ import annotations

import pytest
from rdflib import ConjunctiveGraph

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import NAMED_GRAPHS


def _persona():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    return fac.generate_batch(1)[0]


def _observed(persona, coherence: bool):
    nar = _build_narrative(persona, None, None)  # rule-based fallback
    cg = ConjunctiveGraph()
    generate_persona(persona, cg, nar, sensor_days=10, coherence=coherence)
    return cg.get_context(NAMED_GRAPHS["observed_pkg"])


def _ttl(graph) -> str:
    return graph.serialize(format="nt")


def test_ablation_is_deterministic():
    """Same persona + coherence=False twice yields identical observed triples."""
    p = _persona()
    a = _observed(p, coherence=False)
    b = _observed(p, coherence=False)
    assert sorted(_ttl(a).splitlines()) == sorted(_ttl(b).splitlines())


def test_coherent_is_deterministic():
    p = _persona()
    a = _observed(p, coherence=True)
    b = _observed(p, coherence=True)
    assert sorted(_ttl(a).splitlines()) == sorted(_ttl(b).splitlines())


def test_ablation_changes_output():
    """Coherent and ablated graphs must differ (coherence actually does something)."""
    p = _persona()
    coh = _observed(p, coherence=True)
    abl = _observed(p, coherence=False)
    assert len(coh) > 0 and len(abl) > 0
    assert sorted(_ttl(coh).splitlines()) != sorted(_ttl(abl).splitlines())


def test_ablation_reduces_email_contact_coherence():
    """Ablation should not increase email-subject contact mentions; across a few
    personas the coherent mean should exceed the ablated mean."""
    from privpkg.metrics import compute_lexical
    fac = PersonaFactory(seed=7, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    personas = fac.generate_batch(4)
    coh_vals, abl_vals = [], []
    for p in personas:
        coh_vals.append(compute_lexical(_observed(p, True))["email_contact_mention_rate"].score)
        abl_vals.append(compute_lexical(_observed(p, False))["email_contact_mention_rate"].score)
    assert sum(coh_vals) / len(coh_vals) >= sum(abl_vals) / len(abl_vals)


def test_ablated_graph_is_shacl_valid():
    """coherence-off must still be valid RDF, just incoherent."""
    shacl = pytest.importorskip("pyshacl")  # noqa: F841
    from experiments.lib.shacl import shacl_violations
    p = _persona()
    assert shacl_violations(_observed(p, coherence=False)) == 0
    assert shacl_violations(_observed(p, coherence=True)) == 0
