"""
Life phase modeling for temporal evolution of persona PKGs.

A LifePhase is a temporally bounded period of stable configuration:
same employer, home city, and social circle. Phase boundaries correspond
to major life events (job change, relocation, health event).

Current scope (MVP): single phase per persona covering the full generation
window. The phase emits LifePhase (a bio:Event node dated by schema:startDate/endDate) and
schema:EmployeeRole nodes into observed_pkg, providing the temporal backbone
for PersonalRelationship nodes emitted by contacts.py.

Multi-track temporal modeling covers six independent life tracks:
  - Career (employer, job title, career level)
  - Relationship status (single / partnered / married / divorced / bereaved)
  - Parental status (dependent children with birth years)
  - Housing (city, tenure type)
  - Education (degree, institution, field)
  - Life events (discrete milestones that trigger phase changes)

All tracks are emitted into observed_pkg (inferred signals) except
relationship status which goes into private_truth (sensitive).
"""
from __future__ import annotations

import datetime
import random
from dataclasses import dataclass, field
from typing import Optional

from rdflib import Graph, Literal, RDF, XSD

from privpkg.namespaces import BIO, DATA, LLMP, SCHEMA, PRIVPKG


# ── Dataclasses ───────────────────────────────────────────────────────────────

@dataclass
class LifePhase:
    """A temporally bounded period of stable life configuration."""
    ordinal: int                         # 1-based ordering within the persona's timeline
    phase_type: str                      # initial | post_job_change | post_relocation | post_health_event
    start_date: datetime.date
    end_date: datetime.date | None       # None = open-ended (current phase)
    employer: str                        # employer name for this phase
    job_title: str                       # role/title for this phase
    home_city: str                       # city of residence
    work_city: str                       # city of work (may differ from home_city)


@dataclass
class LifeTimeline:
    """Ordered sequence of LifePhases covering a persona's full generation window."""
    phases: list[LifePhase] = field(default_factory=list)

    @property
    def current_phase(self) -> LifePhase | None:
        """The open-ended phase (no end_date), i.e. the current configuration."""
        for ph in reversed(self.phases):
            if ph.end_date is None:
                return ph
        return self.phases[-1] if self.phases else None

    def phase_node_id(self, persona_id: str, ordinal: int) -> str:
        return f"{persona_id}_phase_{ordinal}"


# ── Builder ───────────────────────────────────────────────────────────────────

def build_single_phase_timeline(persona, narrative) -> LifeTimeline:
    """Build a single-phase timeline covering the full generation window."""
    anchor = persona.generation_config.timeline_anchor
    start: datetime.date = anchor.date() if hasattr(anchor, "date") else anchor

    work_city = getattr(persona, "work_city", None) or persona.city or ""

    phase = LifePhase(
        ordinal=1,
        phase_type="initial",
        start_date=start,
        end_date=None,
        employer=persona.employer or "",
        job_title=persona.job_title or "",
        home_city=persona.city or "",
        work_city=work_city,
    )
    return LifeTimeline(phases=[phase])


