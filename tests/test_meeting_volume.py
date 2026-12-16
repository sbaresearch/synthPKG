"""The ad-hoc work-meeting count is a function of the persona alone.

b486c2e halved the standard sample's meetings (77 -> 42) with no meeting
factor in play: the lognormal count was drawn from the calendar stream, whose
position depends on how many draws the recurring series and contact pool
consumed, so any change to the contact pool (contact layers now follow the
behaviour profile) re-rolled the total. Group share and virtual mode may
change who attends and how, never how many.
"""
import copy
import dataclasses

from rdflib import Graph, URIRef

import privpkg.generator.calendar as calendar
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.generator.calendar import add_work_calendar
from privpkg.generator.main import _build_narrative
from tests.grounding_helpers import persona_with


def _registry(n: int) -> list[dict]:
    return [{"uri": URIRef(f"http://example.org/c{i}"), "name": f"Pat Person{i}",
             "role": "colleague", "layer": "acquaintance", "aliases": []}
            for i in range(n)]


def _drawn_count(monkeypatch, seed: int, pool: int, **factor_overrides) -> int:
    drawn: list[int] = []
    real = calendar.sample_lognormal_count

    def spy(*a, **kw):
        drawn.append(real(*a, **kw))
        return drawn[-1]

    monkeypatch.setattr(calendar, "sample_lognormal_count", spy)
    if factor_overrides:
        real_gf = calendar.grounding_factors
        monkeypatch.setattr(calendar, "grounding_factors",
                            lambda p: dataclasses.replace(real_gf(p), **factor_overrides))
    p = persona_with(seed)
    gc = copy.deepcopy(DEFAULT_GEN_CONFIG)
    gc.timeline.update({"anchor_date": "2024-06-01", "window_days": 90})
    p = dataclasses.replace(p, archetype="academic_researcher", country_code="AT",
                            generation_config=gc, appt_offset_days=0)
    nar = _build_narrative(p, None, None)
    add_work_calendar(Graph(), p, nar, contact_registry=_registry(pool))
    assert len(drawn) == 1
    return drawn[0]


def test_meeting_count_ignores_contact_pool_size(monkeypatch):
    for seed in (42, 43, 44, 45):
        counts = {_drawn_count(monkeypatch, seed, pool) for pool in (0, 3, 7, 12)}
        assert len(counts) == 1, (seed, counts)


def test_meeting_count_ignores_group_share_and_virtual_shift(monkeypatch):
    for seed in (42, 43):
        base = _drawn_count(monkeypatch, seed, 5, group_share=1.0, virtual_shift=0.0)
        low = _drawn_count(monkeypatch, seed, 5, group_share=0.3, virtual_shift=0.15)
        assert base == low
