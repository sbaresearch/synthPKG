"""nu_I (identifier-splitting) enforcement tests.

The operator's content-invariance rests on one load-bearing invariant:
aliasing happens at EMISSION TIME inside the calendar/communication
projections, never in the state build — so anchor extraction, counterpart
selection, and every name/date draw see only canonical IRIs. If an aliased
IRI ever reaches ``state.backbone`` or the registry, nu_I has perturbed
content, not just identifiers, and Definition 4(ii) is violated. These
tests fail in exactly that case, plus assert the operator's contract:

  - LC1-LC7 EXACT equality between the coherent and the nu_I graph
    (identifier severing must be lexically invisible);
  - RC1/RC3 collapse to 0.0 while the coherent graph scores > 0
    (the metrics detect precisely what was severed);
  - every alias is a typed foaf:Person stub, and the stub budget stays
    within Definition 4(ii)'s 1% volume envelope;
  - the ablation flag records "no-identity" (annotations graph only) and
    composes with the other operators.

Frozen operator definition: results/paper/nu_i_edge_list.md.
"""
from __future__ import annotations

import pytest
from rdflib import RDF, ConjunctiveGraph
from rdflib.namespace import FOAF

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.metrics.base import MetricResult
from privpkg.metrics.lexical import compute_lexical
from privpkg.metrics.referential import compute_referential
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG
from privpkg.projections.state import IDENTITY_ALIAS_SUFFIX, build_generator_state

_SUFFIXES = tuple(IDENTITY_ALIAS_SUFFIX.values())


def _persona_and_narrative():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    return p, _build_narrative(p, None, None)


@pytest.fixture(scope="module")
def graphs():
    p, nar = _persona_and_narrative()
    out = {}
    for cond, kw in (("coherent", {}), ("nu_i", {"identity": False})):
        cg = ConjunctiveGraph()
        generate_persona(p, cg, nar, sensor_days=15, **kw)
        out[cond] = cg
    return out


def _obs(graphs, cond):
    return graphs[cond].get_context(NAMED_GRAPHS["observed_pkg"])


def _ann(graphs, cond):
    return graphs[cond].get_context(NAMED_GRAPHS["benchmark_annotations"])


def _is_alias(term) -> bool:
    s = str(term)
    return any(s.endswith(sfx) or sfx + "_" in s for sfx in _SUFFIXES)


# ── the load-bearing invariant: anchors/state never see aliases ────────────

def test_state_build_is_alias_free():
    """Anchor extraction and the registry run on canonical IRIs only.

    nu_I is emission-time; if an alias appears anywhere in the frozen state,
    counterpart selection would diverge between conditions and the operator
    would perturb content.
    """
    p, nar = _persona_and_narrative()
    state = build_generator_state(p, nar, sensor_days=15, identity=False)
    assert state.params["identity"] is False
    offenders = []
    for c in state.registry:
        if _is_alias(c["uri"]):
            offenders.append(("registry", c["uri"]))
    for kind in ("appointments", "work_meetings", "refills"):
        for rec in getattr(state.backbone, kind):
            for k, v in rec.items():
                if _is_alias(v):
                    offenders.append((f"backbone.{kind}.{k}", v))
    assert not offenders, f"aliased IRIs leaked into the state: {offenders}"


# ── lexical invisibility: LC1-LC7 exact equality ───────────────────────────

def test_lexical_metrics_exactly_equal(graphs):
    coh = compute_lexical(_obs(graphs, "coherent"))
    abl = compute_lexical(_obs(graphs, "nu_i"))
    keys = [k for k, v in coh.items() if isinstance(v, MetricResult)]
    assert len(keys) == 7
    diffs = {}
    for k in keys:
        a, b = coh[k], abl[k]
        if (a.score, a.applicable_n, a.satisfied_n) != (
                b.score, b.applicable_n, b.satisfied_n):
            diffs[k] = ((a.score, a.applicable_n, a.satisfied_n),
                        (b.score, b.applicable_n, b.satisfied_n))
    assert not diffs, f"nu_I changed lexical content: {diffs}"