def build_multi_phase_timeline(persona, narrative) -> LifeTimeline:
    """Build a multi-phase timeline driven by narrative life_events.

    A job_change event creates a phase boundary:
      Phase 1 (initial):         timeline start → event date  (prior employer, generic placeholder)
      Phase 2 (post_job_change): event date     → end         (current persona.employer / job_title)

    Rationale: the persona object represents the *current* state, so
    persona.employer/job_title are the post-change values.  The pre-change
    role is unknown at generation time — EmployeeRole nodes for phase 1 carry
    placeholder labels that signal the gap to downstream consumers.

    Falls back to build_single_phase_timeline when no job_change event exists.
    """
    life_events = getattr(narrative, "life_events", None) or []
    job_changes  = [e for e in life_events if e.get("type") == "job_change"]

    if not job_changes:
        return build_single_phase_timeline(persona, narrative)

    anchor = persona.generation_config.timeline_anchor
    start: datetime.date = anchor.date() if hasattr(anchor, "date") else anchor
    window_days  = persona.generation_config.timeline_window
    end: datetime.date   = start + datetime.timedelta(days=window_days)
    work_city    = getattr(persona, "work_city", None) or persona.city or ""

    # Use the earliest job_change (timelines normally have at most one)
    ev          = min(job_changes, key=lambda e: e.get("date_offset_days", 0))
    offset_days = int(ev.get("date_offset_days", window_days // 2))
    change_date = start + datetime.timedelta(days=offset_days)

    # Both phases need at least 14 days so calendar / sensor generators have data
    min_boundary = start + datetime.timedelta(days=14)
    max_boundary = end   - datetime.timedelta(days=14)
    change_date  = max(min_boundary, min(change_date, max_boundary))

    phase1 = LifePhase(
        ordinal=1,
        phase_type="initial",
        start_date=start,
        end_date=change_date,
        employer="Previous Employer",
        job_title="Previous Position",
        home_city=persona.city or "",
        work_city=work_city,
    )
    phase2 = LifePhase(
        ordinal=2,
        phase_type="post_job_change",
        start_date=change_date,
        end_date=None,
        employer=persona.employer or "",
        job_title=persona.job_title or "",
        home_city=persona.city or "",
        work_city=work_city,
    )
    return LifeTimeline(phases=[phase1, phase2])


# ── RDF emitter ───────────────────────────────────────────────────────────────

def emit_life_timeline(
    g_observed: Graph,
    g_private: Graph,
    persona,
    timeline: LifeTimeline,
) -> None:
    """
    Write LifePhase and schema:EmployeeRole nodes into g_observed (and the
    current-position link into both graphs).

    PersonalRelationship nodes are emitted by contacts.py (which holds
    the contact registry) using the phase nodes built here.

    LifePhase nodes carry ``schema:startDate`` / ``schema:endDate``, like the
    housing, education and relationship-status phases.

    schema:EmployeeRole follows the schema.org N-ary role pattern:
      person → hasEmploymentRole → EmployeeRole → worksFor → Organization
    The current role is also the persona's ``llmp:hasCareerPosition`` and a
    ``bio:Position``.
    """
    person = DATA[persona.id]

    for phase in timeline.phases:
        phase_id   = timeline.phase_node_id(persona.id, phase.ordinal)
        phase_node = DATA[phase_id]

        # ── LifePhase ──────────────────────────────
        g_observed.add((person, LLMP["hasLifeEvent"], phase_node))
        g_observed.add((phase_node, RDF.type, PRIVPKG["LifePhase"]))
        g_observed.add((phase_node, PRIVPKG["phaseOrdinal"],
                        Literal(phase.ordinal, datatype=XSD.integer)))
        g_observed.add((phase_node, PRIVPKG["phaseType"],
                        Literal(phase.phase_type, datatype=XSD.string)))

        g_observed.add((phase_node, SCHEMA["startDate"],
                        Literal(phase.start_date.isoformat(), datatype=XSD.date)))
        if phase.end_date is not None:
            g_observed.add((phase_node, SCHEMA["endDate"],
                            Literal(phase.end_date.isoformat(), datatype=XSD.date)))

        # ── schema:EmployeeRole ───────────────────────────────────────────────
        if phase.employer:
            role_node = DATA[f"{persona.id}_employment_{phase.ordinal}"]
            org_node  = DATA[f"org_{_slug(phase.employer)[:28]}"]

            g_observed.add((person,    PRIVPKG["hasEmploymentRole"], role_node))
            g_observed.add((role_node, RDF.type, SCHEMA["EmployeeRole"]))
            g_observed.add((role_node, SCHEMA["employee"], person))
            g_observed.add((role_node, SCHEMA["worksFor"], org_node))
            g_observed.add((org_node,  RDF.type, SCHEMA["Organization"]))
            g_observed.add((org_node,  SCHEMA["name"],
                            Literal(phase.employer, lang="en")))
            if persona.employer_type == "self_employed" and phase.employer == persona.employer:
                # the persona's own business
                g_observed.add((org_node, SCHEMA["founder"], person))

            if phase.job_title:
                g_observed.add((role_node, SCHEMA["roleName"],
                                Literal(phase.job_title, lang="en")))

            g_observed.add((role_node, SCHEMA["startDate"],
                            Literal(phase.start_date.isoformat(), datatype=XSD.date)))
            if phase.end_date is not None:
                g_observed.add((role_node, SCHEMA["endDate"],
                                Literal(phase.end_date.isoformat(), datatype=XSD.date)))

            if phase.end_date is None:
                # The current role is the persona's LLMP career position (one
                # node, one fact). The link is identity: it goes in both graphs.
                g_observed.add((role_node, RDF.type, BIO["Position"]))
                for g in (g_observed, g_private):
                    g.add((person, LLMP["hasCareerPosition"], role_node))

            # Link role node to its LifePhase for cross-navigation
            g_observed.add((role_node, PRIVPKG["introducedIn"], phase_node))


def _slug(s: str) -> str:
    import re
    return re.sub(r"[^a-z0-9_]", "_", s.lower())[:32]


# ── Multi-track temporal dataclasses ──────────────────────────────────────────

@dataclass
class RelationshipStatusPeriod:
    """A bounded window of a person's romantic/domestic relationship status."""
    status: str                          # single|partnered|married|civil_partnership|divorced|separated|bereaved
    start_date: datetime.date
    end_date: Optional[datetime.date]    # None = current status
    partner_name: Optional[str] = None   # goes into private_truth only


@dataclass
class ParentalStatusPeriod:
    """A bounded window during which a dependent child is in the household."""
    child_name: Optional[str]
    child_birth_year: int
    start_date: datetime.date            # birth date (or household arrival)
    end_date: Optional[datetime.date]    # None = still dependent


@dataclass
class HousingPhaseData:
    """A bounded period of residence in a city with a tenure type."""
    city: str
    tenure: str                          # rental|owned|shared|student_hall|family_home
    start_date: datetime.date
    end_date: Optional[datetime.date]


@dataclass
class EducationPhaseData:
    """A bounded period of formal study."""
    level: str                           # undergraduate|masters|phd|vocational|professional_cert|continuing_education
    institution: str
    field: str
    degree_awarded: Optional[str]        # e.g. "MSc Computer Science"; None if ongoing
    start_date: datetime.date
    end_date: Optional[datetime.date]    # None = currently enrolled


@dataclass
class LifePlan:
    """Container for all multi-track temporal evolution data for one persona."""
    relationship_windows: list[RelationshipStatusPeriod] = field(default_factory=list)
    parental_periods: list[ParentalStatusPeriod] = field(default_factory=list)
    housing_phases: list[HousingPhaseData] = field(default_factory=list)
    education_phases: list[EducationPhaseData] = field(default_factory=list)
    life_stage: str = "mid_career"       # current life stage label


# ── Rule-based LifePlan builder ───────────────────────────────────────────────

# Archetype → default life stage mapping
_ARCHETYPE_LIFE_STAGE: dict[str, str] = {
    "student":           "student",
    "academic_researcher": "mid_career",
    "remote_employee":   "mid_career",
    "frequent_traveler": "mid_career",
    "healthcare_worker": "mid_career",
    "retiree":           "retired",
    "freelancer":        "mid_career",
    "gig_worker":        "early_career",
    "parent_caregiver":  "mid_career",
    "tradesperson":      "mid_career",
    "entrepreneur":      "mid_career",
    "expat":             "mid_career",
}

# Archetype → housing tenure probabilities (tenure: weight). Drawn per persona; no archetype is 100 % one
# tenure (the audit reports the distribution). Student halls dominate for students; owners dominate among
# retirees, parents and the self-employed with capital; gig workers and expats mostly rent.
_ARCHETYPE_TENURE: dict[str, list[tuple[str, float]]] = {
    "student":           [("student_hall", 0.60), ("rental", 0.30), ("shared", 0.10)],
    "retiree":           [("owned", 0.75), ("rental", 0.25)],
    "entrepreneur":      [("owned", 0.55), ("rental", 0.45)],
    "parent_caregiver":  [("owned", 0.60), ("rental", 0.40)],
    "tradesperson":      [("owned", 0.55), ("rental", 0.45)],
    "gig_worker":        [("rental", 0.75), ("shared", 0.15), ("owned", 0.10)],
    "expat":             [("rental", 0.85), ("owned", 0.15)],
}
_DEFAULT_TENURE = [("rental", 0.60), ("owned", 0.35), ("shared", 0.05)]

# P(at least one dependent child) for working archetypes aged 30 or more. parent_caregiver always has
# children and retirees have their own rule; the others previously never had any (household collapse).
_ARCHETYPE_CHILD_PROB: dict[str, float] = {
    "academic_researcher": 0.25, "remote_employee": 0.30, "frequent_traveler": 0.20,
    "healthcare_worker": 0.35, "freelancer": 0.25, "gig_worker": 0.25, "tradesperson": 0.40,
    "entrepreneur": 0.30, "expat": 0.20,
}


def _draw_tenure(persona) -> str:
    """Tenure from the archetype's weights, on its own stream (seed + 2999) so other draws are unchanged."""
    rng = random.Random(persona.seed + 2999)
    return _weighted_choice(rng, _ARCHETYPE_TENURE.get(persona.archetype, _DEFAULT_TENURE))


# Archetype → relationship status probabilities (status: weight)
_ARCHETYPE_REL_STATUS: dict[str, list[tuple[str, float]]] = {
    "student":           [("single", 0.55), ("partnered", 0.45)],
    "retiree":           [("married", 0.55), ("bereaved", 0.20), ("divorced", 0.15), ("single", 0.10)],
    "parent_caregiver":  [("married", 0.70), ("partnered", 0.20), ("single", 0.10)],
    "entrepreneur":      [("married", 0.45), ("partnered", 0.25), ("single", 0.20), ("divorced", 0.10)],
    "gig_worker":        [("single", 0.40), ("partnered", 0.30), ("married", 0.30)],
    "expat":             [("partnered", 0.35), ("single", 0.30), ("married", 0.35)],
}

_DEFAULT_REL_STATUS = [("married", 0.40), ("partnered", 0.25), ("single", 0.25), ("divorced", 0.10)]


def _weighted_choice(rng: random.Random, choices: list[tuple[str, float]]) -> str:
    total = sum(w for _, w in choices)
    r = rng.random() * total
    cumul = 0.0
    for choice, w in choices:
        cumul += w
        if r <= cumul:
            return choice
    return choices[-1][0]


def build_life_plan(persona, narrative=None) -> LifePlan:
    """Build a rule-based LifePlan from persona attributes and optional life_plan dict.

    If narrative.life_plan contains LLM-generated data (parsed from biography),
    that data takes precedence over the rule-based defaults.
    """
    rng    = random.Random(persona.seed + 999)
    anchor = persona.generation_config.timeline_anchor
    start: datetime.date = anchor.date() if hasattr(anchor, "date") else anchor
    window_days = persona.generation_config.timeline_window

    # Check for LLM-generated life_plan in narrative
    llm_plan: dict = {}
    if narrative is not None:
        llm_plan = getattr(narrative, "life_plan", None) or {}

    archetype = persona.archetype

    # ── Life stage ────────────────────────────────────────────────────────────
    life_stage = llm_plan.get("life_stage") or _ARCHETYPE_LIFE_STAGE.get(archetype, "mid_career")
    if persona.age >= 65:
        life_stage = "retired" if archetype == "retiree" else "senior_career"
    elif persona.age < 28:
        life_stage = "student" if archetype == "student" else "early_career"

    # ── Relationship status ───────────────────────────────────────────────────
    relationship_windows: list[RelationshipStatusPeriod] = []

    if llm_plan.get("relationship_status"):
        # LLM provided explicit status
        rel_status = llm_plan["relationship_status"]
        partner    = llm_plan.get("partner_name")
        relationship_windows.append(RelationshipStatusPeriod(
            status=rel_status, start_date=start, end_date=None, partner_name=partner,
        ))
    else:
        # Rule-based: choose from archetype distribution
        choices  = _ARCHETYPE_REL_STATUS.get(archetype, _DEFAULT_REL_STATUS)
        rel_status = _weighted_choice(rng, choices)
        # Partner name: borrow from family_contact_name or generate
        partner = None
        if rel_status in ("married", "partnered", "civil_partnership"):
            partner = getattr(persona, "family_contact_name", None) or None
        relationship_windows.append(RelationshipStatusPeriod(
            status=rel_status, start_date=start, end_date=None, partner_name=partner,
        ))

    # ── Parental status ───────────────────────────────────────────────────────
    parental_periods: list[ParentalStatusPeriod] = []

    if llm_plan.get("parenting"):
        for pe in llm_plan["parenting"]:
            year_offset = int(pe.get("year_offset", 0))
            child_date  = start + datetime.timedelta(days=year_offset * 365)
            birth_year  = child_date.year
            parental_periods.append(ParentalStatusPeriod(
                child_name=pe.get("child_name"),
                child_birth_year=birth_year,
                start_date=child_date,
                end_date=None,
            ))
    elif archetype == "parent_caregiver":
        # Parent caregivers definitely have children — 1–2 from before timeline
        n_children = rng.randint(1, 2)
        for k in range(n_children):
            years_ago  = rng.randint(2, 12)
            birth_year = start.year - years_ago
            parental_periods.append(ParentalStatusPeriod(
                child_name=None,
                child_birth_year=birth_year,
                start_date=start - datetime.timedelta(days=years_ago * 365),
                end_date=None,
            ))
    elif archetype == "retiree" and persona.age >= 55 and rng.random() < 0.50:
        # Adult children out of household — emit as historical record
        years_ago  = rng.randint(20, 30)
        birth_year = start.year - years_ago
        child_end  = start - datetime.timedelta(days=rng.randint(1, 5) * 365)
        parental_periods.append(ParentalStatusPeriod(
            child_name=None,
            child_birth_year=birth_year,
            start_date=start - datetime.timedelta(days=years_ago * 365),
            end_date=child_end,
        ))

    elif persona.age >= 30 and archetype in _ARCHETYPE_CHILD_PROB:
        # Own stream: the draws of the other life-plan parts do not move.
        crng = random.Random(persona.seed + 1999)
        if crng.random() < _ARCHETYPE_CHILD_PROB[archetype]:
            for _ in range(crng.randint(1, 2)):
                years_ago = crng.randint(1, min(18, persona.age - 22))
                parental_periods.append(ParentalStatusPeriod(
                    child_name=None,
                    child_birth_year=start.year - years_ago,
                    start_date=start - datetime.timedelta(days=years_ago * 365),
                    end_date=None,
                ))

    # ── Housing ───────────────────────────────────────────────────────────────
    housing_phases: list[HousingPhaseData] = []

    if llm_plan.get("moved_city") and isinstance(llm_plan["moved_city"], dict):
        mc         = llm_plan["moved_city"]
        year_offset = int(mc.get("year_offset", 0))
        move_date  = start + datetime.timedelta(days=year_offset * 365)
        old_city   = getattr(persona, "home_city", "") or getattr(persona, "city", "") or ""
        old_tenure = _draw_tenure(persona)
        housing_phases.append(HousingPhaseData(
            city=old_city, tenure=old_tenure,
            start_date=start, end_date=move_date,
        ))
        housing_phases.append(HousingPhaseData(
            city=mc.get("city", old_city),
            tenure=mc.get("tenure", old_tenure),
            start_date=move_date, end_date=None,
        ))
    else:
        tenure = _draw_tenure(persona)
        housing_phases.append(HousingPhaseData(
            city=getattr(persona, "home_city", "") or getattr(persona, "city", "") or "",
            tenure=tenure,
            start_date=start,
            end_date=None,
        ))

    # ── Education ─────────────────────────────────────────────────────────────
    education_phases: list[EducationPhaseData] = []

    if llm_plan.get("education") and isinstance(llm_plan["education"], dict):
        ed = llm_plan["education"]
        ed_start = start + datetime.timedelta(
            days=int(ed.get("start_year_offset", 0)) * 365)
        ed_end_offset = ed.get("end_year_offset")
        ed_end = (start + datetime.timedelta(days=int(ed_end_offset) * 365)
                  if ed_end_offset is not None else None)
        education_phases.append(EducationPhaseData(
            level=ed.get("level", "masters"),
            institution=persona.employer or "",
            field=ed.get("field", ""),
            degree_awarded=ed.get("degree") if ed_end is not None else None,
            start_date=ed_start,
            end_date=ed_end,
        ))
    elif archetype == "student":
        # Infer degree from job_title/employer
        level = _student_level(persona.job_title)
        education_phases.append(EducationPhaseData(
            level=level,
            institution=persona.employer or "",
            field=_infer_field(persona),
            degree_awarded=None,
            start_date=start,
            end_date=None,
        ))
    elif archetype == "academic_researcher":
        # Already completed PhD — emit as a historical phase before timeline
        phd_end = start - datetime.timedelta(days=rng.randint(2, 8) * 365)
        phd_start = phd_end - datetime.timedelta(days=rng.randint(3, 5) * 365)
        education_phases.append(EducationPhaseData(
            level="phd",
            institution=persona.employer or "",
            field=_infer_field(persona),
            degree_awarded=f"PhD {_infer_field(persona)}",
            start_date=phd_start,
            end_date=phd_end,
        ))

    return LifePlan(
        relationship_windows=relationship_windows,
        parental_periods=parental_periods,
        housing_phases=housing_phases,
        education_phases=education_phases,
        life_stage=life_stage,
    )


def _student_level(job_title: str | None) -> str:
    """Degree level named by a (localised) student job title; undergraduate otherwise."""
    title = (job_title or "").lower()
    if any(k in title for k in ("phd", "doktor", "doctor", "doctorant")):
        return "phd"
    if "undergraduate" in title or "bachelor" in title or "licence" in title:
        return "undergraduate"
    if any(k in title for k in ("master", "postgraduate", "graduate")):
        return "masters"
    return "undergraduate"


#: Study fields for students and researchers whose title names none; picked by persona seed.
_STUDY_FIELDS = ("Computer Science", "Economics", "Social Work", "Biology", "Law", "Psychology",
                 "Mechanical Engineering", "Education", "Business Administration", "Chemistry",
                 "Architecture", "History")


def _infer_field(persona) -> str:
    """Guess academic/vocational field from job_title and employer."""
    title = (persona.job_title or "").lower()
    for keyword, field in [
        ("comput", "Computer Science"),
        ("math",   "Mathematics"),
        ("physic", "Physics"),
        ("biolog", "Biology"),
        ("chem",   "Chemistry"),
        ("medic",  "Medicine"),
        ("nurs",   "Nursing"),
        ("law",    "Law"),
        ("econom", "Economics"),
        ("business", "Business Administration"),
        ("engineer", "Engineering"),
        ("teach",  "Education"),
        ("social", "Social Sciences"),
    ]:
        if keyword in title:
            return field
    return _STUDY_FIELDS[persona.seed % len(_STUDY_FIELDS)]


# ── Multi-track RDF emitters ──────────────────────────────────────────────────

def emit_multi_track_temporal(
    g_observed: Graph,
    g_private: Graph,
    persona,
    life_plan: LifePlan,
) -> None:
    """Emit all multi-track temporal evolution nodes.

    Routing:
      - lifeStage, careerLevel, HousingPhase, EducationPhase → g_observed
        (inferred from observable signals: school meetings, location moves, credentials)
      - RelationshipStatus, ParentalStatus → g_private
        (sensitive personal data; observable only through indirect signals)
    """
    person = DATA[persona.id]

    # ── Life stage (on person node) ───────────────────────────────────────────
    g_observed.add((person, PRIVPKG["lifeStage"],
                    Literal(life_plan.life_stage, datatype=XSD.string)))

    # ── Career level (inferred from archetype + age) ──────────────────────────
    if persona.archetype != "retiree":     # a retiree has no current career level
        career_level = _infer_career_level(persona)
        g_observed.add((person, PRIVPKG["careerLevel"],
                        Literal(career_level, datatype=XSD.string)))

    # ── Relationship status → private truth ───────────────────────────────────
    for i, rsp in enumerate(life_plan.relationship_windows):
        rs_node = DATA[f"{persona.id}_relstatus_{i}"]
        g_private.add((person,   LLMP["hasRelationshipEvent"], rs_node))
        g_private.add((rs_node,  RDF.type, PRIVPKG["RelationshipStatus"]))
        g_private.add((rs_node,  PRIVPKG["relationshipStatusValue"],
                        Literal(rsp.status, datatype=XSD.string)))
        g_private.add((rs_node,  SCHEMA["startDate"],
                        Literal(rsp.start_date.isoformat(), datatype=XSD.date)))
        if rsp.end_date:
            g_private.add((rs_node, SCHEMA["endDate"],
                            Literal(rsp.end_date.isoformat(), datatype=XSD.date)))

    # ── Parental status → private truth ──────────────────────────────────────
    for i, pp in enumerate(life_plan.parental_periods):
        ps_node = DATA[f"{persona.id}_parent_{i}"]
        g_private.add((person,   PRIVPKG["hasParentalStatus"], ps_node))
        g_private.add((ps_node,  RDF.type, PRIVPKG["ParentalStatus"]))
        g_private.add((ps_node,  PRIVPKG["childBirthYear"],
                        Literal(str(pp.child_birth_year), datatype=XSD.gYear)))
        g_private.add((ps_node,  SCHEMA["startDate"],
                        Literal(pp.start_date.isoformat(), datatype=XSD.date)))
        if pp.end_date:
            g_private.add((ps_node, SCHEMA["endDate"],
                            Literal(pp.end_date.isoformat(), datatype=XSD.date)))

    # Child count summary on person
    if life_plan.parental_periods:
        g_private.add((person, PRIVPKG["childCount"],
                        Literal(len(life_plan.parental_periods), datatype=XSD.integer)))

    # ── Housing phases → observed PKG ─────────────────────────────────────────
    for i, hp in enumerate(life_plan.housing_phases):
        h_node = DATA[f"{persona.id}_housing_{i}"]
        g_observed.add((person,  LLMP["hasResidenceEvent"], h_node))
        g_observed.add((h_node,  RDF.type, PRIVPKG["HousingPhase"]))
        g_observed.add((h_node,  SCHEMA["addressLocality"],
                         Literal(hp.city, lang="en")))
        g_observed.add((h_node,  PRIVPKG["housingTenure"],
                         Literal(hp.tenure, datatype=XSD.string)))
        g_observed.add((h_node,  SCHEMA["startDate"],
                         Literal(hp.start_date.isoformat(), datatype=XSD.date)))
        if hp.end_date:
            g_observed.add((h_node, SCHEMA["endDate"],
                             Literal(hp.end_date.isoformat(), datatype=XSD.date)))

    # ── Education phases → observed PKG ───────────────────────────────────────
    for i, ep in enumerate(life_plan.education_phases):
        e_node = DATA[f"{persona.id}_edu_{i}"]
        g_observed.add((person,  LLMP["hasEducationTrainingEvent"], e_node))
        g_observed.add((e_node,  RDF.type, PRIVPKG["EducationPhase"]))
        g_observed.add((e_node,  PRIVPKG["educationLevel"],
                         Literal(ep.level, datatype=XSD.string)))
        if ep.institution:
            g_observed.add((e_node, SCHEMA["provider"],
                             Literal(ep.institution, lang="en")))
        if ep.field:
            g_observed.add((e_node, PRIVPKG["degreeField"],
                             Literal(ep.field, datatype=XSD.string)))
        if ep.degree_awarded:
            g_observed.add((e_node, PRIVPKG["degreeAwarded"],
                             Literal(ep.degree_awarded, datatype=XSD.string)))
        g_observed.add((e_node,  SCHEMA["startDate"],
                         Literal(ep.start_date.isoformat(), datatype=XSD.date)))
        if ep.end_date:
            g_observed.add((e_node, SCHEMA["endDate"],
                             Literal(ep.end_date.isoformat(), datatype=XSD.date)))


def _infer_career_level(persona) -> str:
    """Infer career seniority from age, job_title, and archetype."""
    age   = persona.age
    title = (persona.job_title or "").lower()
    arch  = persona.archetype

    if arch == "student":
        return "junior"
    if arch == "retiree":
        return "principal"
    for kw in ("director", "head of", "chief", "vp ", "vice president", "ceo", "cto", "cfo"):
        if kw in title:
            return "director"
    for kw in ("senior", "lead", "principal", "manager", "professor"):
        if kw in title:
            return "senior" if "professor" not in kw else "principal"
    if age < 30:
        return "junior"
    if age < 38:
        return "mid"
    if age < 50:
        return "senior"
    return "lead"
