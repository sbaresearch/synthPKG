"""Behaviour profile -> lifestyle visits and finance volumes (directional tests)."""
import dataclasses
import functools
import random

import pytest
from rdflib import Graph, RDF

from privpkg.generator.behaviour import Interest
from privpkg.generator.finance import add_financial_liabilities
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.lifestyle import add_location_visits, visit_counts
from privpkg.namespaces import PRIVPKG, SCHEMA
from privpkg.projections import PROJECTIONS

from .grounding_helpers import (directional, persona_with, risk, state_for,
                               traits_at, with_trait)


def _visit_graph(p) -> Graph:
    state, _ = state_for(p)
    g = Graph()
    add_location_visits(g, p, state.narrative,
                        blocked_ranges=list(state.backbone.blocked_ranges),
                        active_skip_dates=state.backbone.immobile_flare_dates or frozenset(),
                        rest_days=state.backbone.visit_rest_days)
    return g


def _n_visits(p) -> float:
    return len(list(_visit_graph(p).subjects(RDF.type, PRIVPKG["LocationVisit"])))


def _active_visits(p) -> float:
    g = _visit_graph(p)
    n = 0
    for v in g.subjects(RDF.type, PRIVPKG["LocationVisit"]):
        place = g.value(v, PRIVPKG["visitedPlace"])
        if str(g.value(place, PRIVPKG["placeType"])) in ("gym", "park"):
            n += 1
    return n


def _finance(p):
    state, kb = state_for(p)
    return PROJECTIONS["finance"](state, kb)


def _n_tx(p) -> float:
    return len(list(_finance(p).observed.subjects(RDF.type, PRIVPKG["Transaction"])))


def _weekend_share(p) -> float:
    g = _finance(p).observed
    tot = wk = 0.0
    for tx in g.subjects(RDF.type, PRIVPKG["Transaction"]):
        price = g.value(tx, SCHEMA["price"])
        if price is None:
            continue
        tot += float(price)
        if (tx, PRIVPKG["weekendSpending"], None) in g and \
                g.value(tx, PRIVPKG["weekendSpending"]).toPython() is True:
            wk += float(price)
    return wk / tot if tot else 0.0


@functools.lru_cache(maxsize=1)
def _loan_seeds(k: int = 80) -> tuple[int, ...]:
    """Seeds whose persona is not a young home owner: those always repay a mortgage (task 28h), so
    the risk trait can only move the loan gate of the others."""
    from privpkg.generator.finance import repays_mortgage
    return tuple(s for s in range(3 * k) if not repays_mortgage(persona_with(s)))[:k]


def _has_loan(p) -> float:
    res = _finance(p)
    return 1.0 if any(res.private.subjects(RDF.type, PRIVPKG["LoanFact"])) else 0.0


def _has_loan_direct(p) -> float:
    """Cheap variant: the loan gate only, with the projection's own rng seed."""
    state, _ = state_for(p)
    obs, priv = Graph(), Graph()
    add_financial_liabilities(obs, priv, p, state.narrative,
                              rng=random.Random(p.seed + 480))
    return 1.0 if any(priv.subjects(RDF.type, PRIVPKG["LoanFact"])) else 0.0


OPEN_LO = lambda b: {"traits": with_trait(b, "openness", 1).traits}
OPEN_HI = lambda b: {"traits": with_trait(b, "openness", 5).traits}
CONS_LO = lambda b: {"traits": with_trait(b, "conscientiousness", 1).traits}
CONS_HI = lambda b: {"traits": with_trait(b, "conscientiousness", 5).traits}
RISK_AVERSE = {"risk_attitude": risk("averse")}
RISK_SEEKING = {"risk_attitude": risk("seeking")}
GYM_LIKE = Interest("fitness and gym", "likes", 0.9)
NO_INTEREST = lambda b: {"interests": ()}
GYM_INTEREST = lambda b: {"interests": (GYM_LIKE,)}


def _assert_directional(stat, lo, hi, seeds, min_wins, alpha=0.05):  # alpha applies when n >= 20
    wins, n, p = directional(stat, lo, hi, seeds=seeds)
    print(f"directional wins_hi={wins}/{n} p={p:.4f}")
    assert wins >= min_wins, (wins, n, p)
    if n >= 20:  # significance enforced for the full runs only
        assert p < alpha, (wins, n, p)


