"""Cross-domain relation links: bookings point at trips that exist."""
from __future__ import annotations

from tests.snapshot_helpers import medical_appointments

from datetime import date, timedelta

import pytest
from rdflib import Graph, Literal, RDF, XSD
from rdflib.compare import isomorphic

from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG, SCHEMA
from privpkg.generator.calendar import VIRTUAL_WORDS, resolve_personal_attendee
from privpkg.generator.lifestyle import add_location_visits
from privpkg.generator.finance import booking_lead_days
from privpkg.generator.main import _build_narrative
from privpkg.generator.places import build_place_registry, place_of_type, routine_places
from privpkg.namespaces import DATA
from privpkg.projections import BackgroundKnowledge, build_generator_state
from tests.grounding_helpers import _obs, compose, persona_with, retiree_with, state_for


@pytest.fixture(scope="module")
def p42():
    return persona_with(42)

@pytest.fixture(scope="module")
def state42(p42):
    return state_for(p42)

@pytest.fixture(scope="module")
def composed42(state42):
    return compose(*state42)

def test_bookings_point_to_emitted_trips(composed42):
    obs = _obs(composed42)
    trips = set(obs.subjects(RDF.type, PRIVPKG["Trip"]))
    targets = {o for s, o in obs.subject_objects(PRIVPKG["bookingForTrip"])
               if (s, RDF.type, PRIVPKG["Transaction"]) in obs}
    assert targets, "no booking transactions"
    assert targets <= trips

def test_booking_dates_precede_their_trip(composed42):
    obs = _obs(composed42)
    for tx, trip in obs.subject_objects(PRIVPKG["bookingForTrip"]):
        if (tx, RDF.type, PRIVPKG["Transaction"]) not in obs:
            continue
        booked = date.fromisoformat(str(obs.value(tx, SCHEMA["orderDate"])))
        starts = date.fromisoformat(str(obs.value(trip, SCHEMA["startDate"])))
        assert booked <= starts

def test_backbone_trips_are_the_regular_trips(state42):
    state, _ = state42
    trips = state.backbone.trips
    assert [t.index for t in trips] == list(range(len(trips)))
    assert [(t.start, t.end) for t in trips] == list(state.backbone.travel_blocks_raw[:len(trips)])
    assert all(str(t.iri).endswith(f"_trip_{t.index}") for t in trips)


def _bookings(obs):
    """{booking IRI: (trip IRI, orderDate)} for booking transactions."""
    return {tx: (trip, date.fromisoformat(str(obs.value(tx, SCHEMA["orderDate"]))))
            for tx, trip in obs.subject_objects(PRIVPKG["bookingForTrip"])
            if (tx, RDF.type, PRIVPKG["Transaction"]) in obs}


def _expected(persona, state, ranges):
    """{booking IRI: (trip IRI, order date)}, modelling the window-end skip."""
    lead = booking_lead_days(persona, state.backbone.policy.decision.lead_days_factor)
    start = _window_start(persona)
    end = start + timedelta(days=persona.generation_config.timeline_window)
    out = {}
    for t in state.backbone.trips:
        booked = max(start, ranges[t.index][0] - timedelta(days=lead))
        if booked > end:
            continue
        # a drive has no transport booking, a stay with family no hotel booking
        kinds = (("transport",) if t.mode != "car" else ()) + (("hotel",) if t.lodging else ())
        for kind in kinds:
            out[DATA[f"{persona.id}_booking_{kind}_{t.index}"]] = (t.iri, booked)
    return out


def _window_start(persona):
    gc = persona.generation_config
    return gc.timeline_anchor + timedelta(days=persona.appt_offset_days)


