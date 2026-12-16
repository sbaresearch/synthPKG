"""T12 — travel intervals are OWL-Time structures, single-sourced from the backbone.

Every trip carries time:hasBeginning / time:hasEnd pointing at time:Instant
nodes with time:inXSDDateTimeStamp, the emitted intervals coincide exactly
with the backbone travel ranges (previously the emitted trips and the
blocked/metric ranges drifted apart through interleaved RNG draws), and the
SC3/SC4 metrics read the interval structure from the graph instead of
recomputing approximate ranges.
"""
from __future__ import annotations

import datetime

import pytest
from rdflib import ConjunctiveGraph, Namespace, RDF

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.generator.travel import get_travel_date_ranges
from privpkg.metrics.structural import extract_travel_intervals
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG, TIME


@pytest.fixture(scope="module")
def persona_and_observed():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    nar = _build_narrative(p, None, None)
    cg = ConjunctiveGraph()
    generate_persona(p, cg, nar, sensor_days=10)
    return p, nar, cg.get_context(NAMED_GRAPHS["observed_pkg"])


def test_trips_are_owl_time_intervals(persona_and_observed):
    _, _, obs = persona_and_observed
    trips = list(obs.subjects(RDF.type, PRIVPKG["Trip"]))
    assert trips, "no trips generated"
    for trip in trips:
        assert (trip, RDF.type, TIME["Interval"]) in obs
        begins = list(obs.objects(trip, TIME["hasBeginning"]))
        ends = list(obs.objects(trip, TIME["hasEnd"]))
        assert len(begins) == 1 and len(ends) == 1, trip
        for instant in (begins[0], ends[0]):
            assert (instant, RDF.type, TIME["Instant"]) in obs
            stamps = list(obs.objects(instant, TIME["inXSDDateTimeStamp"]))
            assert len(stamps) == 1
            # parseable timestamp with timezone (xsd:dateTimeStamp requires it)
            datetime.datetime.fromisoformat(str(stamps[0]))
            assert str(stamps[0]).endswith(("Z", "+00:00"))


def test_intervals_coincide_with_backbone_ranges(persona_and_observed):
    p, nar, obs = persona_and_observed
    graph_ranges = extract_travel_intervals(obs)
    backbone_ranges = sorted(get_travel_date_ranges(p, nar))
    assert graph_ranges == backbone_ranges, (
        "emitted trip intervals must be the backbone travel ranges "
        "(single source of truth)")


def test_sc3_sc4_read_the_graph_intervals(persona_and_observed):
    """The metric applicable set equals the emitted interval count."""
    p, _, obs = persona_and_observed
    from privpkg.metrics.structural import compute_structural
    from rdflib import Graph
    res = compute_structural(obs, Graph(), p)
    n_intervals = len(extract_travel_intervals(obs))
    for key in ("SC3_travel_calendar", "SC4_travel_refills"):
        r = res[key]
        assert r.applicable_n in (0, n_intervals), (
            f"{key}: applicable_n {r.applicable_n} != intervals {n_intervals}")


def test_sensor_observations_carry_typed_date(persona_and_observed):
    _, _, obs = persona_and_observed
    SOSA = Namespace("http://www.w3.org/ns/sosa/")
    n_obs = n_dated = 0
    for o in obs.subjects(RDF.type, SOSA["Observation"]):
        n_obs += 1
        dates = list(obs.objects(o, PRIVPKG["resultDate"]))
        if dates:
            n_dated += 1
            datetime.date.fromisoformat(str(dates[0]))
    assert n_obs > 0 and n_dated == n_obs, (
        f"{n_dated}/{n_obs} observations carry synthpkg:resultDate")
