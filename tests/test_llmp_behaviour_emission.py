"""behaviour pillar is emitted with LLMP terms, private graph only."""
from __future__ import annotations

import pytest
from rdflib import RDF, XSD

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.behaviour import ensure_behaviour
from privpkg.generator.main import _build_narrative
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import DATA, LLMP, LLMPV
from privpkg.projections import PROJECTIONS, BackgroundKnowledge, build_generator_state


def _run():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    nar = _build_narrative(p, None, None)
    state = build_generator_state(p, nar, sensor_days=7)
    kb = BackgroundKnowledge(locale_config=p.locale_config,
                             generation_config=p.generation_config)
    return p, PROJECTIONS["core"](state, kb)


@pytest.fixture(scope="module")
def run():
    return _run()


def test_behaviour_private_only(run):
    p, res = run
    me = DATA[p.id]
    for pred in ("hasGoal", "hasTraitAssessment", "hasRiskAttitude"):
        assert (me, LLMP[pred], None) in res.private
        assert (me, LLMP[pred], None) not in res.observed


def test_five_traits_with_valid_ranges(run):
    p, res = run
    g = res.private
    traits = list(g.subjects(RDF.type, LLMP["TraitAssessment"]))
    assert len(traits) == 5
    for t in traits:
        assert 1 <= int(g.value(t, LLMP["hasTraitIntensity"])) <= 5
    me = DATA[p.id]
    for pred in ("hasAutonomyLevel", "hasConfidenceLevel",
                 "hasInformationSeekingLevel", "hasPersistenceLevel"):
        lit = g.value(me, LLMP[pred])
        assert lit.datatype == XSD.decimal
        assert 0 <= float(lit) <= 1


def test_goal_count_matches_profile(run):
    p, res = run
    g, b = res.private, ensure_behaviour(p)
    assert len(list(g.subjects(RDF.type, LLMP["Goal"]))) == len(b.goals)
    assert len(list(g.subjects(RDF.type, LLMP["Need"]))) == len(b.needs)
    objs = list(g.objects(None, LLMP["hasGoalType"]))
    assert objs and all(str(o).startswith(str(LLMPV)) for o in objs)


def test_no_duplicate_interest_nodes(run):
    p, res = run
    g, b = res.private, ensure_behaviour(p)
    known = set(p.entertainment_preferences) | {p.dietary_preference}
    extra = [i for i in b.interests if i.target not in known]
    nodes = [DATA[f"{p.id}_interest_{i}"] for i in range(len(extra))]
    for n in nodes:
        assert (DATA[p.id], LLMP["hasInterest"], n) in g
    assert len(list(g.subjects(RDF.type, LLMP["PreferenceStatement"]))) >= len(nodes)


def test_constraints_one_triple_each(run):
    p, res = run
    b = ensure_behaviour(p)
    me = DATA[p.id]
    for pred, vals in (("mustDo", b.must_do), ("mustNotDo", b.must_not_do),
                       ("shouldDo", b.should_do), ("shouldNotDo", b.should_not_do),
                       ("mayDo", b.may_do)):
        assert len(list(res.private.objects(me, LLMP[pred]))) == len(set(vals))
    assert (len(list(res.private.objects(me, LLMP["usesDecisionCriterion"])))
            == len(set(b.decision_criteria)))


def test_behaviour_is_deterministic():
    _, a = _run()
    _, b = _run()
    la = sorted(a.private.serialize(format="nt").splitlines())
    lb = sorted(b.private.serialize(format="nt").splitlines())
    assert la == lb