@pytest.mark.parametrize("policy_on", [True, False], ids=["policy", "neutral"])
@pytest.mark.parametrize("seed", [1, 2, 4])
@pytest.mark.parametrize("skeleton", [True, False])
def test_retiree_bookings_match_slots_and_gated_dates(seed, skeleton, policy_on):
    p = retiree_with(seed)
    state = build_generator_state(p, _build_narrative(p, None, None),
                                  sensor_days=14, skeleton=skeleton,
                                  preference_policy=policy_on)
    if not policy_on:   # neutral policy keeps the original fixed lead
        assert state.backbone.policy.decision.lead_days_factor == 1.0
    kb = BackgroundKnowledge(locale_config=p.locale_config,
                             generation_config=p.generation_config)
    bb = state.backbone
    if not skeleton:
        assert bb.travel_blocks != bb.travel_blocks_raw  # decoy dates differ
    obs = _obs(compose(state, kb))
    expected = _expected(p, state, bb.travel_blocks)
    got = {tx: v for tx, v in _bookings(obs).items()
           if "_booking_" in str(tx)}
    assert expected, "no expected bookings"
    assert got == expected  # nothing dropped, nothing extra
    assert {trip for trip, _ in got.values()} == {
        DATA[f"{p.id}_trip_{t.index}"] for t in bb.trips
        if DATA[f"{p.id}_booking_transport_{t.index}"] in expected
        or DATA[f"{p.id}_booking_hotel_{t.index}"] in expected}
    for trip, _ in got.values():
        assert (trip, RDF.type, PRIVPKG["Trip"]) in obs


_COMMUTE_PURPOSES = ("commute", "remote_work")


def test_registry_routine_iris_are_the_visited_places(state42, composed42):
    state, _ = state42
    obs = _obs(composed42)
    routine = {p.iri for p in routine_places(state.backbone.places)}
    clinics = {p.iri for p in state.backbone.places if p.key.startswith("clinic")}
    visited = {place for visit, place in obs.subject_objects(PRIVPKG["visitedPlace"])
               if not str(obs.value(visit, PRIVPKG["visitPurpose"])).startswith(_COMMUTE_PURPOSES)}
    shops = {v for v in visited if "_place_shop_" in str(v)}     # shops of card payments without a registry place
    assert visited and visited <= routine | clinics | shops     # appointments are visits to their clinic
    assert routine <= set(obs.subjects(PRIVPKG["placeType"], None))


def test_registry_has_home_work_clinic(state42, p42):
    state, _ = state42
    keys = [p.key for p in state.backbone.places]
    assert keys[:3] == ["home_city", "workplace", "clinic"]
    assert place_of_type(state.backbone.places, "clinic").iri == DATA[f"{p42.id}_location_clinic"]


def test_registry_clinic_matches_emitted_clinic(state42, composed42):
    from privpkg.namespaces import SCHEMA
    state, _ = state42
    clinic = place_of_type(state.backbone.places, "clinic")
    assert str(_obs(composed42).value(clinic.iri, SCHEMA["name"])) == clinic.name


def test_visits_identical_with_explicit_registry(p42):
    nar = _build_narrative(p42, None, None)
    a, b = Graph(), Graph()
    add_location_visits(a, p42, nar)
    add_location_visits(b, p42, nar, places=build_place_registry(p42, nar))
    assert isomorphic(a, b)


def test_every_appointment_has_clinic_location(composed42, p42, state42):
    """Each appointment is at the clinic of its specialty (the GP practice for general practice)."""
    obs = _obs(composed42); person = DATA[p42.id]
    state, _ = state42
    clinics = {p.iri for p in state.backbone.places if p.key.startswith("clinic")}
    appts = [a for a in medical_appointments(obs)
             if obs.value(a, SCHEMA["startDate"]) is not None]
    assert appts
    for a in appts:
        assert (a, SCHEMA["attendee"], person) in obs
        where = obs.value(a, SCHEMA["location"])
        assert where in clinics
        assert obs.value(where, SCHEMA["medicalSpecialty"]) == obs.value(a, SCHEMA["medicalSpecialty"])
        assert (where, SCHEMA["name"], None) in obs        # the place node exists


def test_wellness_appointments_link_the_gp_and_specialist_ones_do_not(composed42, p42):
    """The doctor contact is the general practitioner: wellness checks involve them, specialist
    (condition) appointments do not."""
    obs = _obs(composed42); doctor = DATA[f"{p42.id}_contact_doctor"]
    for a in medical_appointments(obs):
        s = str(a)
        if "_wellness_" in s:
            assert (a, PRIVPKG["involvesEntity"], doctor) in obs
        if "_appt_" in s:
            assert (a, PRIVPKG["involvesEntity"], doctor) not in obs


def test_in_person_work_events_are_at_the_workplace(composed42, p42):
    obs = _obs(composed42); work = DATA[f"{p42.id}_location_workplace"]
    ev = [e for e in obs.subjects(PRIVPKG["meetingMode"], Literal("in_person", datatype=XSD.string))
          if str(obs.value(e, PRIVPKG["eventCategory"])) == "work"]
    assert ev and all((e, SCHEMA["location"], work) in obs for e in ev)