# ── referential collapse: the metrics detect exactly what was severed ──────

def test_referential_metrics_collapse(graphs):
    coh = compute_referential(_obs(graphs, "coherent"))
    abl = compute_referential(_obs(graphs, "nu_i"))
    assert coh["contact_iri_cross_domain_rate"].score > 0
    assert coh["contact_iri_in_messages_rate"].score > 0
    assert abl["contact_iri_cross_domain_rate"].score == 0.0   # RC1
    assert abl["contact_iri_in_messages_rate"].score == 0.0    # RC3
    # RC2 exactly zero since edge list v1.2 pulled the lifestyle birthday
    # edge (the one contact-valued event edge outside calendar/comm) into
    # scope with the __life stub treatment.
    assert abl["contact_iri_in_meetings_rate"].score == 0.0    # RC2


# ── stub contract + volume budget ───────────────────────────────────────────

def test_aliases_are_typed_stubs_within_budget(graphs):
    obs_c, obs_a = _obs(graphs, "coherent"), _obs(graphs, "nu_i")
    aliases = {t for t in obs_a.all_nodes() if _is_alias(t)}
    assert aliases, "nu_I produced no aliases"
    untyped = {a for a in aliases
               if (a, RDF.type, FOAF.Person) not in obs_a
               and str(a).endswith(_SUFFIXES)}
    assert not untyped, f"aliases without foaf:Person stub: {untyped}"
    # all three suffix namespaces in use (otherwise identity is merely
    # renamed, not split)
    assert any(str(a).endswith("__cal") for a in aliases)
    assert any(str(a).endswith("__comm") for a in aliases)
    assert any(str(a).endswith("__life") for a in aliases)
    delta = len(obs_a) - len(obs_c)
    stubs = sum(1 for a in aliases if (a, RDF.type, FOAF.Person) in obs_a)
    assert delta == stubs, "observed delta must be the stub typings alone"
    assert delta / len(obs_c) <= 0.01, "stub budget exceeds the 1% envelope"


def test_no_canonical_contact_left_in_scoped_edges(graphs):
    """Severing is complete: no in-scope predicate still links a canonical
    registry contact in calendar/communication records."""
    from privpkg.namespaces import SCHEMA
    p, nar = _persona_and_narrative()
    state = build_generator_state(p, nar, sensor_days=15)
    contacts = {c["uri"] for c in state.registry}
    obs_a = _obs(graphs, "nu_i")
    leftovers = []
    for pred in (SCHEMA["attendee"], SCHEMA["organizer"], SCHEMA["sender"],
                 PRIVPKG["callWith"], PRIVPKG["involvesEntity"]):
        for s, o in obs_a.subject_objects(pred):
            if o in contacts:
                leftovers.append((s, pred, o))
    assert not leftovers, f"canonical contacts survive in-scope edges: {leftovers[:5]}"


# ── gold mentions follow the observed link ──────────────────────────────────

def test_mention_targets_follow_aliases(graphs):
    ann_a = _ann(graphs, "nu_i")
    targets = set(ann_a.objects(None, PRIVPKG["mentionsEntity"]))
    assert any(_is_alias(t) for t in targets), \
        "no gold mention retargeted to an alias"


# ── provenance flag ─────────────────────────────────────────────────────────

def test_ablation_flag_records_no_identity(graphs):
    flags = {str(o) for o in _ann(graphs, "nu_i").objects(
        None, PRIVPKG["ablationFlag"])}
    assert flags == {"no-identity"}
    flags_c = {str(o) for o in _ann(graphs, "coherent").objects(
        None, PRIVPKG["ablationFlag"])}
    assert flags_c == {"none"}


def test_ablation_flag_composes():
    p, nar = _persona_and_narrative()
    cg = ConjunctiveGraph()
    generate_persona(p, cg, nar, sensor_days=15, coherence=False,
                     identity=False)
    ann = cg.get_context(NAMED_GRAPHS["benchmark_annotations"])
    flags = {str(o) for o in ann.objects(None, PRIVPKG["ablationFlag"])}
    assert flags == {"no-coherence+no-identity"}
