"""Generate health-domain triples from persona + narrative.

Design:
- private_truth: FHIR Condition nodes for ALL conditions (hidden)
- observed_pkg:  medication signals + appointments + health documents (visible)
- Appointment scheduling uses temporal.place_events_bursty() with
  condition-specific intervals (Synthea/clinical-guideline calibrated)
- Polypharmacy: each condition contributes its primary medication;
  age-based OTC supplements added for older personas
- All condition profiles, thresholds, and appointment parameters are read
  from persona.generation_config (generation.yaml)
"""
from __future__ import annotations

import csv
import datetime
import random
from functools import lru_cache
from pathlib import Path
from rdflib import BNode, Graph, Literal, RDF, RDFS, URIRef, XSD

from privpkg.fhir_coding import coding_code, fhir_coding  # noqa: F401  (re-exported: the one writer/reader)
from privpkg.namespaces import BACKGROUND, DATA, FHIR, SCHEMA, DPV, PRIVPKG, SOSA, specialty_iri
from privpkg.generator.personas import Persona
from privpkg.generator.sensors import add_sensor
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.iri import iri_slug
from privpkg.generator.realism import doc_named_date, medication_owner
from privpkg import calendar_rules
from privpkg.generator.policy import _window_envelope, emit_motivation, top_intent
from privpkg.generator.temporal import place_events_bursty

SNOMED_SYSTEM = "http://snomed.info/sct"
RXNORM_SYSTEM = "http://www.nlm.nih.gov/research/umls/rxnorm"
RXNORM_CSV = Path(__file__).resolve().parents[2] / "ontology" / "data" / "rxnorm_codes.csv"


def is_medical_appointment(g: Graph, node) -> bool:
    """A medical appointment is a schema:Event that names a schema:medicalSpecialty.

    Appointments are typed schema:Event only (the clinic is their schema:location);
    schema:MedicalClinic is reserved for the facility.
    """
    return ((node, RDF.type, SCHEMA["Event"]) in g
            and (node, SCHEMA["medicalSpecialty"], None) in g)


@lru_cache(maxsize=1)
def _rxnorm_table() -> dict[str, dict[str, str]]:
    with RXNORM_CSV.open(newline="", encoding="utf-8") as f:
        return {row["slug"]: row for row in csv.DictReader(f)}


def rxnorm_coding(slug: str) -> tuple[str, str]:
    """``(rxcui, display)`` of a drug slug from the committed RxNorm table; an unknown slug fails fast."""
    try:
        row = _rxnorm_table()[slug]
    except KeyError:
        raise KeyError(f"no RxNorm code for drug {slug!r} in {RXNORM_CSV}") from None
    return row["rxcui"], row["name"]


def medication_coding(g: Graph, node, slug: str) -> BNode:
    """RxNorm ingredient coding of a drug node (code and display from ontology/data/rxnorm_codes.csv)."""
    return fhir_coding(g, node, RXNORM_SYSTEM, *rxnorm_coding(slug))


# Lab tests required for specific conditions (quarterly monitoring)
_LAB_SCHEDULE: dict[str, list[dict]] = {
    "diabetes":       [{"name": "HbA1c",            "unit": "%",        "lo": 5.5,  "hi": 9.5},
                       {"name": "Fasting Glucose",   "unit": "mmol/L",   "lo": 4.5,  "hi": 12.0}],
    "hypertension":   [{"name": "Lipid Panel LDL",   "unit": "mmol/L",   "lo": 2.0,  "hi": 6.0},
                       {"name": "Creatinine",         "unit": "µmol/L",   "lo": 55.0, "hi": 130.0}],
    "hypothyroidism": [{"name": "TSH",               "unit": "mIU/L",    "lo": 0.3,  "hi": 8.0},
                       {"name": "Free T4",            "unit": "pmol/L",   "lo": 9.0,  "hi": 25.0}],
    "copd":           [{"name": "Spirometry FEV1",   "unit": "%predicted","lo": 30.0, "hi": 90.0}],
    "sleep_apnea":    [{"name": "AHI Score",         "unit": "events/h",  "lo": 5.0,  "hi": 45.0}],
    "depression":     [{"name": "PHQ-9 Score",       "unit": "score",     "lo": 2.0,  "hi": 22.0}],
    "anxiety":        [{"name": "GAD-7 Score",       "unit": "score",     "lo": 2.0,  "hi": 20.0}],
}