def test_resolve_by_role_word():
    pool = [{"role": "friend", "uri": "u1", "name": "A B"},
            {"role": "child", "uri": "u2", "name": "C D"}]
    assert resolve_personal_attendee("Family lunch with daughter", pool, 0)["uri"] == "u2"
    assert resolve_personal_attendee("Book Club", pool, 1)["uri"] == "u2"     # round robin
    assert resolve_personal_attendee("Book Club", [], 0) is None


@pytest.fixture(scope="module")
def composed_r42():
    return compose(*state_for(retiree_with(42)))


def test_personal_events_have_contact_attendees(composed_r42):
    obs = _obs(composed_r42)
    ev = [e for e in obs.subjects(PRIVPKG["eventCategory"], Literal("personal", datatype=XSD.string))
          if "_event_meeting_" in str(e)]
    assert ev
    for e in ev:
        others = [a for a in obs.objects(e, SCHEMA["attendee"]) if "_contact_" in str(a)]
        assert others, e


def test_personal_events_never_link_private_contacts(composed_r42):      # Review Focus 4
    obs = _obs(composed_r42)
    for p in (SCHEMA["attendee"], PRIVPKG["involvesEntity"]):
        assert not [o for o in obs.objects(None, p) if "_contact_private_" in str(o)]


def test_private_relationships_not_inferable_from_observed_sample():
    """Across archetypes and seeds the observed graph carries no private-only relation signal."""
    from experiments.eswc.coherence_audit import PRIVATE_RELATION_PROPERTIES, private_relation_leaks
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.personas import PersonaFactory
    seen = 0
    for archetype, seed in [("retiree", 7), ("retiree", 9), ("retiree", 42), ("student", 1), ("student", 7),
                            ("gig_worker", 3), ("tradesperson", 2), ("remote_employee", 4)]:
        persona = PersonaFactory(seed=seed, locale_config=get_locale("AT"),
                                 generation_config=DEFAULT_GEN_CONFIG).generate_batch(1, archetype=archetype)[0]
        cg = compose(*state_for(persona))
        obs = _obs(cg)
        priv = cg.get_context(NAMED_GRAPHS["private_truth"])
        seen += any(True for prop in PRIVATE_RELATION_PROPERTIES for _ in priv.objects(None, prop))
        assert private_relation_leaks(obs, priv) == [], (archetype, seed)
    assert seen >= 3                      # the sample does exercise private contacts


def test_personal_events_have_no_platform_suffix(composed_r42):
    obs = _obs(composed_r42)
    platforms = ("(Zoom)", "(MS Teams)", "(Google Meet)", "(Webex)")
    for e in obs.subjects(PRIVPKG["eventCategory"], Literal("personal", datatype=XSD.string)):
        title = str(obs.value(e, SCHEMA["name"]))
        assert not title.endswith(platforms), title
        # meetingMode is only set on calendar events (lifestyle/travel events carry none)
        if "_event_meeting_" in str(e) and not any(w in title.lower() for w in VIRTUAL_WORDS):
            assert str(obs.value(e, PRIVPKG["meetingMode"])) == "in_person"


def test_anchored_threads_point_to_their_event(composed42):
    from privpkg.generator.communication import SIOC
    obs = _obs(composed42)
    anchored = [t for t in obs.subjects(RDF.type, SIOC["Thread"])
                if str(obs.value(t, SCHEMA["name"])).startswith(
                    ("Appointment reminder:", "Re: ", "Pharmacy:"))
                and obs.value(t, SCHEMA["about"]) is not None]
    assert len(anchored) >= 3
    for t in anchored:
        target = obs.value(t, SCHEMA["about"])
        assert (target, None, None) in obs, target


def test_physical_merchants_are_visited_places(composed42):
    obs = _obs(composed42)
    linked = list(obs.subject_objects(SCHEMA["location"]))
    merchant_places = {p for m, p in linked if (m, RDF.type, PRIVPKG["Merchant"]) in obs}
    assert merchant_places
    visited = set(obs.objects(None, PRIVPKG["visitedPlace"]))
    assert merchant_places <= visited
