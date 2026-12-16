"""Policy wiring: Backbone holds it, the flag ablates it, the report states it."""
from __future__ import annotations

import contextlib
import json
import sys

import pytest
from rdflib import ConjunctiveGraph

from privpkg import cli
from privpkg.generator.main import _build_narrative
from privpkg.generator.policy import neutral_policy, policy_report
from privpkg.generator.behaviour import profile_from_dict
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG
from privpkg.projections import build_generator_state
from tests.grounding_helpers import REF_SEED, _nt, _run, persona_with, retiree_with
from tests.test_realism import valid_behaviour_block


def test_neutral_flag_gives_neutral_policy_and_is_deterministic():
    p = retiree_with(42)
    s1, a = _run(p, preference_policy=False)
    _, b = _run(p, preference_policy=False)
    assert s1.backbone.policy == neutral_policy()
    for g in ("observed_pkg", "private_truth"):
        assert _nt(a, g) == _nt(b, g)
    assert not list(a.get_context(NAMED_GRAPHS["private_truth"]).triples(
        (None, PRIVPKG["motivatedBy"], None)))


def test_policy_on_differs_from_neutral():
    p = retiree_with(42)
    _, on = _run(p)
    _, off = _run(p, preference_policy=False)
    assert _nt(on, "observed_pkg") != _nt(off, "observed_pkg")


def test_policy_independent_of_operators():
    p = retiree_with(42)
    nar = _build_narrative(p, None, None)
    base = build_generator_state(p, nar, sensor_days=7).backbone.policy
    assert base.enabled
    for kw in ({"skeleton": False}, {"coherence": False}, {"identity": False}):
        assert build_generator_state(p, nar, sensor_days=7, **kw).backbone.policy == base


def test_writer_behaviour_changes_the_policy():
    p = persona_with(7)
    nar = _build_narrative(p, None, None)
    rules = build_generator_state(p, nar, sensor_days=7).backbone.policy
    p.behaviour = profile_from_dict(valid_behaviour_block(),
                                    entertainment=p.entertainment_preferences,
                                    dietary=p.dietary_preference)
    assert build_generator_state(p, nar, sensor_days=7).backbone.policy != rules


def test_unrealisable_intent_is_reported_not_forced():
    p = persona_with(106)   # a persona whose unrealised intents add no records (persona-dependent)
    state, cg = _run(p)
    pt = cg.get_context(NAMED_GRAPHS["private_truth"])
    rep = policy_report(state.backbone.policy, pt, p.id)
    assert rep["persona"] == p.id and rep["enabled"] is True
    # an intent with no realisation is reported (calendar ones can be unrealisable,
    # e.g. museum); one realised through spending steering must not be listed
    assert any(i["domain"] == "calendar" and i["realised"] == 0 for i in rep["unrealised"])
    assert all(i["realised"] == 0 for i in rep["unrealised"])
    assert all(i in rep["unrealised"] for i in rep["intents"] if i["realised"] == 0)
    # reported, not forced: the intents add no records to the graph
    _, off = _run(p, preference_policy=False)
    assert len(_nt(cg, "observed_pkg")) == len(_nt(off, "observed_pkg"))
    motivated = len(list(pt.triples((None, PRIVPKG["motivatedBy"], None))))
    assert len(_nt(cg, "private_truth")) - motivated == len(_nt(off, "private_truth"))
    json.dumps(rep, sort_keys=True)


def test_cli_flag_reaches_generate(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr("privpkg.generator.main.generate",
                        lambda **kw: seen.update(kw) or ConjunctiveGraph())
    monkeypatch.setattr(sys, "argv", ["synthpkg", "generate", "--no-llm", "-n", "1",
                                      "-o", str(tmp_path), "--no-preference-policy"])
    with contextlib.suppress(Exception):
        cli.main()
    assert seen["preference_policy"] is False
