"""Shared helpers for the behaviour-grounding directional tests (not a test module)."""
from __future__ import annotations

import dataclasses
import math
from typing import Callable

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.behaviour import BIG_FIVE, TraitAssessment
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import Persona, PersonaFactory
from privpkg.namespaces import NAMED_GRAPHS
from rdflib import ConjunctiveGraph

from privpkg.projections import BackgroundKnowledge, build_generator_state, run_projections


def traits_at(level: int) -> tuple[TraitAssessment, ...]:
    """All five Big Five traits at one intensity (1-5)."""
    return tuple(TraitAssessment(t, level, "") for t in BIG_FIVE)


def with_trait(profile, name: str, intensity: int):
    """Copy of ``profile`` with one trait set to ``intensity``."""
    traits = tuple(dataclasses.replace(t, intensity=intensity) if t.trait == name else t
                   for t in profile.traits)
    return dataclasses.replace(profile, traits=traits)


def risk(label: str) -> str:
    """Normalise 'averse' / 'neutral' / 'seeking' (or a full label) to the LLMP label."""
    return label if label.startswith("risk") else "risk" + label.capitalize()


#: Reference persona of the policy tests: likes books, dislikes the park (gardening), cost criterion, a burnout
#: goal (sleep trend) and a non-neutral channel mix. Picked for the hashed persona seed (task 28a); it was 42
#: under the old base*1000+index seed.
REF_SEED = 459
#: Persona with a private contact and a non-neutral email/call mix (the contact-policy tests); was 3.
CONTACT_SEED = 25


def persona_with(seed: int, **behaviour_overrides) -> Persona:
    """AT persona for ``seed`` with fields of its BehaviourProfile replaced."""
    p = PersonaFactory(seed=seed, locale_config=get_locale("AT"),
                       generation_config=DEFAULT_GEN_CONFIG).generate_batch(1)[0]
    if behaviour_overrides:
        p = dataclasses.replace(
            p, behaviour=dataclasses.replace(p.behaviour, **behaviour_overrides))
    return p


def state_for(persona: Persona):
    """(GeneratorState, BackgroundKnowledge) for a persona, 14 sensor days."""
    nar = _build_narrative(persona, None, None)
    state = build_generator_state(persona, nar, sensor_days=14)
    kb = BackgroundKnowledge(locale_config=persona.locale_config,
                             generation_config=persona.generation_config)
    return state, kb


def compose(state, kb) -> ConjunctiveGraph:
    """Run every projection into a fresh ConjunctiveGraph."""
    cg = ConjunctiveGraph()
    run_projections(state, kb, cg)
    return cg


def retiree_with(seed: int) -> Persona:
    """AT retiree persona for ``seed``."""
    return PersonaFactory(seed=seed, locale_config=get_locale("AT"),
                          generation_config=DEFAULT_GEN_CONFIG
                          ).generate_batch(1, archetype="retiree")[0]


def sign_test_p(wins: int, n: int) -> float:
    """Exact two-sided binomial sign-test p-value (null p=0.5)."""
    k = max(wins, n - wins)
    tail = sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def directional(stat: Callable[[Persona], float], lo: dict, hi: dict,
                seeds=range(20)) -> tuple[int, int, float]:
    """(wins_hi, n, p): per seed, stat(hi persona) > stat(lo persona); ties count half.

    Ties count as half a win; the returned wins may therefore be a ``.5``
    value, and the p-value uses ``round(wins)`` (banker's rounding).

    ``lo``/``hi`` are BehaviourProfile overrides, or callables
    ``profile -> dict`` when they depend on the sampled profile.
    """
    wins, n = 0.0, 0
    for s in seeds:
        base = persona_with(s)
        def build(o):
            kw = o(base.behaviour) if callable(o) else o
            return dataclasses.replace(
                base, behaviour=dataclasses.replace(base.behaviour, **kw))
        a, b = stat(build(hi)), stat(build(lo))
        wins += 1.0 if a > b else 0.5 if a == b else 0.0
        n += 1
    return int(wins) if wins == int(wins) else wins, n, sign_test_p(round(wins), n)


def _run(persona: Persona, **kw):
    """(GeneratorState, ConjunctiveGraph) from ``generate_persona`` with 14 sensor days."""
    cg = ConjunctiveGraph()
    nar = _build_narrative(persona, None, None)
    state = generate_persona(persona, cg, nar, sensor_days=14, **kw)
    return state, cg


def _obs(cg: ConjunctiveGraph):
    """The observed_pkg named graph."""
    return cg.get_context(NAMED_GRAPHS["observed_pkg"])


def _nt(cg: ConjunctiveGraph, name: str) -> list[str]:
    """Sorted N-Triples lines of one named graph."""
    return sorted(cg.get_context(NAMED_GRAPHS[name]).serialize(format="nt").splitlines())


# --- shared policy on/off fixtures (cached; rules path, no LLM) -------------
_RUN_CACHE: dict = {}


def _cached_run(kind: str, seed: int, policy: bool):
    key = (kind, seed, policy)
    if key not in _RUN_CACHE:
        persona = retiree_with(seed) if kind == "r" else persona_with(seed)
        _RUN_CACHE[key] = _run(persona, preference_policy=policy)
    return _RUN_CACHE[key]


def on_r42():
    """(state, cg) for the retiree at seed 42, policy enabled.

    READ-ONLY: shared across the session; never mutate - copy first.
    """
    return _cached_run("r", 42, True)


def off_r42():
    """(state, cg) for the retiree at seed 42, neutral policy.

    READ-ONLY: shared across the session; never mutate - copy first.
    """
    return _cached_run("r", 42, False)


def on_p42():
    """(state, cg) for the reference persona (REF_SEED), policy enabled.

    READ-ONLY: shared across the session; never mutate - copy first.
    """
    return _cached_run("p", REF_SEED, True)


def off_p42():
    """(state, cg) for the reference persona (REF_SEED), neutral policy.

    READ-ONLY: shared across the session; never mutate - copy first.
    """
    return _cached_run("p", REF_SEED, False)
