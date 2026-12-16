"""Generator data hygiene found by the extra consistency scan (EXT-1, EXT-2, EXT-5, EXT-6).

One generated persona (frequent traveller: trips, bookings, contacts) with a forced mid-window
condition onset, so the refill-from-onset path is exercised.
"""
from __future__ import annotations

from collections import defaultdict

import pytest
from rdflib import RDF, ConjunctiveGraph, Graph, URIRef

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.iri import org_iri
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import DATA, PRIVPKG, PROV, SCHEMA


@pytest.fixture(scope="module")
def union():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"), generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1, archetype="frequent_traveler")[0]
    nar = _build_narrative(p, None, None)
    onset = next(c for c in p.generation_config.health["conditions"] if c not in p.health_profiles)
    nar.life_events = [e for e in nar.life_events if e.get("type") != "condition_onset"]
    nar.life_events.append({"type": "condition_onset", "date_offset_days": 60, "condition": onset})
    cg = ConjunctiveGraph()
    generate_persona(p, cg, nar, sensor_days=20)
    g = Graph()
    for t in cg.triples((None, None, None)):
        g.add(t)
    return p, g


def test_refill_derivation_targets_exist(union):
    p, g = union
    subjects = set(g.subjects())
    edges = list(g.subject_objects(PROV["wasDerivedFrom"]))
    assert edges
    missing = sorted({str(o) for _, o in edges if isinstance(o, URIRef) and o not in subjects})
    assert not missing, f"dangling prov:wasDerivedFrom targets: {missing}"
    # the onset condition's refills exist and derive from its life-event node
    onset_refills = [s for s in set(g.subjects(PRIVPKG["refillsFor"], None))
                     if f"{p.id}_refill_{len(p.health_profiles)}_" in str(s)]
    assert onset_refills
    for r in onset_refills:
        (src,) = list(g.objects(r, PROV["wasDerivedFrom"]))
        assert (src, RDF.type, PRIVPKG["LifeEvent"]) in g


def test_every_price_has_a_currency(union):
    _, g = union
    priced = set(g.subjects(SCHEMA["price"], None))
    assert any("_booking" in str(s) for s in priced) and any("_transport" in str(s) for s in priced)
    bare = sorted(str(s) for s in priced if (s, SCHEMA["priceCurrency"], None) not in g)
    assert not bare, bare[:5]


def test_org_nodes_typed_and_not_truncated(union):
    p, g = union
    orgs = {s for s in g.subjects() if "/org_" in str(s)}
    assert orgs
    assert not [str(o) for o in orgs if (o, RDF.type, SCHEMA["Organization"]) not in g]
    # one node per distinct name, IRI carries the whole slug (no 20/28-char cut)
    names = defaultdict(set)
    for o in orgs:
        for n in g.objects(o, SCHEMA["name"]):
            names[o].add(str(n))
    assert all(len(v) == 1 for v in names.values()), "two organisations collapsed into one IRI"
    for o, v in names.items():
        (n,) = v
        assert str(o).rsplit("/", 1)[1] == str(org_iri(n)).rsplit("/", 1)[1], f"{o} is not the canonical IRI of {n!r}"


def test_org_iri_does_not_truncate():
    a, b = "Fresenius Kabi Austria GmbH", "Fresenius Kabi Austria AG"
    assert org_iri(a) != org_iri(b)
    assert str(org_iri("Hummel & Schiller GmbH")).endswith("/org_hummel_schiller_gmbh")


@pytest.mark.parametrize("prop", ["startDate", "endDate"])
def test_one_date_datatype_per_class_and_property(union, prop):
    _, g = union
    seen = defaultdict(set)
    for s, o in g.subject_objects(SCHEMA[prop]):
        for t in g.objects(s, RDF.type):
            seen[str(t)].add(str(o.datatype))
    mixed = {t: sorted(v) for t, v in seen.items() if len(v) > 1}
    assert not mixed, mixed
