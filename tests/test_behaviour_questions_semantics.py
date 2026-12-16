"""Behaviour questions must say the real reason, not the opposite of it."""
from __future__ import annotations

import dataclasses

import pytest
from rdflib import RDF, URIRef

from privpkg.generator.policy import FacetTag, _provenance, build_policy
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG
from privpkg.policy_vocab import load_vocabulary

from .grounding_helpers import _run, retiree_with


@pytest.fixture(scope="module")
def graphs():
    _, cg = _run(retiree_with(42))          # card: should_not_do "skip daily walks"
    return (cg.get_context(NAMED_GRAPHS["benchmark_annotations"]),
            cg.get_context(NAMED_GRAPHS["private_truth"]))


def _qa(ann):
    out = {}
    for q in ann.subjects(RDF.type, PRIVPKG["BenchmarkQuestion"]):
        if str(ann.value(q, PRIVPKG["domain"])) == "behaviour":
            out[str(ann.value(q, PRIVPKG["nlQuestion"]))] = (
                str(ann.value(q, PRIVPKG["goldAnswer"])), q)
    return out


def test_why_gold_expresses_the_refaceted_rule(graphs):
    ann, _ = graphs
    why = {nl: g for nl, (g, _) in _qa(ann).items() if nl.startswith("Why does")}
    assert why
    assert "skip daily walks" not in why.values()          # the bare label reads as the opposite
    assert any(g == "should not skip daily walks" for g in why.values())


def test_which_question_names_the_rule_with_its_kind(graphs):
    ann, _ = graphs
    nls = list(_qa(ann))
    assert not any('"skip daily walks"' in nl for nl in nls)
    assert any('"should not skip daily walks"' in nl for nl in nls)


def test_no_why_question_is_sourced_from_a_bare_negated_label(graphs):
    ann, _ = graphs
    for nl, (gold, _) in _qa(ann).items():
        if nl.startswith("Why does"):
            for part in gold.split("|"):
                assert not part.lower().startswith(("skip ", "neglect ", "miss ", "stop ", "forget "))


def _tag(facet, iri, key, polarity="", priority=0):
    return FacetTag(facet=facet, source_iri=URIRef(iri), text="t", keys=(key,),
                    polarity=polarity, priority=priority)


@pytest.mark.parametrize("bad", [
    _tag("should_not_do", "urn:a:ban", "cinema"),
    _tag("must_not_do", "urn:a:ban", "cinema"),
    _tag("interest", "urn:a:ban", "cinema", polarity="dislikes"),
    _tag("interest", "urn:a:ban", "cinema", polarity="avoids"),
])
def test_provenance_never_points_at_a_ban_or_dislike(bad):
    like = _tag("interest", "urn:z:like", "cinema", polarity="likes")
    assert _provenance([bad, like])["cinema"] == like.source_iri     # 'urn:a' sorts first
    assert "cinema" not in _provenance([bad])


def test_never_question_names_the_ban_not_a_positive_rule():
    p = retiree_with(42)
    b = dataclasses.replace(p.behaviour, must_not_do=("jazz concerts",),
                            must_do=("attend jazz concerts",), should_not_do=())
    p = dataclasses.replace(p, behaviour=b)
    _, cg = _run(p)
    ann = cg.get_context(NAMED_GRAPHS["benchmark_annotations"])
    never = [g for nl, (g, _) in _qa(ann).items() if "rules out" in nl]
    assert never and all(g == "jazz concerts" for g in never)
