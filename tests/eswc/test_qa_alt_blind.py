"""Blind alternative QA queries: coverage of every template id and parseability."""
import json
from pathlib import Path

import pytest
from rdflib.plugins.sparql import prepareQuery

from privpkg.generator.qa_alt_queries_blind import ALT_BY_ID

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / "experiments/eswc/qa_blind_input.json"
PERSON = "<https://w3id.org/synthpkg/data/AT_student/persona_001>"
PREFIXES = """PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX llmp: <https://w3id.org/llm-persona#>
PREFIX fhir: <http://hl7.org/fhir/>
PREFIX schema: <https://schema.org/>
PREFIX dpv: <https://w3id.org/dpv#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX rel: <http://purl.org/vocab/relationship/>
"""


def _template_ids():
    if not INPUT.exists():
        pytest.skip("blind input spec not available")
    return [t["template_id"] for t in json.loads(INPUT.read_text())["templates"]]


def _bind(query: str) -> str:
    return PREFIXES + query.replace("<PERSON>", PERSON).replace("{arg}", '"x"')


def test_every_template_has_a_query():
    missing = [t for t in _template_ids() if t not in ALT_BY_ID]
    assert not missing


@pytest.mark.parametrize("tid", sorted(ALT_BY_ID))
def test_query_parses(tid):
    prepareQuery(_bind(ALT_BY_ID[tid]))
