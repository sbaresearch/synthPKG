"""Every dated fact of a persona falls inside its own window [start, start + window_days].

The window starts at ``timeline.anchor_date + appt_offset_days``. The viewer's
Sensors tab plots the sensor series against the ground-truth bands (condition
phases, sick leave); when the bands were cut at the unshifted anchor window the
series ran up to ``persona_offset_max_days`` past them.
"""
from __future__ import annotations

import dataclasses
import datetime

from rdflib import ConjunctiveGraph, Namespace

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import PRIVPKG, SCHEMA

SOSA = Namespace("http://www.w3.org/ns/sosa/")
WINDOW_DAYS = 120
OFFSET_DAYS = 60


def _day(value) -> datetime.date:
    return datetime.date.fromisoformat(str(value)[:10])


def test_sensor_samples_and_health_truth_stay_inside_the_persona_window():
    gc = dataclasses.replace(
        DEFAULT_GEN_CONFIG,
        timeline=dict(DEFAULT_GEN_CONFIG.timeline, window_days=WINDOW_DAYS))
    fac = PersonaFactory(seed=7, locale_config=get_locale("AT"), generation_config=gc)
    p = fac.generate_batch(1, archetype="academic_researcher")[0]
    p = dataclasses.replace(p, appt_offset_days=OFFSET_DAYS, health_profiles=["depression", "anxiety", "migraine"])
    nar = _build_narrative(p, None, None)
    cg = ConjunctiveGraph()
    generate_persona(p, cg, nar, sensor_days=WINDOW_DAYS)

    start = gc.timeline_anchor + datetime.timedelta(days=OFFSET_DAYS)
    end = start + datetime.timedelta(days=WINDOW_DAYS)

    samples = [_day(t) for t in cg.objects(None, SOSA.resultTime)]
    assert samples, "no sensor samples generated"
    assert start <= min(samples) and max(samples) <= end

    phases = [(_day(cg.value(n, SCHEMA.startDate)), _day(cg.value(n, SCHEMA.endDate)))
              for n in cg.subjects(None, PRIVPKG.ConditionPhase)]
    assert phases, "no condition phases generated"
    # phases may begin in the history before the window, but none runs past its end
    assert max(e for _, e in phases) <= end

    leaves = [(_day(cg.value(n, SCHEMA.startDate)), _day(cg.value(n, SCHEMA.endDate)))
              for n in cg.subjects(None, PRIVPKG.SickLeave)]
    assert leaves, "no sick leave generated"
    for s, e in leaves:
        assert start <= s <= e <= end


def test_trips_stay_inside_the_persona_window():
    from privpkg.generator.travel import get_travel_date_ranges

    gc = dataclasses.replace(
        DEFAULT_GEN_CONFIG,
        timeline=dict(DEFAULT_GEN_CONFIG.timeline, window_days=365, travel_season_offset_days=250))
    fac = PersonaFactory(seed=7, locale_config=get_locale("AT"), generation_config=gc)
    p = fac.generate_batch(1, archetype="frequent_traveler")[0]
    p = dataclasses.replace(p, appt_offset_days=OFFSET_DAYS)
    ranges = get_travel_date_ranges(p, _build_narrative(p, None, None))
    start = gc.timeline_anchor + datetime.timedelta(days=OFFSET_DAYS)
    end = start + datetime.timedelta(days=365)
    assert ranges
    for s, e in ranges:
        assert start <= s <= e <= end
    # a season offset of 250 days puts trips past the unshifted year end (2024-12-31)
    assert max(e for _, e in ranges) > gc.timeline_anchor + datetime.timedelta(days=365)
