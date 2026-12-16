"""T8 — compositional violation operators are volume/signature invariant.

Definition 4(ii): the ablated counterpart preserves triple count and the
class/property signature outside the targeted content. The targeted content
is the *sharing* of dates (nu_B) or of entity names (nu_R) — never the
volume of records. Concretely this test asserts, per named graph:

  - class and property signatures: strictly identical;
  - private_truth triple count excluding synthpkg:motivatedBy edges: strictly
    identical (the skeleton shifts which events survive overlap checks, so
    motivation edges follow the severed backbone and are targeted content);
  - benchmark_annotations excluding gold synthpkg:Mention nodes and the
    behaviour-domain questions (they follow motivatedBy edges): strictly
    identical (Mentions record registry-name recurrence — exactly the
    mechanism nu_R severs — so their count is targeted content);
  - observed triple count: within 2% (residual drift from per-thread RNG
    stream divergence in the communication fill loop and the calendar; the
    pre-fix drift was up to 19%. The absolute drift is unchanged since task 28f,
    whose frequency-based purchases made the observed graph about 10% smaller,
    so the same ~500 triples weigh more than the former 0.75% bound. Driving this to exactly zero needs per-item derived RNG
    streams — recorded in the CSV, not hidden by the tolerance).

All raw deltas land in results/paper/operator_invariance.csv.
"""
from __future__ import annotations

import csv
import dataclasses
from pathlib import Path

import pytest
from rdflib import RDF, XSD, ConjunctiveGraph, Literal

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG, PROV

from .conftest import results_csv

_GRAPHS = ("observed_pkg", "private_truth", "benchmark_annotations")
_CSV = results_csv("operator_invariance.csv")
_ROWS: list[dict] = []
# 1.5 %: a sick leave moved into an active phase of its condition (task 28h) can fall on the
# year-end holidays while its decoy blocks working days (AT persona_003: 1.3 %). 2.0 % since task 28e:
# the work mail cap shrank the observed graph (fewer email threads), so the same absolute drift
# (persona_002: 338 triples) weighs more.
_OBSERVED_TOLERANCE = 0.02

_PROV_NS = str(PROV)
_PROV_ATTRS = frozenset(PRIVPKG[a] for a in (
    "sourceProjection", "generatorVersion", "generationSeed", "configHash",
    "narrativeMode", "ablationFlag"))


def _mention_triple_count(g) -> int:
    n = 0
    for m in g.subjects(RDF.type, PRIVPKG["Mention"]):
        n += sum(1 for _ in g.triples((m, None, None)))
    return n


def _behaviour_question_triple_count(g) -> int:
    """Behaviour questions follow the motivation edges, so they are targeted content."""
    n = 0
    for q in g.subjects(PRIVPKG["domain"], Literal("behaviour", datatype=XSD.string)):
        n += sum(1 for _ in g.triples((q, None, None)))
    return n


def _motivation_triple_count(g) -> int:
    return sum(1 for _ in g.triples((None, PRIVPKG["motivatedBy"], None)))


def _provenance_triple_count(g) -> int:
    """Two-layer PROV-O triples: TARGETED content under both operators.

    Layer 1 records the ablation flag by design (that is why it lives in the
    annotations graph and nowhere else), and Layer-2 derivation edges follow
    the severed backbone events (decoy flares under nu_B), so provenance
    triples legitimately differ between conditions. They are counted and
    reported EXPLICITLY rather than silently loosening the invariance
    assertion.
    """
    return sum(1 for _s, p, _o in g
               if str(p).startswith(_PROV_NS) or p in _PROV_ATTRS)


def _profile(cg: ConjunctiveGraph) -> dict:
    out = {}
    for name in _GRAPHS:
        g = cg.get_context(NAMED_GRAPHS[name])
        prov_n = _provenance_triple_count(g)
        out[name] = {
            "triples": len(g),
            "provenance_triples": prov_n,
            "non_targeted_triples": (len(g) - _mention_triple_count(g) - prov_n
                                     - _behaviour_question_triple_count(g)),
            "triples_wo_motivation": len(g) - _motivation_triple_count(g),
            "classes": frozenset(o for o in g.objects(None, RDF.type)),
            "properties": frozenset(g.predicates()),
        }
    return out


