"""Generate wearable/IoT sensor observations (SOSA/SSN).

All calibration constants are read from persona.generation_config (generation.yaml):
- Step counts: sensors.steps_by_age, sensors.step_condition_multipliers
- Sleep duration: sensors.sleep_params, sensors.sleep_age_delta
- Resting HR: sensors.hr_* parameters
- Blood pressure: sensors.bp_* parameters (Franklin et al. 2001)
- HbA1c: a lab result (health.py), not a wearable reading
"""
from __future__ import annotations

import datetime
import random
from rdflib import Graph, Literal, RDF, XSD

from privpkg.calendar_rules import commutes_to_workplace
from privpkg.namespaces import DATA, PRIVPKG, SOSA
from privpkg.generator.personas import Persona
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.narrative import PersonaNarrative


def _age_step_target(age: int, steps_by_age: list[dict]) -> int:
    """Lookup age-calibrated step target from config table."""
    for entry in steps_by_age:
        if age < entry["max_age"]:
            return entry["mean"]
    return steps_by_age[-1]["mean"]


def _bp_systolic_mean(age: int, bmi: float, has_hypertension: bool,
                       sensors: dict) -> float:
    base = (sensors["bp_normal_base"]
            + sensors["bp_age_gradient_per_year"] * max(0, age - 20))
    if has_hypertension:
        treated = (sensors["bp_hypertension_base"]
                   + max(0.0, (bmi - 30) * sensors["bp_hypertension_bmi_penalty_per_unit"]))
        return min(sensors["bp_hypertension_max"], treated)
    return min(sensors["bp_normotensive_max"], base)


def _flare_dates_by_condition(persona: "Persona") -> dict:
    """{condition: set of flare dates}, drawn from one seeded rng stream."""
    import datetime as _dt
    gc        = persona.generation_config
    flare_cfg = getattr(gc, "flares", {}) or {}
    if not flare_cfg:
        return {}

    freq_map   = flare_cfg.get("frequency_per_90days", {})
    duration   = flare_cfg.get("flare_duration_days", 2)
    span_days  = gc.timeline_window
    start_date = gc.timeline_anchor + _dt.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + _dt.timedelta(days=span_days)
    rng        = random.Random(persona.seed + 900)

    by_cond: dict = {}
    for condition in persona.health_profiles:
        freq_90  = freq_map.get(condition, 0)
        if freq_90 == 0:
            continue
        days = by_cond.setdefault(condition, set())
        n_flares = max(1, round(freq_90 * span_days / 90.0))
        for _ in range(n_flares):
            offset      = rng.randint(0, max(0, span_days - duration))
            flare_start = start_date + _dt.timedelta(days=offset)
            for d in range(duration):
                flare_day = flare_start + _dt.timedelta(days=d)
                if start_date <= flare_day <= end_date:
                    days.add(flare_day)
    return by_cond


def compute_flare_dates(persona: "Persona") -> frozenset:
    """
    Compute dates when the persona experiences a health flare (attack/episode).

    On flare dates, sensor readings (sleep, HR) differ; steps and routine
    visits only change on immobilising flares (see
    ``compute_immobilising_flare_dates``). Flare frequency and duration are
    read from generation.yaml flares config.
    Returns a frozenset of datetime.date objects.
    """
    return frozenset().union(*_flare_dates_by_condition(persona).values())


def compute_immobilising_flare_dates(persona: "Persona") -> frozenset:
    """Subset of flare dates caused by an immobilising condition.

    Conditions are listed in generation.yaml ``flares.immobilising``. Only
    these days force low step counts and skip active visits and commutes.
    """
    cfg = getattr(persona.generation_config, "flares", {}) or {}
    immobilising = set(cfg.get("immobilising", ()))
    return frozenset().union(*(
        days for cond, days in _flare_dates_by_condition(persona).items()
        if cond in immobilising))


def compute_rest_days(persona: "Persona", narrative: "PersonaNarrative",
                      days: int | None = None,
                      flares: frozenset | None = None,
                      seed_offset: int = 950) -> frozenset:
    """Days with low activity: no gym/park/pool visits, reduced steps.

    One draw per day from a dedicated stream; a day rests when the draw exceeds
    exercise_consistency. Flare days never rest. ``flares`` defaults to the
    real flare dates (the backbone-severing ablation passes the decoy set);
    ``seed_offset`` selects the stream (sensors and visits use separate ones
    when the shared backbone is severed).
    """
    gc = persona.generation_config
    if days is None:
        days = gc.timeline.get("sensor_days", 7)
    consistency = getattr(narrative, "activity_personality", {}).get(
        "exercise_consistency", 0.7)
    base = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    if flares is None:
        flares = compute_flare_dates(persona)
    rng = random.Random(persona.seed + seed_offset)
    rest = set()
    for i in range(days):
        d = base + datetime.timedelta(days=i)
        roll = rng.random()
        if roll > consistency and d not in flares:
            rest.add(d)
    return frozenset(rest)


