"""A medication the persona refills is the persona's medication (regression: the drug of a condition with onset in
the window was refilled, with pharmacy e-mails, but not linked from the persona)."""
from pathlib import Path

import pytest
from rdflib import Graph, URIRef

ROOT = Path(__file__).resolve().parents[2]
PRIV = "https://w3id.org/synthpkg/"
MINI = sorted((ROOT / "collections" / "synthpkg-2").glob("*/persona_*/observed_pkg.ttl"))


@pytest.mark.parametrize("path", MINI, ids=lambda p: p.parent.parent.name)
def test_refilled_medications_are_linked(path):
    g = Graph().parse(str(path), format="turtle")
    refilled = set(g.objects(None, URIRef(PRIV + "refillsFor")))
    assert refilled
    for med in refilled:
        assert list(g.subjects(URIRef(PRIV + "hasMedication"), med)), f"{med} refilled but not linked"
        assert list(g.objects(med, URIRef(PRIV + "medicationConcept"))), f"{med} has no background drug link"