@pytest.fixture(scope="module")
def profiles():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    personas = fac.generate_batch(3)
    out = {}
    for p in personas:
        nar = _build_narrative(p, None, None)
        per_cond = {}
        for cond, kw in (("normal", {}),
                         ("no-skeleton", {"skeleton": False}),
                         ("no-coherence", {"coherence": False}),
                         ("no-identity", {"identity": False})):
            cg = ConjunctiveGraph()
            generate_persona(p, cg, nar, sensor_days=15, **kw)
            per_cond[cond] = _profile(cg)
        out[p.id] = per_cond
    return out


@pytest.fixture(scope="session", autouse=True)
def _write_csv():
    yield
    if _ROWS:
        _CSV.parent.mkdir(parents=True, exist_ok=True)
        with _CSV.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=[
                "persona", "operator", "graph", "triples_normal",
                "triples_ablated", "delta_triples",
                "delta_provenance_triples", "delta_non_targeted_triples",
                "delta_classes", "delta_properties"])
            w.writeheader()
            w.writerows(_ROWS)


def _record(pid, operator, graph, base, abl):
    _ROWS.append({
        "persona": pid, "operator": operator, "graph": graph,
        "triples_normal": base["triples"], "triples_ablated": abl["triples"],
        "delta_triples": abl["triples"] - base["triples"],
        # targeted-content deltas, reported explicitly (Mentions record the
        # registry recurrence nu_R severs; provenance records the ablation
        # flag and derivations to severed events by design):
        "delta_provenance_triples": (abl["provenance_triples"]
                                     - base["provenance_triples"]),
        "delta_non_targeted_triples": (abl["non_targeted_triples"]
                                       - base["non_targeted_triples"]),
        "delta_classes": len(base["classes"] ^ abl["classes"]),
        "delta_properties": len(base["properties"] ^ abl["properties"]),
    })


@pytest.mark.parametrize("operator,cond", [("backbone-severing", "no-skeleton"),
                                           ("registry-splitting", "no-coherence"),
                                           ("identifier-splitting", "no-identity")])
def test_operator_preserves_counts_and_signature(profiles, operator, cond):
    failures = []
    for pid, per_cond in profiles.items():
        for graph in _GRAPHS:
            base = per_cond["normal"][graph]
            abl = per_cond[cond][graph]
            _record(pid, operator, graph, base, abl)
            if abl["classes"] != base["classes"]:
                failures.append(f"{pid}/{graph}: class signature changed "
                                f"{sorted(str(c) for c in base['classes'] ^ abl['classes'])}")
            if abl["properties"] != base["properties"]:
                failures.append(f"{pid}/{graph}: property signature changed "
                                f"{sorted(str(c) for c in base['properties'] ^ abl['properties'])}")
            delta = abl["triples"] - base["triples"]
            if graph == "private_truth" and (
                    abl["triples_wo_motivation"] != base["triples_wo_motivation"]):
                failures.append(f"{pid}/private_truth: triples without motivatedBy "
                                f"{base['triples_wo_motivation']} -> "
                                f"{abl['triples_wo_motivation']}")
            elif graph == "benchmark_annotations":
                nm = abl["non_targeted_triples"] - base["non_targeted_triples"]
                if nm != 0:
                    failures.append(f"{pid}/annotations (non-targeted): "
                                    f"delta {nm:+d}")
            elif graph == "observed_pkg":
                rel = abs(delta) / max(1, base["triples"])
                if rel > _OBSERVED_TOLERANCE:
                    failures.append(f"{pid}/observed: delta {delta:+d} "
                                    f"({rel:.2%} > {_OBSERVED_TOLERANCE:.2%})")
    assert not failures, f"{operator} is not volume/signature invariant:\n  " + "\n  ".join(failures)