# Screening scores follow the condition phase: remission below the mild cut-off, an active episode at
# least moderate (PHQ-9 / GAD-7 bands: 5 mild, 10 moderate, 15 severe).
SCORE_BANDS: dict[str, dict[str, tuple[float, float]]] = {
    "PHQ-9 Score": {"remission": (1.0, 6.5), "active": (10.0, 22.0)},
    "GAD-7 Score": {"remission": (1.0, 6.0), "active": (10.0, 19.0)},
}


def condition_phases(persona: Persona) -> dict[int, list[tuple[datetime.date, datetime.date, str]]]:
    """(start, end, status) of the ConditionPhase chain per condition index, as private truth records it."""
    g = Graph()
    add_private_truth(g, persona)
    out = {}
    for i in range(len(persona.health_profiles)):
        rows = []
        for cp in g.objects(DATA[f"{persona.id}_condition_{i}"], PRIVPKG["hasConditionPhase"]):
            rows.append((datetime.date.fromisoformat(str(g.value(cp, SCHEMA["startDate"]))),
                         datetime.date.fromisoformat(str(g.value(cp, SCHEMA["endDate"]))),
                         str(g.value(cp, PRIVPKG["conditionStatus"]))))
        out[i] = sorted(rows)
    return out


def phase_on(phases, d: datetime.date) -> str | None:
    return next((st for s_, e_, st in phases if s_ <= d <= e_), None)


# Episodic conditions that cycle through active/remission phases
_EPISODIC_CONDITIONS = frozenset({"depression", "anxiety", "migraine"})

# Conditions that may trigger a sick-leave period
_SICK_LEAVE_CONDITIONS = frozenset({
    "depression", "anxiety", "copd", "chronic pain", "fibromyalgia", "migraine",
})

# Severity → clinical status probability weights
_SEVERITY_STATUS: dict[str, list[tuple[str, float]]] = {
    "mild":     [("active", 0.5), ("remission", 0.5)],
    "moderate": [("active", 0.7), ("remission", 0.3)],
    "severe":   [("active", 0.9), ("remission", 0.1)],
}


def _clinical_status(rng: random.Random, severity: str) -> str:
    choices = _SEVERITY_STATUS.get(severity, [("active", 0.8), ("remission", 0.2)])
    r = rng.random()
    cumul = 0.0
    for status, w in choices:
        cumul += w
        if r <= cumul:
            return status
    return "active"


