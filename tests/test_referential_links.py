"""T11 — meetings, messages, and documents carry referential IRI links.

Threads reference their counterpart contact by IRI (schema:sender), carry
schema:recipient (the persona), and keep the display name under
synthpkg:senderName; work documents about the observed project link it via
schema:about as an IRI (the literal topic bag remains for the lexical
metrics). RC1-RC3 measure recurrence over these IRIs.
"""
from __future__ import annotations

import pytest
from rdflib import ConjunctiveGraph, Literal, Namespace, RDF, URIRef

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.metrics.referential import REFERENTIAL_METRICS, compute_referential
from privpkg.namespaces import DATA, NAMED_GRAPHS, PRIVPKG, SCHEMA, ns_for

SIOC = Namespace("http://rdfs.org/sioc/ns#")
FOAF = Namespace("http://xmlns.com/foaf/0.1/")


@pytest.fixture(scope="module")
def generated():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    batch = fac.generate_batch(4)
    # prefer a persona with an OBSERVED project so the schema:about test bites
    p = next((x for x in batch if not x.confidential_project), batch[0])
    nar = _build_narrative(p, None, None)
    cg = ConjunctiveGraph()
    generate_persona(p, cg, nar, sensor_days=10)
    return p, cg.get_context(NAMED_GRAPHS["observed_pkg"])


def test_thread_sender_is_contact_iri(generated):
    p, obs = generated
    checked = 0
    contact_iris = set(obs.objects(ns_for(p)[p.id], SCHEMA["knows"]))
    for thread in obs.subjects(RDF.type, SIOC["Thread"]):
        for sender in obs.objects(thread, SCHEMA["sender"]):
            assert isinstance(sender, URIRef), f"literal sender on {thread}"
            checked += 1
            if sender in contact_iris:
                # the display name accompanies the IRI
                names = set(obs.objects(thread, PRIVPKG["senderName"]))
                foaf_names = set(obs.objects(sender, FOAF["name"]))
                assert names and foaf_names and names == foaf_names, thread
    assert checked > 20, f"only {checked} senders checked"


def test_thread_recipient_is_persona(generated):
    p, obs = generated
    person = ns_for(p)[p.id]
    n = 0
    for thread in obs.subjects(RDF.type, SIOC["Thread"])            :
        recipients = list(obs.objects(thread, SCHEMA["recipient"]))
        assert recipients == [person], thread
        n += 1
    assert n > 20


def test_document_about_project_iri(generated):
    p, obs = generated
    project = ns_for(p)[f"{p.id}_project_0"]
    if (project, RDF.type, SCHEMA["Project"]) not in obs:
        pytest.skip("persona has a confidential project (no observed project)")
    iri_abouts = [d for d in obs.subjects(SCHEMA["about"], project)]
    assert iri_abouts, "no document links the project via schema:about IRI"
    for d in iri_abouts:
        literal_abouts = [a for a in obs.objects(d, SCHEMA["about"])
                          if isinstance(a, Literal)]
        assert literal_abouts, f"{d}: literal topic bag was lost"


def test_referential_metrics_are_positive_and_consistent(generated):
    _, obs = generated
    out = compute_referential(obs)
    assert out["n_contacts"] > 0
    for m in REFERENTIAL_METRICS:
        r = out[m.key]
        assert r.applicable_n == out["n_contacts"]
        assert 0 <= r.satisfied_n <= r.applicable_n
    assert out["contact_iri_in_meetings_rate"].satisfied_n > 0
    assert out["contact_iri_in_messages_rate"].satisfied_n > 0
    assert (out["contact_iri_cross_domain_rate"].satisfied_n
            <= min(out["contact_iri_in_meetings_rate"].satisfied_n,
                   out["contact_iri_in_messages_rate"].satisfied_n))


def test_shacl_still_conformant(generated):
    pytest.importorskip("pyshacl")
    from privpkg.eval.shacl import shacl_violations
    _, obs = generated
    assert shacl_violations(obs) == 0
