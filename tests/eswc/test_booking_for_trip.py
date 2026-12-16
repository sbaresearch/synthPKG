"""synthpkg:bookingForTrip must run Transaction -> Trip, as declared; trip -> reservation uses synthpkg:hasBooking."""
from __future__ import annotations

import pytest
from rdflib import Graph, RDF

from experiments.eswc.entailment_checks import _bench, unintended_entailments
from privpkg.namespaces import PRIVPKG
from tests.grounding_helpers import _obs, compose, persona_with, state_for


@pytest.fixture(scope="module")
def obs():
    g = _obs(compose(*state_for(persona_with(42))))
    out = Graph()
    for t in g:
        out.add(t)
    return out


def test_booking_for_trip_domain_range(obs):
    triples = list(obs.subject_objects(PRIVPKG["bookingForTrip"]))
    assert triples, "no bookingForTrip triples generated"
    for s, o in triples:
        assert (s, RDF.type, PRIVPKG["Transaction"]) in obs, s
        assert (o, RDF.type, PRIVPKG["Trip"]) in obs, o
    bench = _bench()
    res = unintended_entailments(obs, Graph(), bench, set(), Graph())
    assert res["disjoint_type_conflicts"] == 0


def test_trip_reservations_use_has_booking(obs):
    links = list(obs.subject_objects(PRIVPKG["hasBooking"]))
    assert links, "no trip -> reservation links"
    for trip, booking in links:
        assert (trip, RDF.type, PRIVPKG["Trip"]) in obs
        assert (booking, RDF.type, PRIVPKG["Transaction"]) not in obs