def add_private_truth(g: Graph, persona: Persona) -> None:
    """Hidden fact: ALL conditions for this persona (not in observed PKG).

    Includes diagnosis date, FHIR onset/abatement, clinical status, severity,
    and treating physician link. Episodic conditions (depression, anxiety, migraine)
    get ConditionPhase N-ary nodes for each active/remission cycle.
    Serious conditions may also trigger SickLeave nodes.
    """
    gc        = persona.generation_config
    person    = DATA[persona.id]
    profiles  = gc.health["conditions"]
    rng       = random.Random(persona.seed + 50)
    anchor    = gc.timeline_anchor
    # The persona's own window, like every other domain (anchor + stagger offset);
    # onsets stay relative to the anchor.
    start     = anchor + datetime.timedelta(days=persona.appt_offset_days)
    end       = start + datetime.timedelta(days=gc.timeline_window)

    leaves: list[tuple] = []
    for i, condition_name in enumerate(persona.health_profiles):
        profile   = profiles[condition_name]
        condition = DATA[f"{persona.id}_condition_{i}"]

        # Diagnosis / onset: 1–8 years before timeline anchor
        years_ago = rng.randint(1, 8)
        onset_dt  = anchor - datetime.timedelta(days=years_ago * 365 + rng.randint(0, 90))

        # Severity skews to moderate — primary condition more likely severe than comorbidity
        severity_pool = ["mild", "moderate", "moderate", "severe"] if i == 0 \
                        else ["mild", "mild", "moderate", "moderate"]
        severity  = rng.choice(severity_pool)
        cl_status = _clinical_status(rng, severity)
        if condition_name in gc.realism.get("chronic_conditions", []):
            cl_status = "active"   # treated for life: a controlled chronic condition stays active

        g.add((person, PRIVPKG["hasCondition"], condition))
        g.add((condition, RDF.type,     FHIR["Condition"]))
        fhir_coding(g, condition, SNOMED_SYSTEM, profile["snomed"], profile["label"])
        g.add((condition, RDFS.label,   Literal(profile["label"], lang="en")))
        g.add((condition, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        onset_iso = onset_dt.isoformat() if hasattr(onset_dt, "isoformat") else str(onset_dt)
        g.add((condition, PRIVPKG["diagnosisDate"],
               Literal(onset_iso[:10], datatype=XSD.date)))
        # FHIR temporal properties
        g.add((condition, PRIVPKG["onsetDate"],
               Literal(onset_iso[:10], datatype=XSD.date)))
        g.add((condition, PRIVPKG["conditionStatus"],
               Literal(cl_status, datatype=XSD.string)))
        g.add((condition, PRIVPKG["severityLevel"],
               Literal(severity, datatype=XSD.string)))
        # Treating physician (doctor contact already registered in the contact graph)
        doctor_uri = DATA[f"{persona.id}_contact_doctor"]
        g.add((condition, PRIVPKG["treatedBy"], doctor_uri))

        # ── ConditionPhase nodes for episodic conditions ──────────────────────
        phases = None
        if condition_name in _EPISODIC_CONDITIONS:
            phases = _emit_condition_phases(g, person, condition, persona.id, i,
                                            condition_name, onset_dt, end, rng, cl_status)

        # ── SickLeave for serious conditions ──────────────────────────────────
        if condition_name in _SICK_LEAVE_CONDITIONS and severity in ("moderate", "severe"):
            periods = _sick_leave_periods(start, end, rng, sick_leave_cfg=gc.health.get("sick_leave"))
            leaves += [(i, condition_name, s_, e_) for s_, e_ in _in_active_phase(periods, phases, start)]

    # Sick leaves: none without work; overlapping or adjacent leaves are one leave.
    if persona.archetype not in gc.realism.get("no_sick_leave_archetypes", []):
        gap = datetime.timedelta(days=gc.realism.get("sick_leave_merge_gap_days", 2))
        merged: list[list] = []
        for cond_idx, name, s_, e_ in sorted(leaves, key=lambda x: x[2]):
            if merged and s_ <= merged[-1][3] + gap:
                merged[-1][3] = max(merged[-1][3], e_)
            else:
                merged.append([cond_idx, name, s_, e_])
        per_cond: dict[int, int] = {}
        for cond_idx, name, s_, e_ in merged:
            k = per_cond.get(cond_idx, 0)
            per_cond[cond_idx] = k + 1
            sl_node = DATA[f"{persona.id}_sickleave_{cond_idx}_{k}"]
            g.add((person,   PRIVPKG["hasSickLeave"], sl_node))
            g.add((sl_node,  RDF.type, PRIVPKG["SickLeave"]))
            g.add((sl_node,  PRIVPKG["sickLeaveReason"], Literal(name, datatype=XSD.string)))
            g.add((sl_node,  SCHEMA["startDate"], Literal(s_.isoformat(), datatype=XSD.date)))
            g.add((sl_node,  SCHEMA["endDate"], Literal(e_.isoformat(), datatype=XSD.date)))


def _emit_condition_phases(
    g: Graph,
    person,
    condition,
    persona_id: str,
    cond_idx: int,
    condition_name: str,
    onset_dt: datetime.date,
    timeline_end: datetime.date,
    rng: random.Random,
    final_status: str = "active",
) -> None:
    """Emit the active/remission ConditionPhase chain of an episodic condition.

    The chain is contiguous from the onset to the window end, and its last phase has the condition's
    status. The recent phases (up to five) have condition-specific durations; the first phase, from the
    onset, is the initial active episode and covers the remaining years.
    """
    _PHASE_PARAMS: dict[str, tuple[int, int, int, int]] = {
        # condition: (min_active, max_active, min_remission, max_remission)
        "depression": (60,  180, 90,  365),
        "anxiety":    (30,  120, 60,  270),
        "migraine":   (14,  45,  30,  120),
    }
    min_act, max_act, min_rem, max_rem = _PHASE_PARAMS.get(
        condition_name, (45, 120, 60, 180))

    phases: list[tuple[datetime.date, datetime.date, str]] = []   # newest first
    cur_end, status = timeline_end, final_status
    for _ in range(5):
        days = rng.randint(min_act, max_act) if status == "active" else rng.randint(min_rem, max_rem)
        start = max(onset_dt, cur_end - datetime.timedelta(days=days))
        phases.append((start, cur_end, status))
        if start == onset_dt:
            break
        cur_end, status = start, ("remission" if status == "active" else "active")
    first_start, first_end, first_status = phases[-1]
    if first_start > onset_dt:
        if first_status == "active":
            phases[-1] = (onset_dt, first_end, "active")
        else:
            phases.append((onset_dt, first_start, "active"))

    for phase_idx, (phase_start, phase_end, st) in enumerate(reversed(phases)):
        cp_node = DATA[f"{persona_id}_condphase_{cond_idx}_{phase_idx}"]
        g.add((condition, PRIVPKG["hasConditionPhase"], cp_node))
        g.add((cp_node, RDF.type, PRIVPKG["ConditionPhase"]))
        g.add((cp_node, PRIVPKG["conditionStatus"], Literal(st, datatype=XSD.string)))
        g.add((cp_node, SCHEMA["startDate"],
               Literal(phase_start.isoformat(), datatype=XSD.date)))
        g.add((cp_node, SCHEMA["endDate"],
               Literal(phase_end.isoformat(), datatype=XSD.date)))
    return list(reversed(phases))


def _in_active_phase(periods, phases, window_start: datetime.date):
    """Sick leaves moved into an active phase of the condition (a leave in remission is moved to the
    nearest active phase in the window, shortened to fit; without one it is dropped)."""
    if phases is None:
        return periods
    active = [(max(s, window_start), e) for s, e, st in phases if st == "active" and e > window_start]
    out = []
    for s_, e_ in periods:
        if any(a <= s_ and e_ <= b for a, b in active):
            out.append((s_, e_))
            continue
        if not active:
            continue
        a, b = min(active, key=lambda ab: abs((ab[0] - s_).days))
        length = min((e_ - s_).days, (b - a).days)
        if length >= 1:
            out.append((a, a + datetime.timedelta(days=length)))
    return out


def _sick_leave_periods(
    timeline_start: datetime.date,
    timeline_end: datetime.date,
    rng: random.Random,
    sick_leave_cfg: dict | None = None,
) -> list[tuple[datetime.date, datetime.date]]:
    """Sick-leave periods of one serious episodic condition (private truth).

    Episode count and duration come from ``health.sick_leave`` in
    generation.yaml, calibrated against Austrian social-insurance figures (9.1
    days per case, 14.7 days per employed person per year).
    """
    cfg      = sick_leave_cfg or {}
    lo_n, hi_n = cfg.get("episodes_per_condition", [1, 2])
    lo_d, hi_d = cfg.get("duration_days", [3, 15])
    n_leaves = rng.randint(lo_n, hi_n)
    window   = max((timeline_end - timeline_start).days - 90, 90)
    out = []
    for _ in range(n_leaves):
        leave_start = timeline_start + datetime.timedelta(days=rng.randint(30, window))
        out.append((leave_start, leave_start + datetime.timedelta(days=rng.randint(lo_d, hi_d))))
    return out


def condition_statuses(persona: Persona) -> dict[str, str]:
    """Clinical status per condition name, as ``add_private_truth`` records it."""
    g = Graph()
    add_private_truth(g, persona)
    return {name: str(g.value(DATA[f"{persona.id}_condition_{i}"], PRIVPKG["conditionStatus"]))
            for i, name in enumerate(persona.health_profiles)}


def add_observed_signals(g: Graph, persona: Persona,
                         narrative: PersonaNarrative,
                         blocked_ranges: list | None = None,
                         clinic_iri: URIRef | None = None,
                         policy=None,
                         clinics: dict | None = None,
                         priv: Graph | None = None) -> None:
    """Observable signals for all conditions: medications, appointments, health document.

    Appointment count scales with:
    - condition severity / follow-up frequency (condition profile)
    - age: multiplier from generation.yaml health.age_appointment_multipliers
    - obesity: BMI > threshold adds a nutritionist/bariatric appointment
    All adults get an annual GP wellness check.

    ``blocked_ranges`` (trips) are honoured: no appointment lands inside them;
    one that cannot be placed on an open, unblocked day is dropped.

    ``policy`` times the wellness and condition appointments to the window of its
    top-priority health intent (hours only: counts and dates are unchanged);
    ``priv`` receives the motivatedBy edges of the motivated appointments.
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 500)

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    health    = gc.health
    profiles  = health["conditions"]
    age_mults = health.get("age_appointment_multipliers", {})

    if persona.age >= 65:
        age_mult = age_mults.get("age_65_plus", 1.4)
    elif persona.age >= 50:
        age_mult = age_mults.get("age_50_to_65", 1.2)
    else:
        age_mult = age_mults.get("under_50", 1.0)

    placed: list[tuple[datetime.datetime, datetime.datetime]] = []

    intent   = top_intent(policy, "health")
    envelope = _window_envelope(intent.time_window) if intent else None

    def _motivate(appt, moved: bool, condition: bool = False) -> None:
        """Only an appointment whose timing the policy envelope moved is motivated."""
        if priv is not None and intent is not None and moved and (
                not condition or intent.key == "health_checkup"):
            emit_motivation(priv, appt, intent.source_iri)

    def _bursty(*args, **kw):
        """place_events_bursty with the envelope, plus per-item flags: did the envelope
        change that draw versus the neutral one? (the rng state is restored in between)"""
        if envelope is None:
            return place_events_bursty(*args, **kw), None
        state = rng.getstate()
        base = place_events_bursty(*args, hour_envelope=None, **kw)
        rng.setstate(state)
        real = place_events_bursty(*args, hour_envelope=envelope, **kw)
        return real, [j >= len(base) or base[j] != dt for j, dt in enumerate(real)]

    doctor_iri = DATA[f"{persona.id}_contact_doctor"]

    def _link_appt(appt, doctor: bool, specialty: str | None = None) -> None:
        """Place the appointment at the specialty's clinic (``clinics``: specialty -> IRI), else at
        ``clinic_iri`` (the GP practice); wellness checks involve the doctor."""
        where = (clinics or {}).get(specialty) or clinic_iri
        if where is not None:
            g.add((appt, SCHEMA["location"], where))
            # Support forward traversal from the hosting clinic to its appointments.
            g.add((where, SCHEMA["event"], appt))
        if doctor:
            g.add((appt, PRIVPKG["involvesEntity"], doctor_iri))

    def _free_slot(dt, duration_min):
        """``dt``, or the first +15 min shift (max 8, within doctor hours, same
        day) that overlaps no placed appointment; None if there is none."""
        span = datetime.timedelta(minutes=duration_min)
        if not calendar_rules.overlaps(placed, dt, dt + span):
            return dt
        hours = calendar_rules.day_hours(persona.country_code, "doctor", dt.date())
        for k in range(1, 9):
            cand = dt + datetime.timedelta(minutes=15 * k)
            if cand.date() != dt.date() or cand + span > datetime.datetime.combine(
                    dt.date(), datetime.time.max):
                return None
            if isinstance(hours, tuple) and not (
                    hours[0] <= cand.time() and (cand + span).time() <= hours[1]
                    and (cand + span).date() == dt.date()):
                continue
            if not calendar_rules.overlaps(placed, cand, cand + span):
                return cand
        return None

    def _on_doctor_days(datetimes, duration_min, moved=None):
        """Move appointments to open, unblocked doctor days and clear of earlier
        appointments (placement order); drop those with no such slot or pushed
        past the timeline. Consumes no rng."""
        out = []
        flags = []
        for n, dt in enumerate(datetimes):
            was_moved = bool(moved[n]) if moved else False
            dt = calendar_rules.shift_into_open(persona.country_code, "doctor", dt,
                                                blocked_ranges=blocked_ranges)
            if dt is None or dt.date() > end_date:
                continue
            dt = _free_slot(dt, duration_min)
            if dt is None:
                continue
            placed.append((dt, dt + datetime.timedelta(minutes=duration_min)))
            out.append(dt)
            flags.append(was_moved)
        _on_doctor_days.flags = flags
        return out

    owner = medication_owner(persona.health_profiles, profiles, gc.realism)
    for i, condition_name in enumerate(persona.health_profiles):
        profile      = profiles[condition_name]
        specialty_uri = specialty_iri(profile["specialty"])
        duration_min  = profile.get("appointment_duration_minutes", 60)

        # --- Medication: one drug per class (a condition sharing an earlier drug's class takes it) ---
        if owner[i] == i:
            med = DATA[f"{persona.id}_medication_{i}"]
            g.add((person, PRIVPKG["hasMedication"], med))
            g.add((med, RDF.type,     FHIR["Medication"]))
            g.add((med, RDFS.label,   Literal(profile["rx_label"], lang="en")))
            medication_coding(g, med, profile["rx_code"])
            g.add((med, PRIVPKG["medicationConcept"], BACKGROUND[profile["rx_code"]]))  # drug node in background_kg

        # --- Appointments: bursty, age-scaled ---
        lo, hi  = profile["n_appts_range"]
        n_appts = max(lo, round(rng.randint(lo, hi) * age_mult))
        appt_names = profile["appt_names"]
        raw, moved = _bursty(
            rng, n_appts, start_date, end_date,
            event_type="medical", blocked_ranges=blocked_ranges,
            mean_interval_days=float(profile["mean_appt_interval_days"]))
        datetimes  = _on_doctor_days(raw, duration_min, moved)
        flags = _on_doctor_days.flags
        for j, dt in enumerate(datetimes):
            end_dt = dt + datetime.timedelta(minutes=duration_min)
            appt   = DATA[f"{persona.id}_appt_{i}_{j}"]
            g.add((appt, SCHEMA["attendee"], person))
            g.add((person, PRIVPKG["hasEvent"], appt))
            g.add((appt, RDF.type, SCHEMA["Event"]))
            g.add((appt, SCHEMA["name"],
                   Literal(appt_names[j % len(appt_names)], lang="en")))
            g.add((appt, SCHEMA["startDate"],
                   Literal(dt.isoformat(), datatype=XSD.dateTime)))
            g.add((appt, SCHEMA["endDate"],
                   Literal(end_dt.isoformat(), datatype=XSD.dateTime)))
            g.add((appt, SCHEMA["medicalSpecialty"], specialty_uri))
            _link_appt(appt, doctor=False, specialty=profile["specialty"])   # the doctor contact is the GP
            _motivate(appt, flags[j], condition=True)

    # --- Annual GP wellness check ---
    n_wellness = (health.get("annual_wellness_checks_age_65_plus", 2)
                  if persona.age >= 65
                  else health.get("annual_wellness_checks_default", 1))
    gf = grounding_factors(persona)
    # Limit: with a base of 1 (under 65) round(1 * <=1.3) == 1, so the neuroticism
    # lever only bites for personas aged 65+ (base 2).
    n_wellness = max(1, round(n_wellness * gf.appointments))
    wellness_names   = health.get("wellness_appt_names", {})
    wellness_dur     = health.get("wellness_appointment_duration_minutes", 20)
    default_label    = wellness_names.get("default", "GP – Annual Wellness Check")
    senior_label     = wellness_names.get("senior",  "GP – Senior Health Review")

    raw, moved = _bursty(
        rng, n_wellness, start_date, end_date,
        event_type="medical", mean_interval_days=180.0,
        blocked_ranges=blocked_ranges)
    wellness_dates = _on_doctor_days(raw, wellness_dur, moved)
    wflags = _on_doctor_days.flags
    for k, dt in enumerate(wellness_dates):
        end_dt = dt + datetime.timedelta(minutes=wellness_dur)
        appt   = DATA[f"{persona.id}_wellness_{k}"]
        label  = senior_label if (k > 0 and persona.age >= 65) else default_label
        g.add((appt, SCHEMA["attendee"], person))
        g.add((person, PRIVPKG["hasEvent"], appt))
        g.add((appt, RDF.type, SCHEMA["Event"]))
        g.add((appt, SCHEMA["name"],         Literal(label, lang="en")))
        g.add((appt, SCHEMA["startDate"],    Literal(dt.isoformat(), datatype=XSD.dateTime)))
        g.add((appt, SCHEMA["endDate"],      Literal(end_dt.isoformat(), datatype=XSD.dateTime)))
        g.add((appt, SCHEMA["medicalSpecialty"], SCHEMA["PrimaryCare"]))
        _link_appt(appt, doctor=True)
        _motivate(appt, wflags[k])

    # --- Nutritionist for obese personas with metabolic conditions ---
    bmi_thresh     = health.get("obesity_bmi_threshold",      30)
    high_bmi_thresh = health.get("high_obesity_bmi_threshold", 35)
    metabolic_conds = health.get("obesity_metabolic_conditions", ["diabetes", "hypertension"])
    nutri_name      = health.get("nutritionist_appt_name",
                                 "Dietitian – Weight Management Consultation")
    nutri_dur       = health.get("nutritionist_appointment_duration_minutes", 45)

    if persona.bmi >= bmi_thresh and any(c in persona.health_profiles
                                          for c in metabolic_conds):
        n_nutri = 2 if persona.bmi >= high_bmi_thresh else 1
        n_nutri = max(1, round(n_nutri * gf.appointments))
        nutri_dates = _on_doctor_days(place_events_bursty(
            rng, n_nutri, start_date, end_date,
            event_type="medical", mean_interval_days=120.0,
            blocked_ranges=blocked_ranges,
        ), nutri_dur)
        for k, dt in enumerate(nutri_dates):
            end_dt = dt + datetime.timedelta(minutes=nutri_dur)
            appt   = DATA[f"{persona.id}_nutritionist_{k}"]
            g.add((appt, SCHEMA["attendee"], person))
            g.add((person, PRIVPKG["hasEvent"], appt))
            g.add((appt, RDF.type, SCHEMA["Event"]))
            g.add((appt, SCHEMA["name"],      Literal(nutri_name, lang="en")))
            g.add((appt, SCHEMA["startDate"], Literal(dt.isoformat(), datatype=XSD.dateTime)))
            g.add((appt, SCHEMA["endDate"],   Literal(end_dt.isoformat(), datatype=XSD.dateTime)))
            g.add((appt, SCHEMA["medicalSpecialty"], SCHEMA["DietNutrition"]))
            _link_appt(appt, doctor=False, specialty="DietNutrition")

    # Medication refill nodes are emitted by finance.add_medication_refills,
    # which owns the (travel-shifted, jittered) refill schedule. A second
    # fixed-cadence series used to be emitted here onto the SAME node IRIs,
    # leaving each refill node with a synthpkg:refillDate that contradicted its
    # own shifted schema:orderDate - which silently broke SC4 once the metric
    # measured refills proper. Single source of truth now: finance.

    # --- Lab test results (quarterly for conditions that require monitoring) ---
    _phases = condition_phases(persona) if any(
        t["name"] in SCORE_BANDS for c in persona.health_profiles for t in _LAB_SCHEDULE.get(c, [])) else {}
    lab_sensor = None
    lab_n = 0       # per-persona counter: the IRI must not reveal the condition a lab monitors
    for i, condition_name in enumerate(persona.health_profiles):
        lab_tests = _LAB_SCHEDULE.get(condition_name, [])
        for lt_idx, test in enumerate(lab_tests):
            test_date = start_date
            q_idx = 0
            while test_date <= end_date:
                lab_n += 1
                obs = DATA[f"{persona.id}_labobs_{lab_n:05d}"]
                lo, hi = test["lo"], test["hi"]
                status = phase_on(_phases.get(i, []), test_date) if test["name"] in SCORE_BANDS else None
                if status in SCORE_BANDS.get(test["name"], {}):
                    lo, hi = SCORE_BANDS[test["name"]][status]     # the score follows the phase
                result_val = round(rng.uniform(lo, hi), 2)
                if lab_sensor is None:        # one lab, one sensor, minted on the first result
                    lab = DATA[f"{persona.id}_lab"]
                    g.add((lab, RDF.type, SOSA["Platform"]))
                    g.add((lab, SCHEMA["name"], Literal("Clinical laboratory", lang="en")))
                    lab_sensor = add_sensor(g, persona.id, "lab", lab)
                g.add((obs, RDF.type, SOSA["Observation"]))
                g.add((obs, SOSA["madeBySensor"], lab_sensor))
                g.add((obs, SOSA["hasFeatureOfInterest"], person))
                g.add((obs, SOSA["observedProperty"],
                       PRIVPKG[test["name"].replace(" ", "_")]))
                g.add((obs, SOSA["hasSimpleResult"],
                       Literal(str(result_val), datatype=XSD.decimal)))
                g.add((obs, SOSA["resultTime"],
                       Literal(f"{test_date.isoformat()[:10]}T08:00:00", datatype=XSD.dateTime)))
                g.add((obs, PRIVPKG["resultDate"],
                       Literal(test_date.isoformat()[:10], datatype=XSD.date)))
                g.add((obs, PRIVPKG["unit"],
                       Literal(test["unit"], datatype=XSD.string)))
                g.add((obs, SCHEMA["name"],
                       Literal(test["name"], lang="en")))
                test_date = test_date + datetime.timedelta(days=91)  # quarterly
                q_idx += 1

    # --- OTC polypharmacy for older personas ---
    for otc in health.get("otc_supplements", []):
        if persona.age >= otc["min_age"]:
            otc_node = DATA[f"{persona.id}_otc_{otc['rx_code']}"]
            g.add((person, PRIVPKG["hasMedication"], otc_node))
            g.add((otc_node, RDF.type,     FHIR["Medication"]))
            g.add((otc_node, RDFS.label,   Literal(otc["rx_label"], lang="en")))
            medication_coding(g, otc_node, otc["rx_code"])
            g.add((otc_node, PRIVPKG["medicationConcept"], BACKGROUND[otc["rx_code"]]))
            g.add((otc_node, PRIVPKG["medicationNote"],
                   Literal(otc["condition_hint"], datatype=XSD.string)))

    # --- Health document — use narrative for first/primary condition ---
    health_doc = narrative.health_doc
    doc = DATA[f"{persona.id}_health_doc"]
    g.add((person, SCHEMA["owns"], doc))
    g.add((doc, RDF.type,       SCHEMA["DigitalDocument"]))
    g.add((doc, SCHEMA["name"], Literal(
        health_doc.get("filename", f"{persona.health_profile}_log.txt"), lang="en")))
    g.add((doc, SCHEMA["about"], Literal(
        health_doc.get("about", persona.health_profile), lang="en")))
    named = doc_named_date(health_doc.get("filename", ""))   # not before the month its name states
    doc_date = named if named is not None and start_date <= named <= end_date else start_date
    g.add((doc, SCHEMA["dateModified"],
           Literal(doc_date.isoformat()[:10], datatype=XSD.date)))
    g.add((doc, PRIVPKG["documentSensitivity"],
           Literal("confidential", datatype=XSD.string)))
