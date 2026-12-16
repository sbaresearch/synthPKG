import dataclasses
import random
from types import MappingProxyType

from rdflib import OWL, RDF, Graph, URIRef

from privpkg.generator.policy import (Intent, allowed, apportion, assign_slots,
                                      emit_motivation, neutral_policy, substitute)
from privpkg.namespaces import PRIVPKG


def test_substitute_neutral_draws_nothing():
    prng = random.Random(1); state = prng.getstate()
    assert substitute("a", ["a", "b"], lambda x: 1.0, prng) == "a"
    assert prng.getstate() == state


def test_substitute_never_returns_zero_weight():
    prng = random.Random(3)
    out = {substitute("b", ["a", "b"], lambda x: 0.0 if x == "b" else 1.0, prng) for _ in range(50)}
    assert out == {"a"}


def test_substitute_all_zero_returns_drawn():
    assert substitute("b", ["a", "b"], lambda x: 0.0, random.Random(1)) == "b"


def test_apportion_keeps_sum_and_identity():
    assert apportion([4, 6, 2], [1, 1, 1]) == [4, 6, 2]
    out = apportion([4, 6, 2], [2.0, 1.0, 0.0])
    assert sum(out) == 12 and out[2] == 0 and out[0] > 4


def test_apportion_all_weight_zero_keeps_counts():
    assert apportion([5], [0.0]) == [5]
    assert apportion([5, 3], [0.0, 0.0]) == [5, 3]


def test_apportion_positive_slot_keeps_one():
    out = apportion([1, 20], [0.2, 2.0])
    assert sum(out) == 21 and out[0] >= 1


def test_assign_slots_must_do_first():
    hi = Intent("health_checkup", "calendar", 1, (8, 12), (0,), None, None, "Check", URIRef("s:m"), 100)
    lo = Intent("museum", "calendar", 1, (10, 17), (5,), "partner", None, "Museum visit", URIRef("s:i"), 0)
    out = assign_slots(3, [lo, hi], weeks=1.0, adherence=1.0)
    assert out == [hi, lo, None]


def test_assign_slots_truncates_to_slots():
    hi = Intent("a", "calendar", 3, (8, 12), (0,), None, None, "A", URIRef("s:a"), 5)
    assert assign_slots(2, [hi], weeks=1.0, adherence=1.0) == [hi, hi]


def test_allowed_hard_only():
    pol = dataclasses.replace(neutral_policy(), forbidden=MappingProxyType({"gym": "hard", "cinema": "soft"}))
    assert allowed("gym", pol) is False and allowed("cinema", pol) is True


def test_motivation_terms_declared():
    onto = Graph().parse("ontology/synthpkg.ttl")
    assert (PRIVPKG["motivatedBy"], RDF.type, OWL.ObjectProperty) in onto
    assert (PRIVPKG["BehaviourConstraint"], RDF.type, OWL.Class) in onto
    g = Graph(); emit_motivation(g, URIRef("urn:a"), URIRef("urn:s"))
    assert list(g) == [(URIRef("urn:a"), PRIVPKG["motivatedBy"], URIRef("urn:s"))]
