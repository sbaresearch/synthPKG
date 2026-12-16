"""Tiny-graph checks that the ESWC checkers detect the defects the semantic quality run looks for."""
from __future__ import annotations

from rdflib import Graph, Namespace, RDF, OWL

from experiments.eswc.entailment_checks import unintended_entailments

EX = Namespace("http://example.org/")


def test_checker_detects_disjoint_type_conflict():
    onto = Graph()
    onto.add((EX.Trip, OWL.disjointWith, EX.Transaction))
    obs = Graph()
    obs.add((EX.n, RDF.type, EX.Trip))
    obs.add((EX.n, RDF.type, EX.Transaction))
    res = unintended_entailments(obs, Graph(), onto, set(), Graph())
    assert res["disjoint_type_conflicts"] == 1


def test_checker_passes_clean_trip_and_transaction():
    onto = Graph()
    onto.add((EX.Trip, OWL.disjointWith, EX.Transaction))
    obs = Graph()
    obs.add((EX.t, RDF.type, EX.Trip))
    obs.add((EX.b, RDF.type, EX.Transaction))
    res = unintended_entailments(obs, Graph(), onto, set(), Graph())
    assert res["disjoint_type_conflicts"] == 0
