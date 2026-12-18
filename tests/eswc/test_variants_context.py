"""record_subjects / identity_nodes keep v1.0 behaviour on appointments retyped from Event+MedicalClinic to Event."""
from rdflib import RDF, Graph, Literal, URIRef

from experiments.eswc.variants import identity_nodes, record_subjects

TTL = """@prefix schema: <https://schema.org/> .
<urn:p> a <https://w3id.org/llm-persona#Persona> .
<urn:clinic> a schema:MedicalClinic .
<urn:appt> a schema:Event {extra} ; schema:medicalSpecialty <urn:spec> .
<urn:meeting> a schema:Event .
"""


def _g(extra):
    return Graph().parse(data=TTL.format(extra=extra), format="turtle")


def test_retyped_appointment_stays_context():
    old, new = _g(", schema:MedicalClinic"), _g("")
    assert record_subjects(old) == record_subjects(new)
    assert identity_nodes(old) == identity_nodes(new)
    assert "urn:appt" in identity_nodes(new)
    assert URIRef("urn:appt") not in record_subjects(new)
    assert URIRef("urn:meeting") in record_subjects(new)  # plain events remain removable records
