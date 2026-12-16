"""The schema card must describe the schema the data actually has.

`experiments/lib/text2sparql.py` shows the system under test a compact "schema
card" listing the predicates a question may need. Until 2026-09-20 the card
named three predicates that no dataset has ever contained --
`synthpkg:hasAppointment`, `synthpkg:specialty` and `synthpkg:hasCommute` -- so
every query the model wrote using them returned empty, and the reported
text-to-SPARQL scores measured a harness defect as if it were a capability gap.
21 of 45 generated queries per model used at least one of them.

The failure was invisible for two reasons, both now closed: nothing checked the
card against the vocabulary, and the response cache keyed on (model, question)
without the prompt, so correcting the card would have silently replayed the old
answers.

These tests are cheap and offline. They fail if the card names a term the
ontology does not declare, a term the ontology marks deprecated or an
extension point, or an external term that does not occur in the released
sample.

External terms are checked against two sources. The released sample
(`examples/dataset.nq`) covers a 0.1-year window, but trips start roughly 152
days into the generation window, so that sample can never contain a
`synthpkg:Trip` or the trip predicates (`synthpkg:destination`,
`time:inXSDDateTimeStamp`). Terms absent from the sample are therefore checked
against a small in-process generation of one persona over a half-year window.
"""
from __future__ import annotations

import dataclasses
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import vocab_closure  # noqa: E402

from experiments.lib.text2sparql import SCHEMA_CARD  # noqa: E402

NAMESPACES = {
    "synthpkg": "https://w3id.org/synthpkg/",
    "pkgc": "https://w3id.org/synthpkg/config/",
    "schema": "https://schema.org/",
    "fhir": "http://hl7.org/fhir/",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "dpv": "https://w3id.org/dpv#",
    "sosa": "http://www.w3.org/ns/sosa/",
    "time": "http://www.w3.org/2006/time#",
}

#: Prefixed names that appear in the card as prose or as a prefix declaration
#: rather than as a term used in a pattern.
NOT_TERMS = {"synthpkg:", "schema:", "fhir:", "foaf:", "dpv:", "xsd:", "time:", "sosa:"}


def card_terms() -> set[tuple[str, str]]:
    """``(prefix, local)`` for every prefixed name used in the card."""
    found = set()
    for prefix, local in re.findall(
            r"\b(synthpkg|pkgc|schema|fhir|foaf|dpv|sosa|time):([A-Za-z_][A-Za-z0-9_-]*)",
            SCHEMA_CARD):
        if f"{prefix}:" in NOT_TERMS and not local:
            continue
        found.add((prefix, local))
    return found


@pytest.fixture(scope="module")
def declared():
    terms, _graph = vocab_closure.declared_terms(REPO)
    return terms


@pytest.fixture(scope="module")
def sample_iris():
    dataset = vocab_closure.DEFAULT_DATASET
    if dataset is None:
        pytest.skip("released sample missing")
    return set(dataset.read_text(encoding="utf-8").split())


@pytest.fixture(scope="module")
def long_window_iris():
    """Every IRI (bracketed, as in N-Quads) from one persona over a 0.5-year window."""
    from rdflib import ConjunctiveGraph, URIRef

    from privpkg.cli import _gen_config_with_years
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.main import _build_narrative, generate_persona
    from privpkg.generator.personas import PersonaFactory
    from privpkg.namespaces import PRIVPKG

    # Same path as `generate --years 0.5`: scale the window, then wear the full window.
    cfg = _gen_config_with_years(DEFAULT_GEN_CONFIG, 0.5)
    persona = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                             generation_config=cfg).generate_batch(1)[0]
    cg = ConjunctiveGraph()
    generate_persona(persona, cg, _build_narrative(persona, None, None),
                     sensor_days=cfg.timeline_window)
    iris = {f"<{t}>" for quad in cg.quads() for t in quad[:3] if isinstance(t, URIRef)}
    iris |= {f"<{t.datatype}>" for _s, _p, t, _c in cg.quads()
             if getattr(t, "datatype", None)}
    assert f"<{PRIVPKG['Trip']}>" in iris, "half-year generation produced no trips"
    return iris


def test_card_is_not_empty():
    terms = card_terms()
    assert len(terms) > 30, f"only {len(terms)} terms parsed from the schema card"


def test_custom_terms_in_the_card_are_declared(declared):
    """A card term the ontology does not declare is a term the data cannot have."""
    missing = sorted(
        f"{p}:{local}" for p, local in card_terms()
        if p in ("synthpkg", "pkgc")
        and NAMESPACES[p] + local not in declared)
    assert missing == [], (
        f"schema card names undeclared terms: {missing} — this is the defect that "
        "made the pre-2026-09-20 text-to-SPARQL numbers unusable")


def test_card_teaches_no_deprecated_or_extension_term():
    """Teaching a term the generator does not emit is the same bug in a
    different costume: the model writes a query that cannot match."""
    _terms, graph = vocab_closure.declared_terms(REPO)
    ext = vocab_closure.extension_points(graph)
    dep = vocab_closure.deprecated_terms(graph)
    bad = sorted(
        f"{p}:{local}" for p, local in card_terms()
        if p in ("synthpkg", "pkgc") and (NAMESPACES[p] + local in ext | dep))
    assert bad == [], f"schema card names terms nothing emits: {bad}"


def test_fhir_and_sosa_terms_in_the_card_are_declared():
    """FHIR and SOSA are vendored (ontology/external/*-terms.ttl), so a card term
    in either namespace is checked against the declarations, like a privpkg term."""
    declared = {str(t) for t in vocab_closure.external_declared_terms(REPO)}
    bad = sorted(f"{p}:{local}" for p, local in card_terms()
                 if p in ("fhir", "sosa") and NAMESPACES[p] + local not in declared)
    assert bad == [], f"schema card names fhir/sosa terms nobody declares: {bad}"


def test_external_terms_in_the_card_occur_in_the_data(sample_iris, request):
    """External terms are also checked against the released sample, and, for
    window-dependent terms the sample cannot contain, against a half-year
    in-process generation (FHIR and SOSA are additionally checked for
    declaration by the test above)."""
    external = sorted(
        (f"{p}:{local}", f"<{NAMESPACES[p] + local}>") for p, local in card_terms()
        if p not in ("synthpkg", "pkgc"))
    not_in_sample = [(n, i) for n, i in external if i not in sample_iris]
    long_only, missing = [], []
    if not_in_sample:
        long_iris = request.getfixturevalue("long_window_iris")
        for name, iri in not_in_sample:
            (long_only if iri in long_iris else missing).append(name)
    assert missing == [], (
        f"schema card names external terms absent from both the sample and the "
        f"half-year generation: {missing} (found only via the long window: {long_only})")


def test_cache_key_covers_the_card():
    """Editing the card must be a cache miss, or a correction changes nothing."""
    from experiments.lib.text2sparql import _hash

    baseline = _hash("m", "q")
    assert _hash("m", "q") == baseline
    assert _hash("m", "q", SCHEMA_CARD + "\nextra line") != baseline, (
        "the generation cache ignores the schema card: a card edit would replay "
        "answers written against the old card")


def test_card_pins_fhir_coding_sosa_and_llmp_event_paths():
    """The card teaches the FHIR Coding path, SOSA sensor/feature-of-interest and LLMP life events."""
    for needle in ("fhir:code/fhir:coding/rdf:first/fhir:code/fhir:v", "sosa:madeBySensor",
                   "sosa:hasFeatureOfInterest", "llmp:hasLifeEvent"):
        assert needle in SCHEMA_CARD, needle
