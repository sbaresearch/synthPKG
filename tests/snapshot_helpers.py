"""Helpers shared by the release-fix tests: build a persona graph offline and take a
behavioural snapshot (lab measurements, detected appointments, alt-query answers)."""
from __future__ import annotations

from rdflib import Graph, Namespace, RDF, URIRef

from privpkg.generator.qa_alt_queries_blind import ALT_BY_ID
from privpkg.namespaces import NAMED_GRAPHS
from tests.grounding_helpers import compose, persona_with, state_for

SOSA = Namespace("http://www.w3.org/ns/sosa/")
SCHEMA = Namespace("https://schema.org/")
PRIVPKG = Namespace("https://w3id.org/synthpkg/")
ALT_IDS = ("t02", "t03", "t12", "t47", "t48")
SEEDS = (459, 25, 7)
PREFIXES = """PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX llmp: <https://w3id.org/llm-persona#>
PREFIX fhir: <http://hl7.org/fhir/>
PREFIX schema: <https://schema.org/>
PREFIX dpv: <https://w3id.org/dpv#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
"""


def observed_graph(seed: int):
    """(persona, observed-PKG graph) of the AT persona for ``seed`` (no LLM involved)."""
    p = persona_with(seed)
    state, kb = state_for(p)
    cg = compose(state, kb)
    return p, cg.get_context(NAMED_GRAPHS["observed_pkg"])


def lab_observation_nodes(g: Graph) -> list[str]:
    return sorted(str(o) for o in g.subjects(SOSA["madeBySensor"], None)
                  if str(g.value(o, SOSA["madeBySensor"])).endswith("_sensor_lab"))


def lab_observations(g: Graph) -> list[tuple[str, str, str]]:
    """Lab measurements as (test name, value, timestamp), sorted - the multiset the IRIs must not change."""
    out = []
    for o in g.subjects(RDF.type, SOSA["Observation"]):
        if not str(g.value(o, SOSA["madeBySensor"])).endswith("_sensor_lab"):
            continue                                    # wearable / scale readings are not lab results
        out.append((str(g.value(o, SCHEMA["name"])), str(g.value(o, SOSA["hasSimpleResult"])),
                    str(g.value(o, SOSA["resultTime"]))))
    return sorted(out)


def alt_answers(g: Graph, person: str, ids=ALT_IDS) -> dict:
    """Answers of the blind alt queries as sorted string rows."""
    ans = {}
    for tid in ids:
        res = g.query(PREFIXES + ALT_BY_ID[tid].replace("<PERSON>", f"<{person}>"))
        ans[tid] = (bool(res.askAnswer) if res.type == "ASK"
                    else sorted([str(v) for v in row] for row in res))
    return ans


def medical_appointments(g: Graph) -> list:
    """Nodes that are medical appointments: a schema:Event with a schema:medicalSpecialty."""
    return [a for a in g.subjects(RDF.type, SCHEMA["Event"]) if (a, SCHEMA["medicalSpecialty"], None) in g]
