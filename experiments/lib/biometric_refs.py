"""Reference biometric models (the literature-calibrated parametric targets).

These mirror the generator's own model means/sds (privpkg/generator/sensors.py and
personas.py, parameterised in generation.yaml) so RQ3 can test whether the realized
(sampled + clipped + composed) distributions are consistent with the parametric
targets the models claim to calibrate to.

HONEST CAVEAT (stated in the RESULTS): the "reference" here is the model's own
parameterisation, itself drawn from cited sources (NHANES anthropometrics; Franklin
et al. 2001 systolic BP; Tuomilehto et al. 2001 HbA1c). It is NOT independent
held-out microdata. RQ3 therefore tests calibration *fidelity* — does the generator
output follow its stated parametric model — not validation against real people.
"""
from __future__ import annotations

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG

_B = DEFAULT_GEN_CONFIG.biometrics
_S = DEFAULT_GEN_CONFIG.sensors


def bmi_target(age: int, health_profiles: list[str], bmi_scale: float = 1.0) -> tuple[float, float]:
    """Model (mean, sd) for BMI — mirrors personas._sample_weight."""
    bmi_by_cond = _B.get("bmi_by_condition", {})
    healthy = bmi_by_cond.get("_healthy", {"mean": 24.5, "sd": 4.0})
    pairs = [
        (bmi_by_cond[c]["mean"], bmi_by_cond[c]["sd"]) if c in bmi_by_cond
        else (healthy["mean"], healthy["sd"])
        for c in health_profiles
    ] or [(healthy["mean"], healthy["sd"])]
    mean = sum(m for m, _ in pairs) / len(pairs)
    sd = max(s for _, s in pairs)
    grad = _B.get("bmi_age_gradient_per_decade", 0.5)
    start = _B.get("bmi_age_gradient_start_age", 25)
    max_d = _B.get("bmi_age_gradient_max_decade_delta", 3.5)
    decades = min(max_d, max(0.0, (age - start) / 10.0))
    mean = (mean + grad * decades) * bmi_scale
    return mean, sd


def systolic_bp_target(age: int, bmi: float, has_hypertension: bool) -> tuple[float, float]:
    """Model (mean, sd) for systolic BP — mirrors sensors._bp_systolic_mean (Franklin 2001)."""
    if has_hypertension:
        base = (_S["bp_hypertension_base"]
                + max(0.0, (bmi - 30) * _S["bp_hypertension_bmi_penalty_per_unit"]))
        mean = min(_S["bp_hypertension_max"], base)
    else:
        base = _S["bp_normal_base"] + _S["bp_age_gradient_per_year"] * max(0, age - 25)
        mean = min(_S["bp_normotensive_max"], base)
    return mean, _S.get("bp_systolic_sd", 8)


def steps_age_bracket_mean(age: int) -> float:
    """Reference daily-step mean by age (NHANES-calibrated steps_by_age)."""
    for entry in _S.get("steps_by_age", []):
        if age <= entry["max_age"]:
            return entry["mean"]
    return _S["steps_by_age"][-1]["mean"]


def steps_target_mean(age: int, health_profiles: list[str]) -> float:
    """Calibrated daily-step target = NHANES age baseline x condition multipliers
    (product), mirroring sensors.add_sensor_observations. Seasonal modulation is
    a mean-zero sinusoid over a full year, so it does not shift the long-run mean.
    """
    base = steps_age_bracket_mean(age)
    mult = 1.0
    for c in (health_profiles or []):
        mult *= _S.get("step_condition_multipliers", {}).get(c, 1.0)
    return max(_S.get("step_min", 500), base * mult)


# Conditions used by the sensor models to flag hypertension / diabetes.
def has_condition(health_profiles: list[str], name: str) -> bool:
    return name in (health_profiles or [])