_TREND_CAPS = {"steps": 1500.0, "sleep_hours": 0.5, "weight_kg": 3.0}
_ACTIVITY_INTENTS = frozenset({"gym", "walking", "hiking", "cycling"})
_INTENT_STEP_BOOST = 1.15


def _capped_drift(per_month: float, day_offset: int, cap: float) -> float:
    """Linear goal drift after ``day_offset`` days, bounded to +-``cap`` in total."""
    if cap <= 0:
        raise ValueError(f"trend cap must be positive, got {cap}")
    return max(-cap, min(cap, per_month * day_offset / 30.0))


def add_sensor_observations(g: Graph, persona: Persona,
                             narrative: PersonaNarrative,
                             days: int | None = None,
                             flare_dates: frozenset | None = None,
                             immobile_flare_dates: frozenset | None = None,
                             rest_days: frozenset | None = None,
                             policy=None) -> None:
    """
    Generate daily wearable + weekly smart-scale + periodic lab observations.

    days: override sensor window; defaults to generation.yaml timeline.sensor_days.
    All numeric targets are calibrated to persona.age, persona.bmi,
    and persona.health_profiles via generation.yaml sensor parameters.

    policy: optional BehaviourPolicy. ``goal_trends`` shift the step, sleep and
    weight series linearly in months, capped in total; gym/walking/hiking/cycling
    intent weekdays raise that day's step target. It changes values only: record
    counts, cadence and rng draws are unchanged.
    """
    gc       = persona.generation_config
    sensors  = gc.sensors
    if days is None:
        days = gc.timeline.get("sensor_days", 7)
    profile  = narrative.wearable_profile
    device   = DATA[f"{persona.id}_wearable"]
    person   = DATA[persona.id]
    rng      = random.Random(persona.seed)
    base     = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)

    tracks = profile.get("tracks", ["steps"])
    commuter = commutes_to_workplace(persona)
    # One jitter draw per day (floor applied or not) keeps the stream stable.
    floor_rng = random.Random(persona.seed + 960)
    floor_base = sensors["active_day_min_steps"]
    floor_jitter = sensors["active_day_min_steps_jitter"]
    if rest_days is None:
        rest_days = compute_rest_days(persona, narrative, days)

    # --- Age-calibrated step target with condition adjustments ---
    steps_by_age = sensors.get("steps_by_age", [
        {"max_age": 35, "mean": 8500}, {"max_age": 50, "mean": 7000},
        {"max_age": 65, "mean": 5500}, {"max_age": 999, "mean": 3800},
    ])
    step_cond_mult = sensors.get("step_condition_multipliers", {})
    age_target = _age_step_target(persona.age, steps_by_age)

    cond_mult = 1.0
    for c in persona.health_profiles:
        cond_mult *= step_cond_mult.get(c, 1.0)
    avg_steps = max(sensors.get("step_min", 500), int(age_target * cond_mult))

    # LLM-provided avg_daily_steps takes precedence but still applies condition damping
    if "avg_daily_steps" in profile:
        llm_steps = profile["avg_daily_steps"]
        avg_steps = max(sensors.get("step_min", 500),
                        int(min(llm_steps, age_target) * cond_mult))

    # Realism personality fields — extracted once, consumed throughout
    act = getattr(narrative, 'activity_personality', {})

    # --- Sleep parameters: worst condition dominates ---
    if persona.age < 35:
        age_bracket = "young"
    elif persona.age < 55:
        age_bracket = "middle"
    elif persona.age < 65:
        age_bracket = "older"
    else:
        age_bracket = "elderly"

    sleep_cfg = sensors.get("sleep_params", {})
    sleep_candidates = [
        (sleep_cfg[c]["mean"], sleep_cfg[c]["sd"])
        if c in sleep_cfg
        else (sleep_cfg.get("_healthy", {}).get("mean", 7.5),
              sleep_cfg.get("_healthy", {}).get("sd",   0.7))
        for c in persona.health_profiles
    ] or [(sleep_cfg.get("_healthy", {}).get("mean", 7.5),
           sleep_cfg.get("_healthy", {}).get("sd",   0.7))]

    sleep_mean = min(m for m, _ in sleep_candidates)
    sleep_sd   = max(s for _, s in sleep_candidates)
    sleep_mean += sensors.get("sleep_age_delta", {}).get(age_bracket, 0.0)
    sleep_mean  = max(sensors.get("sleep_min_hours", 3.5), sleep_mean)
    # Chronotype shift: morning people sleep slightly earlier (less total), evening people more
    _chrono_shift = {"morning_person": -0.5, "evening_person": 0.5}
    sleep_mean += _chrono_shift.get(act.get("chronotype", "neither"), 0.0)
    sleep_mean  = max(sensors.get("sleep_min_hours", 3.5), sleep_mean)

    # --- Resting HR: derived from step count (fitness proxy) ---
    hr_base = (sensors["hr_base_bpm"]
               - (avg_steps - 2000) / sensors["hr_steps_gradient"])
    hr_base = max(sensors["hr_clip_min"], min(sensors["hr_clip_max"], hr_base))
    if "hypertension" in persona.health_profiles:
        hr_base += sensors["hr_hypertension_addition"]
    if "anxiety" in persona.health_profiles:
        hr_base += sensors["hr_anxiety_addition"]

    # --- BP target ---
    bp_mean  = _bp_systolic_mean(persona.age, persona.bmi,
                                  "hypertension" in persona.health_profiles, sensors)

    # Device node
    g.add((person, PRIVPKG["usesDevice"], device))
    g.add((device, RDF.type, SOSA["Platform"]))
    g.add((device, PRIVPKG["deviceModel"],
           Literal(profile.get("device", "Wearable"), lang="en")))
    wearable = add_sensor(g, persona.id, "wearable", device)

    _step_var_map = {"low": 0.12, "medium": 0.20, "high": 0.32}
    steps_noise  = _step_var_map.get(act.get("step_variance", "medium"), 0.20)
    flare_cfg    = getattr(gc, "flares", {}) or {}
    primary_cond = persona.health_profiles[0] if persona.health_profiles else None

    # Seasonal parameters (Northern Hemisphere: peak in July, trough in January)
    import math
    seasonal_cfg      = sensors.get("seasonal", {})
    seasonal_enabled  = seasonal_cfg.get("enabled", True)
    seasonal_amplitude = seasonal_cfg.get("step_amplitude", 0.18)   # ±18% swing
    seasonal_peak_doy  = seasonal_cfg.get("peak_day_of_year", 196)  # ~mid-July

    # ── Life event: condition_onset — pre-compute onset dates ─────────────
    onset_events = [e for e in (getattr(narrative, "life_events", []) or [])
                    if e.get("type") == "condition_onset"]
    # For each onset: (onset_date, new_condition)
    onset_schedule: list[tuple] = []
    for ev in onset_events:
        onset_d = base + datetime.timedelta(days=ev["date_offset_days"])
        onset_schedule.append((onset_d, ev["condition"]))

    trends = dict(policy.goal_trends) if policy is not None else {}
    intent_days = frozenset(
        wd for it in (policy.recurring_intents if policy is not None else ())
        if it.key in _ACTIVITY_INTENTS for wd in it.weekdays)

    # Daily wearable observations
    for day_offset in range(days):
        obs_date     = base + datetime.timedelta(days=day_offset)
        ts           = f"{obs_date.isoformat()}T23:59:59"   # a daily aggregate closes at day end
        is_flare_day = flare_dates is not None and obs_date in flare_dates
        is_immobile  = (immobile_flare_dates is not None
                        and obs_date in immobile_flare_dates)
        is_weekend   = obs_date.weekday() >= 5  # Saturday=5, Sunday=6

        # Apply any condition onsets that have occurred by this date
        day_step_mult = cond_mult
        day_sleep_mean, day_sleep_sd = sleep_mean, sleep_sd
        day_hr_base = hr_base
        for onset_d, new_cond in onset_schedule:
            if obs_date >= onset_d:
                # Additional step reduction from newly acquired condition
                day_step_mult *= step_cond_mult.get(new_cond, 1.0)
                # Worst-case sleep adjustment (if new cond makes sleep worse)
                new_sleep = sleep_cfg.get(new_cond, {})
                if new_sleep:
                    day_sleep_mean = min(day_sleep_mean, new_sleep.get("mean", day_sleep_mean))
                    day_sleep_sd   = max(day_sleep_sd,   new_sleep.get("sd",   day_sleep_sd))
                # HR adjustment
                if new_cond == "hypertension":
                    day_hr_base = min(sensors["hr_clip_max"],
                                      day_hr_base + sensors["hr_hypertension_addition"])
                elif new_cond == "anxiety":
                    day_hr_base = min(sensors["hr_clip_max"],
                                      day_hr_base + sensors["hr_anxiety_addition"])

        # Realism: shared rest days (same set the visit generators skip)
        if obs_date in rest_days:
            day_step_mult *= 0.40

        # Realism: sedentary stress response in peak work months
        wp = getattr(narrative, 'work_personality', {})
        hb = getattr(narrative, 'health_behavior', {})
        if (obs_date.month in wp.get("peak_months", [])
                and "stress" in hb.get("known_triggers", [])
                and act.get("stress_response") == "sedentary"):
            day_step_mult *= 0.85

        if "steps" in tracks:
            # Seasonal modulation + life-event step multiplier
            day_avg_steps = max(sensors.get("step_min", 500),
                                int(age_target * day_step_mult))
            if "avg_daily_steps" in profile:
                day_avg_steps = max(sensors.get("step_min", 500),
                                    int(min(profile["avg_daily_steps"], age_target) * day_step_mult))

            day_steps_target = day_avg_steps
            if seasonal_enabled:
                doy = obs_date.timetuple().tm_yday
                seasonal_factor = 1.0 + seasonal_amplitude * math.sin(
                    2 * math.pi * (doy - seasonal_peak_doy) / 365.0
                )
                day_steps_target = int(day_avg_steps * seasonal_factor)

            if trends.get("steps"):
                day_steps_target += round(_capped_drift(
                    trends["steps"], day_offset, _TREND_CAPS["steps"]))
            if (intent_days and obs_date.weekday() in intent_days
                    and obs_date not in rest_days):
                day_steps_target *= _INTENT_STEP_BOOST
            steps = max(0, int(rng.gauss(day_steps_target, day_steps_target * steps_noise)))
            if is_immobile and flare_cfg:
                step_fraction = flare_cfg.get("step_fraction", 0.12)
                steps = max(200, int(age_target * step_fraction * rng.uniform(0.8, 1.2)))
            if not is_immobile:
                if is_weekend:
                    # Weekend: more leisure walking (+10–25%) but with high variance
                    weekend_mult = rng.uniform(1.10, 1.25)
                    steps = max(sensors.get("step_min", 500), int(steps * weekend_mult))
            floor = floor_base + floor_rng.randint(0, floor_jitter)
            # Commuters may commute on a weekday rest day, so the floor holds.
            floor_applies = (obs_date not in rest_days
                             or (commuter and obs_date.weekday() < 5))
            if floor_applies and not is_immobile:
                steps = max(steps, floor)
            _add_obs(g, persona.id, wearable, obs_date, "steps", steps, "steps/day", ts)

        if "hr" in tracks:
            hr_bpm = max(40, int(rng.gauss(day_hr_base, sensors["hr_noise_sd"])))
            if is_flare_day and flare_cfg and primary_cond:
                hr_elevation_map = flare_cfg.get("hr_elevation_on_flare", {})
                hr_bpm += hr_elevation_map.get(primary_cond, 0)
            _add_obs(g, persona.id, wearable, obs_date, "resting_hr", hr_bpm, "bpm", ts)

        if "sleep" in tracks:
            sleep_floor   = sensors.get("sleep_floor_hours", 3.0)
            sleep_ceiling = sensors.get("sleep_ceiling_hours", 12.0)
            if trends.get("sleep_hours"):
                day_sleep_mean += _capped_drift(
                    trends["sleep_hours"], day_offset, _TREND_CAPS["sleep_hours"])
            sleep_h = round(max(1.0, rng.gauss(day_sleep_mean, day_sleep_sd)), 1)
            if is_flare_day and flare_cfg and primary_cond:
                flare_sleep_map = flare_cfg.get("sleep_hours_on_flare", {})
                if primary_cond in flare_sleep_map:
                    sleep_h = flare_sleep_map[primary_cond] + rng.gauss(0, 0.3)
                    sleep_h = round(max(1.0, min(14.0, sleep_h)), 1)
            if not is_immobile:
                if is_weekend:
                    # Social jet lag: weekends have later wake-up, same total hours
                    # Modelled as slight increase in total sleep (+15–45 min)
                    sleep_h = round(min(10.0, sleep_h + rng.uniform(0.25, 0.75)), 1)
            sleep_h = round(min(sleep_ceiling, max(sleep_floor, sleep_h)), 1)
            _add_obs(g, persona.id, wearable, obs_date, "sleep", sleep_h, "hours", ts)

    # Weekly smart scale — separate device
    scale_device = DATA[f"{persona.id}_scale"]
    g.add((person, PRIVPKG["usesDevice"], scale_device))
    g.add((scale_device, RDF.type, SOSA["Platform"]))
    g.add((scale_device, PRIVPKG["deviceModel"], Literal("Smart Scale", lang="en")))
    scale = add_sensor(g, persona.id, "scale", scale_device)

    scale_noise = sensors.get("scale_noise_kg", 0.3)
    gf = grounding_factors(persona)
    weigh_step = max(3, round(7 / gf.sensor_cadence))
    n_weigh_ins = max(1, days // weigh_step)
    for w in range(n_weigh_ins):
        weigh_date = base + datetime.timedelta(days=w * weigh_step)
        ts_scale   = f"{weigh_date.isoformat()}T07:30:00"
        weight_mean = persona.weight_kg
        if trends.get("weight_kg"):
            weight_mean += _capped_drift(
                trends["weight_kg"], w * weigh_step, _TREND_CAPS["weight_kg"])
        weight_obs = round(rng.gauss(weight_mean, scale_noise), 1)
        _add_obs(g, persona.id, scale, weigh_date, "weight",
                 weight_obs, "kg", ts_scale)
        bmi_obs = round(weight_obs / (persona.height_cm / 100) ** 2, 1)
        _add_obs(g, persona.id, scale, weigh_date, "bmi",
                 bmi_obs, "kg/m2", ts_scale)

    # Monthly home BP monitoring (hypertension personas only)
    if "hypertension" in persona.health_profiles or "blood_pressure" in tracks:
        cuff_device = DATA[f"{persona.id}_bp_cuff"]
        g.add((person, PRIVPKG["usesDevice"], cuff_device))
        g.add((cuff_device, RDF.type, SOSA["Platform"]))
        g.add((cuff_device, PRIVPKG["deviceModel"], Literal("Blood Pressure Cuff", lang="en")))
        bp_cuff = add_sensor(g, persona.id, "bp_cuff", cuff_device)
        bp_step = max(14, round(30 / gf.sensor_cadence))
        n_bp_windows = max(1, days // bp_step)
        for window in range(n_bp_windows):
            lab_date  = base + datetime.timedelta(days=window * bp_step)
            ts_lab    = f"{lab_date.isoformat()}T08:00:00"
            systolic  = round(rng.gauss(bp_mean, sensors["bp_systolic_sd"]))
            diastolic = round(rng.gauss(
                bp_mean * sensors["bp_diastolic_fraction"],
                sensors["bp_diastolic_sd"],
            ))
            _add_obs(g, persona.id, bp_cuff, lab_date, "blood_pressure_systolic",
                     systolic, "mmHg", ts_lab)
            _add_obs(g, persona.id, bp_cuff, lab_date, "blood_pressure_diastolic",
                     diastolic, "mmHg", ts_lab)


def add_sensor(g: Graph, persona_id: str, kind: str, platform):
    """A sosa:Sensor hosted by ``platform``; the observation maker."""
    sensor = DATA[f"{persona_id}_sensor_{kind}"]
    g.add((sensor, RDF.type, SOSA["Sensor"]))
    g.add((sensor, SOSA["isHostedBy"], platform))
    return sensor


def _add_obs(g: Graph, persona_id: str, sensor, obs_date, obs_type: str,
             value, unit: str, ts: str) -> None:
    obs_id = DATA[f"{persona_id}_obs_{obs_type}_{obs_date.isoformat()}"]
    if isinstance(value, bool):
        result = Literal(value, datatype=XSD.boolean)
    elif isinstance(value, int):
        result = Literal(value, datatype=XSD.integer)
    elif isinstance(value, float):
        result = Literal(value, datatype=XSD.decimal)
    else:
        result = Literal(str(value), datatype=XSD.string)
    g.add((obs_id,  SOSA["madeBySensor"], sensor))
    g.add((obs_id,  SOSA["hasFeatureOfInterest"], DATA[persona_id]))
    g.add((obs_id,  RDF.type, SOSA["Observation"]))
    g.add((obs_id,  SOSA["observedProperty"], PRIVPKG[obs_type]))
    g.add((obs_id,  SOSA["resultTime"], Literal(ts, datatype=XSD.dateTime)))
    # Typed calendar date next to the timestamp so date joins never need
    # SUBSTR() over the literal (paper Listing 1).
    g.add((obs_id,  PRIVPKG["resultDate"],
           Literal(obs_date.isoformat(), datatype=XSD.date)))
    g.add((obs_id,  SOSA["hasSimpleResult"], result))
    g.add((obs_id,  PRIVPKG["unit"], Literal(unit, datatype=XSD.string)))
