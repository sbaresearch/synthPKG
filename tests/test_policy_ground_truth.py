"""Ground truth: constraint nodes and the private-only motivation invariants."""
from __future__ import annotations

import dataclasses

import pyshacl
import pytest
from rdflib import RDF, XSD, Graph, Literal

from privpkg.card import write_card
from privpkg.generator.policy import CONSTRAINT_FACETS
from privpkg.namespaces import DATA, NAMED_GRAPHS, PRIVPKG

from .grounding_helpers import _run, retiree_with


@pytest.fixture(scope="module")
def r42():
    return retiree_with(42)


def test_motivation_only_in_private_and_resolves(r42):
    _, cg = _run(r42)
    obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    priv = cg.get_context(NAMED_GRAPHS["private_truth"])
    assert not list(obs.triples((None, PRIVPKG["motivatedBy"], None)))
    edges = list(priv.subject_objects(PRIVPKG["motivatedBy"]))
    assert edges
    for act, src in edges:
        assert (act, None, None) in obs or (act, None, None) in priv
        assert (src, RDF.type, None) in priv or (src, RDF.type, None) in obs


def test_no_motivation_in_observed_under_ablations(r42):
    for kw in ({"identity": False}, {"skeleton": False}, {"coherence": False}):
        _, cg = _run(r42, **kw)
        obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])
        assert not list(obs.triples((None, PRIVPKG["motivatedBy"], None)))
        assert not list(obs.triples((None, RDF.type, PRIVPKG["BehaviourConstraint"])))


def test_card_unchanged_by_policy(r42, tmp_path):
    out = {}
    for flag in (True, False):
        _, cg = _run(r42, preference_policy=flag)
        d = tmp_path / str(flag)
        d.mkdir()
        write_card(d, cg.get_context(NAMED_GRAPHS["private_truth"]), DATA[r42.id],
                   observed=cg.get_context(NAMED_GRAPHS["observed_pkg"]))
        out[flag] = (d / "persona_card.ttl").read_bytes()
    assert out[True] == out[False]


def test_constraint_nodes_conform(r42):
    _, cg = _run(r42)
    priv = cg.get_context(NAMED_GRAPHS["private_truth"])
    nodes = set(priv.subjects(RDF.type, PRIVPKG["BehaviourConstraint"]))
    expected = sum(len(getattr(r42.behaviour, f)) for f in CONSTRAINT_FACETS)
    assert expected and len(nodes) == expected
    assert not any((DATA[r42.id], None, n) in priv for n in nodes)   # no edge from the persona
    _, _, text = pyshacl.validate(priv, shacl_graph=Graph().parse("ontology/shapes.ttl"))
    assert "BehaviourConstraintShape" not in text


def _retiree_banning(text):
    p = retiree_with(42)
    return dataclasses.replace(
        p, behaviour=dataclasses.replace(p.behaviour, must_not_do=(text,)))


def _behaviour_questions(cg):
    ann = cg.get_context(NAMED_GRAPHS["benchmark_annotations"])
    return ann, list(ann.subjects(PRIVPKG["domain"], Literal("behaviour", datatype=XSD.string)))


def _union(cg):
    union = Graph()
    for n in ("observed_pkg", "private_truth"):
        union += cg.get_context(NAMED_GRAPHS[n])
    return union


def test_behaviour_questions_resolve_uniquely(r42):
    _, cg = _run(r42)
    ann, qs = _behaviour_questions(cg)
    union = _union(cg)
    assert qs
    for q in qs:
        rows = list(union.query(str(ann.value(q, PRIVPKG["sparqlQuery"]))))
        assert rows, q
        gold = "|".join(sorted(str(r[0]) for r in rows))
        assert str(ann.value(q, PRIVPKG["goldAnswer"])) == gold


def test_behaviour_questions_cover_all_three_kinds():
    _, cg = _run(_retiree_banning("jazz concerts"))
    ann, qs = _behaviour_questions(cg)
    nl = [str(ann.value(q, PRIVPKG["nlQuestion"])) for q in qs]
    assert any(s.startswith("Why does") for s in nl)
    assert any(s.startswith("Which activities") for s in nl)
    assert any("rules out" in s for s in nl)


def test_behaviour_questions_only_in_annotations(r42):
    _, cg = _run(r42)
    for n in ("observed_pkg", "private_truth"):
        g = cg.get_context(NAMED_GRAPHS[n])
        assert not list(g.triples((None, PRIVPKG["goldAnswer"], None)))
        assert not list(g.triples((None, RDF.type, PRIVPKG["BenchmarkQuestion"])))


def test_neutral_policy_has_no_behaviour_questions(r42):
    _, cg = _run(r42, preference_policy=False)
    _, qs = _behaviour_questions(cg)
    assert not qs


def test_never_question_names_the_hard_rule():
    _, cg = _run(_retiree_banning("jazz concerts"))
    ann, qs = _behaviour_questions(cg)
    never = [q for q in qs if "rules out" in str(ann.value(q, PRIVPKG["nlQuestion"]))]
    assert len(never) == 1
    assert str(ann.value(never[0], PRIVPKG["goldAnswer"])) == "jazz concerts"


def test_report_counts_written_and_skipped_questions(r42):
    import json
    from privpkg.generator.policy import policy_report
    stats: dict = {}
    state, cg = _run(r42, question_stats=stats)
    assert set(stats) == {"written", "skipped_ambiguous", "skipped_empty"}
    _, qs = _behaviour_questions(cg)
    assert stats["written"] == len(qs) > 0
    rep = policy_report(state.backbone.policy, cg.get_context(NAMED_GRAPHS["private_truth"]),
                        r42.id, behaviour_questions=stats)
    assert rep["behaviour_questions"] == stats
    json.dumps(rep)


def test_gold_answers_are_readable_labels_not_iris(r42):
    _, cg = _run(r42)
    ann, qs = _behaviour_questions(cg)
    for q in qs:
        assert "://" not in str(ann.value(q, PRIVPKG["goldAnswer"])), q


def test_which_activities_gold_includes_motivated_orders():
    from rdflib import URIRef
    from privpkg.namespaces import SCHEMA
    found = 0
    for seed in (42, 7, 13):
        _, cg = _run(retiree_with(seed))
        ann, qs = _behaviour_questions(cg)
        union = _union(cg)
        priv = cg.get_context(NAMED_GRAPHS["private_truth"])
        golds = {}
        for q in qs:
            sparql = str(ann.value(q, PRIVPKG["sparqlQuery"]))
            if "synthpkg:motivatedBy <" not in sparql:
                continue
            src = URIRef(sparql.split("synthpkg:motivatedBy <")[1].split(">")[0])
            golds[src] = set(str(ann.value(q, PRIVPKG["goldAnswer"])).split("|"))
        for order, src in priv.subject_objects(PRIVPKG["motivatedBy"]):
            seller = union.value(order, SCHEMA["seller"])
            if seller is None or src not in golds:
                continue
            found += 1
            assert str(seller) in golds[src]
    assert found, "no motivated order reached a which-activities question"
