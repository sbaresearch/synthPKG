"""Appointments are schema:Event only; the clinic they take place at keeps schema:MedicalClinic."""
import json
from pathlib import Path

import pytest
from rdflib import RDF

from privpkg.projections.health import is_medical_appointment
from tests.snapshot_helpers import SCHEMA, alt_answers, medical_appointments, observed_graph

BASELINE = json.loads((Path(__file__).parent / "fixtures" / "release_fix_baseline_seed7.json").read_text())


@pytest.fixture(scope="module")
def run():
    return observed_graph(7)


def test_no_event_is_clinic(run):
    _, g = run
    events = set(g.subjects(RDF.type, SCHEMA["Event"]))
    assert events and not events & set(g.subjects(RDF.type, SCHEMA["MedicalClinic"]))


def test_facilities_keep_clinic(run):
    _, g = run
    clinics = list(g.subjects(RDF.type, SCHEMA["MedicalClinic"]))
    assert clinics
    assert all((c, SCHEMA["medicalSpecialty"], None) in g for c in clinics)
    assert not any(is_medical_appointment(g, c) for c in clinics)


def test_detection_same_set(run):
    """The new detection returns exactly the appointments the old (MedicalClinic-typed) one returned."""
    _, g = run
    new = sorted(str(a) for a in medical_appointments(g) if (a, SCHEMA["attendee"], None) in g)
    assert new == BASELINE["appts"]
    assert all(is_medical_appointment(g, a) for a in medical_appointments(g))


def test_alt_queries_same_answers(run):
    p, g = run
    assert alt_answers(g, BASELINE["person"]) == BASELINE["alt"]


def test_every_located_appointment_is_linked_from_its_clinic(run):
    """Each appointment with schema:location ?c has ?c schema:event ?appt; the links add nothing else."""
    _, g = run
    pairs = {(c, a) for a in medical_appointments(g) for c in g.objects(a, SCHEMA["location"])}
    assert pairs
    assert all((c, SCHEMA["event"], a) in g for c, a in pairs)
    assert set(g.subject_objects(SCHEMA["event"])) == pairs