# ---- smoke (3 seeds, always on) ----
def test_smoke_openness_raises_visits():
    _assert_directional(_n_visits, OPEN_LO, OPEN_HI, range(3), 2)


def test_smoke_interest_raises_gym_visits():
    base = persona_with(3)
    plain = dataclasses.replace(base, behaviour=dataclasses.replace(base.behaviour, interests=()))
    sporty = dataclasses.replace(base, behaviour=dataclasses.replace(base.behaviour, interests=(GYM_LIKE,)))
    locs = [{"type": "gym"}, {"type": "park"}, {"type": "cafe"}]
    freq = {"gym": [10, 30], "park": [10, 30], "cafe": [10, 30]}
    a = visit_counts(random.Random(5), locs, freq, grounding_factors(plain))
    b = visit_counts(random.Random(5), locs, freq, grounding_factors(sporty))
    assert b[0] >= a[0] and b[1] >= a[1]
    assert b[0] > a[0] or b[1] > a[1]
    assert b[2] == a[2]


def test_smoke_conscientiousness_lowers_transactions():
    _assert_directional(_n_tx, CONS_HI, CONS_LO, range(3), 2)


def test_smoke_risk_raises_weekend_spend():
    _assert_directional(_weekend_share, RISK_AVERSE, RISK_SEEKING, range(3), 2)


def test_smoke_risk_raises_loans():
    # 80 seeds: most personas tie (no loan either way), so 40 left too little power (p=0.15 on the
    # task-28a seeds, 25 of 40); with 80, 52 wins, p<0.01.
    wins, n, p = directional(_has_loan_direct, RISK_AVERSE, RISK_SEEKING, seeds=_loan_seeds())
    print(f"loans wins_hi={wins}/{n} p={p:.4f}")
    assert wins > n / 2 and p < 0.05, (wins, n, p)


_FREQ = {"gym": [1, 5], "cafe": [2, 8], "pharmacy": [1, 2], "park": [1, 3]}
_LOCS = [{"type": t} for t in _FREQ] + [{"type": "pharmacy", "visit_frequency": "occasional"}]


def test_visit_floor_respected():
    gf = grounding_factors(persona_with(7, traits=traits_at(1)))
    assert gf.visits_default == pytest.approx(0.85)
    for seed in range(50):
        counts = visit_counts(random.Random(seed), _LOCS, _FREQ, gf)
        assert all(c >= 1 for c in counts), (seed, counts)


def test_visit_counts_round_semantics():
    gf = grounding_factors(persona_with(7, traits=traits_at(1)))
    ref = random.Random(11)
    draws = [ref.randint(*_FREQ[l["type"]]) for l in _LOCS]
    expect = [max(1, round(n * 0.85)) for n in draws]
    expect[-1] = max(1, expect[-1] // 3)  # occasional keeps n // 3 after scaling
    assert visit_counts(random.Random(11), _LOCS, _FREQ, gf) == expect


# ---- full 20-seed directional tests ----
@pytest.mark.slow
def test_openness_raises_visits():
    _assert_directional(_n_visits, OPEN_LO, OPEN_HI, range(20), 14)


@pytest.mark.slow
def test_interest_raises_gym_visits():
    _assert_directional(_active_visits, NO_INTEREST, GYM_INTEREST, range(40), 24)


@pytest.mark.slow
def test_conscientiousness_lowers_transactions():
    _assert_directional(_n_tx, CONS_HI, CONS_LO, range(20), 14)


@pytest.mark.slow
def test_risk_raises_weekend_spend():
    _assert_directional(_weekend_share, RISK_AVERSE, RISK_SEEKING, range(20), 14)


@pytest.mark.slow
def test_risk_raises_loans():
    # 80 seeds: most personas tie (no loan either way), so 40 left too little power (p=0.15 on the
    # task-28a seeds, 25 of 40); with 80, 52 wins, p<0.01.
    wins, n, p = directional(_has_loan, RISK_AVERSE, RISK_SEEKING, seeds=_loan_seeds())
    print(f"loans wins_hi={wins}/{n} p={p:.4f}")
    assert wins > n / 2 and p < 0.05, (wins, n, p)
