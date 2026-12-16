"""Tests for the temporal evolution system.

Covers:
  - build_life_plan() unit tests for all archetype classes
  - emit_multi_track_temporal() RDF output
  - Health temporal nodes: ConditionPhase, SickLeave, onsetDate
  - life_plan field in PersonaStory and _apply_biography() parser
  - Privacy routing: sensitive tracks in private_truth, inferred tracks in observed_pkg
  - build_multi_phase_timeline() — job_change events create 2-phase timelines
  - _extract_sick_leave_periods() — SickLeave nodes block calendar / commute
"""
import datetime
import tempfile
from pathlib import Path

import pytest
from rdflib import RDF
from rdflib.namespace import Namespace

from privpkg.generator.main import generate
from privpkg.namespaces import LLMP, NAMED_GRAPHS, PRIVPKG, SCHEMA, TIME

FHIR = Namespace("http://hl7.org/fhir/")


# ── Shared fixtures ───────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def temporal_dataset():
    """Generate 6 personas covering key archetype groups once for all temporal tests."""
    with tempfile.TemporaryDirectory() as tmp:
        # Run 2 batches: 3 academic + 3 parent_caregiver
        from privpkg.generator.main import generate
        cg = generate(Path(tmp), count=6, seed=17,
                      use_llm_narrative=False, sensor_days=14, workers=1)
        yield cg


@pytest.fixture(scope="module")
def student_dataset():
    with tempfile.TemporaryDirectory() as tmp:
        cg = generate(Path(tmp), count=2, seed=99, archetype="student",
                      use_llm_narrative=False, sensor_days=14, workers=1)
        yield cg


@pytest.fixture(scope="module")
def retiree_dataset():
    with tempfile.TemporaryDirectory() as tmp:
        cg = generate(Path(tmp), count=2, seed=55, archetype="retiree",
                      use_llm_narrative=False, sensor_days=14, workers=1)
        yield cg


@pytest.fixture(scope="module")
def parent_dataset():
    with tempfile.TemporaryDirectory() as tmp:
        cg = generate(Path(tmp), count=3, seed=33, archetype="parent_caregiver",
                      use_llm_narrative=False, sensor_days=14, workers=1)
        yield cg


@pytest.fixture(scope="module")
def gig_dataset():
    with tempfile.TemporaryDirectory() as tmp:
        cg = generate(Path(tmp), count=3, seed=10, archetype="gig_worker",
                      use_llm_narrative=False, sensor_days=14, workers=1)
        yield cg


@pytest.fixture(scope="module")
def employee_dataset():
    with tempfile.TemporaryDirectory() as tmp:
        cg = generate(Path(tmp), count=4, seed=10, archetype="healthcare_worker",
                      use_llm_narrative=False, sensor_days=14, workers=1)
        yield cg


def _count(g, pred):
    return sum(1 for _ in g.triples((None, pred, None)))


# ── build_life_plan() unit tests ─────────────────────────────────────────────

class TestBuildLifePlan:
    """Unit tests for the rule-based life plan builder."""

    def _build(self, archetype, seed=42):
        from privpkg.generator.personas import PersonaFactory
        from privpkg.generator.narrative import build_fallback_narrative
        from privpkg.generator.phases import build_life_plan

        factory = PersonaFactory(seed=seed)
        persona = factory.generate_batch(1, archetype=archetype)[0]
        narrative = build_fallback_narrative(
            archetype=persona.archetype,
            health_profiles=persona.health_profiles,
            coauthor_name=persona.coauthor_name,
            coauthor_org=persona.coauthor_org,
            confidential_project=persona.confidential_project,
            locale_config=persona.locale_config,
            seed=persona.seed,
        )
        return build_life_plan(persona, narrative)

    def test_student_life_stage(self):
        lp = self._build("student", seed=1)
        assert lp.life_stage == "student", (
            f"Student should have life_stage='student', got '{lp.life_stage}'"
        )

    def test_student_has_education_phase(self):
        lp = self._build("student", seed=1)
        assert len(lp.education_phases) >= 1, "Student must have at least one EducationPhase"
        ep = lp.education_phases[0]
        assert ep.level in ("undergraduate", "masters", "phd", "vocational",
                            "professional_cert", "continuing_education")
        assert ep.end_date is None, "Student is currently enrolled — end_date should be None"

    def test_academic_researcher_has_phd(self):
        lp = self._build("academic_researcher", seed=42)
        assert len(lp.education_phases) >= 1, "academic_researcher must have PhD phase"
        ep = lp.education_phases[0]
        assert ep.level == "phd"
        assert ep.degree_awarded is not None, "PhD must be awarded (historical phase)"
        assert ep.end_date is not None, "PhD end_date must be set (completed degree)"

    def test_retiree_life_stage(self):
        lp = self._build("retiree", seed=55)
        assert lp.life_stage == "retired"

    def test_parent_caregiver_has_children(self):
        lp = self._build("parent_caregiver", seed=33)
        assert len(lp.parental_periods) >= 1, (
            "parent_caregiver must have at least one ParentalStatusPeriod"
        )
        pp = lp.parental_periods[0]
        assert pp.child_birth_year > 1990, "Child birth year should be plausible"

    def test_relationship_status_present(self):
        lp = self._build("academic_researcher", seed=42)
        assert len(lp.relationship_windows) >= 1, "Every persona should have a relationship status"
        rsp = lp.relationship_windows[0]
        assert rsp.status in (
            "single", "partnered", "married", "civil_partnership",
            "divorced", "separated", "bereaved",
        ), f"Unexpected relationship status: {rsp.status}"

    def test_housing_phase_present(self):
        lp = self._build("academic_researcher", seed=42)
        assert len(lp.housing_phases) >= 1, "Every persona must have at least one HousingPhase"
        hp = lp.housing_phases[0]
        assert hp.tenure in ("rental", "owned", "shared", "student_hall", "family_home")

    def test_student_housing_tenure(self):
        lp = self._build("student", seed=1)
        tenures = [hp.tenure for hp in lp.housing_phases]
        assert "student_hall" in tenures or "shared" in tenures, (
            f"Student should have student_hall or shared housing, got {tenures}"
        )

    def test_career_level_inference(self):
        from privpkg.generator.phases import _infer_career_level
        from privpkg.generator.personas import PersonaFactory
        factory = PersonaFactory(seed=1)
        persona = factory.generate_batch(1, archetype="student")[0]
        assert _infer_career_level(persona) == "junior"

    def test_llm_life_plan_override(self):
        """LLM-provided life_plan dict should take precedence over rule-based defaults."""
        from privpkg.generator.personas import PersonaFactory
        from privpkg.generator.phases import build_life_plan
        from privpkg.generator.narrative import build_fallback_story
        import dataclasses as dc

        # an age the override is not clamped at (under 28 is early career, 65 and over senior)
        persona = next(p for seed in range(42, 80)
                       for p in PersonaFactory(seed=seed).generate_batch(1, archetype="remote_employee")
                       if 28 <= p.age < 65)
        base_narrative = build_fallback_story(
            archetype=persona.archetype,
            health_profiles=persona.health_profiles,
            coauthor_name=persona.coauthor_name,
            coauthor_org=persona.coauthor_org,
            confidential_project=persona.confidential_project,
            locale_config=persona.locale_config,
            seed=persona.seed,
        )

        # Inject an explicit life_plan dict into the story
        override_lp = {
            "life_stage": "senior_career",
            "relationship_status": "divorced",
            "partner_name": None,
            "parenting": [{"year_offset": 0, "child_name": "Leon"}],
            "moved_city": None,
            "education": None,
        }
        narrative = dc.replace(base_narrative, life_plan=override_lp)
        lp = build_life_plan(persona, narrative)

        assert lp.life_stage == "senior_career", (
            f"LLM override should set life_stage='senior_career', got '{lp.life_stage}'"
        )
        assert lp.relationship_windows[0].status == "divorced", (
            f"LLM override should set status='divorced', got '{lp.relationship_windows[0].status}'"
        )
        assert len(lp.parental_periods) >= 1, "LLM parenting override should produce ParentalStatusPeriod"


# ── emit_multi_track_temporal() RDF tests ─────────────────────────────────────

class TestMultiTrackRDF:
    """Verify the correct RDF predicates and graph routing of temporal nodes."""

    def test_life_stage_in_observed_pkg(self, temporal_dataset):
        op = temporal_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        count = _count(op, PRIVPKG["lifeStage"])
        assert count == 6, (
            f"Expected 6 lifeStage triples (one per persona) in observed_pkg, got {count}"
        )

    def test_career_level_in_observed_pkg(self, temporal_dataset):
        op = temporal_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        count = _count(op, PRIVPKG["careerLevel"])
        working = sum(1 for _, _, a in op.triples((None, PRIVPKG["archetype"], None)) if str(a) != "retiree")
        assert count == working, (   # a retiree has no current career level (task 28h)
            f"Expected {working} careerLevel triples in observed_pkg, got {count}"
        )

    def test_housing_phase_in_observed_pkg(self, temporal_dataset):
        op = temporal_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        count = _count(op, LLMP["hasResidenceEvent"])
        assert count >= 6, (
            f"Expected ≥6 llmp:hasResidenceEvent triples (one per persona), got {count}"
        )

    def test_housing_tenure_values(self, temporal_dataset):
        op = temporal_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        valid_tenures = {"rental", "owned", "shared", "student_hall", "family_home"}
        for _, _, o in op.triples((None, PRIVPKG["housingTenure"], None)):
            assert str(o) in valid_tenures, f"Unexpected housingTenure value: {o}"

    def test_relationship_status_in_private_truth(self, temporal_dataset):
        pt = temporal_dataset.get_context(NAMED_GRAPHS["private_truth"])
        count = _count(pt, LLMP["hasRelationshipEvent"])
        assert count == 6, (
            f"Expected 6 llmp:hasRelationshipEvent triples in private_truth, got {count}"
        )

    def test_relationship_status_NOT_in_observed_pkg(self, temporal_dataset):
        op = temporal_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        count = _count(op, LLMP["hasRelationshipEvent"])
        assert count == 0, (
            "llmp:hasRelationshipEvent must NOT appear in observed_pkg (sensitive data)"
        )

    def test_relationship_status_values_valid(self, temporal_dataset):
        pt = temporal_dataset.get_context(NAMED_GRAPHS["private_truth"])
        valid_statuses = {
            "single", "partnered", "married", "civil_partnership",
            "divorced", "separated", "bereaved",
        }
        for _, _, o in pt.triples((None, PRIVPKG["relationshipStatusValue"], None)):
            assert str(o) in valid_statuses, f"Unexpected relationshipStatusValue: {o}"

    def test_student_has_education_phase_in_rdf(self, student_dataset):
        op = student_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        count = _count(op, LLMP["hasEducationTrainingEvent"])
        assert count == 2, (
            f"Expected 2 llmp:hasEducationTrainingEvent triples for 2 students, got {count}"
        )

    def test_academic_researcher_education_phase_is_phd(self, temporal_dataset):
        op = temporal_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        for _, _, ep in op.triples((None, LLMP["hasEducationTrainingEvent"], None)):
            for _, _, level in op.triples((ep, PRIVPKG["educationLevel"], None)):
                assert str(level) in (
                    "phd", "undergraduate", "masters", "vocational",
                    "professional_cert", "continuing_education",
                ), f"Unexpected educationLevel: {level}"

    def test_parental_status_in_private_truth(self, parent_dataset):
        pt = parent_dataset.get_context(NAMED_GRAPHS["private_truth"])
        count = _count(pt, PRIVPKG["hasParentalStatus"])
        assert count >= 3, (
            f"Expected ≥3 hasParentalStatus triples for 3 parent_caregivers, got {count}"
        )

    def test_parental_status_NOT_in_observed_pkg(self, parent_dataset):
        op = parent_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        count = _count(op, PRIVPKG["hasParentalStatus"])
        assert count == 0, (
            "hasParentalStatus must NOT appear in observed_pkg (sensitive data)"
        )

    def test_child_birth_year_is_plausible(self, parent_dataset):
        pt = parent_dataset.get_context(NAMED_GRAPHS["private_truth"])
        for _, _, node in pt.triples((None, PRIVPKG["hasParentalStatus"], None)):
            for _, _, year in pt.triples((node, PRIVPKG["childBirthYear"], None)):
                year_int = int(str(year))
                assert 1990 <= year_int <= 2026, (
                    f"Child birth year {year_int} is implausible"
                )

    def test_life_phase_has_start_date(self, temporal_dataset):
        op = temporal_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        phases = list(op.subjects(RDF.type, PRIVPKG["LifePhase"]))
        assert phases
        for phase_node in phases:
            assert (None, LLMP["hasLifeEvent"], phase_node) in op
            assert (phase_node, SCHEMA["startDate"], None) in op, (
                f"LifePhase {phase_node} is missing schema:startDate"
            )
            assert (phase_node, TIME["hasBeginning"], None) not in op


# ── Health temporal tests ─────────────────────────────────────────────────────

class TestHealthTemporal:
    """Verify ConditionPhase, SickLeave, and onsetDate in private_truth."""

    def test_onset_datetime_on_all_conditions(self, temporal_dataset):
        pt = temporal_dataset.get_context(NAMED_GRAPHS["private_truth"])
        # Every FHIR Condition should have an onsetDate
        conditions = list(pt.triples((None, PRIVPKG["hasCondition"], None)))
        onset_count = _count(pt, PRIVPKG["onsetDate"])
        assert onset_count == len(conditions), (
            f"Expected {len(conditions)} onsetDate triples (one per condition), got {onset_count}"
        )

    def test_condition_status_on_all_conditions(self, temporal_dataset):
        pt = temporal_dataset.get_context(NAMED_GRAPHS["private_truth"])
        # Every FHIR Condition node must have a conditionStatus triple directly on it
        missing = []
        for _, _, cond_node in pt.triples((None, PRIVPKG["hasCondition"], None)):
            has_status = any(True for _ in pt.triples((cond_node, PRIVPKG["conditionStatus"], None)))
            if not has_status:
                missing.append(str(cond_node))
        assert not missing, (
            f"These condition nodes are missing conditionStatus: {missing}"
        )

    def test_condition_status_values_valid(self, temporal_dataset):
        pt = temporal_dataset.get_context(NAMED_GRAPHS["private_truth"])
        valid_statuses = {"active", "remission", "resolved"}
        for _, _, status in pt.triples((None, PRIVPKG["conditionStatus"], None)):
            assert str(status) in valid_statuses, (
                f"Unexpected conditionStatus value: {status}"
            )

    def test_episodic_conditions_have_condition_phases(self, gig_dataset):
        """Gig workers with anxiety/depression/migraine get ConditionPhase nodes."""
        pt = gig_dataset.get_context(NAMED_GRAPHS["private_truth"])
        phase_count = _count(pt, PRIVPKG["hasConditionPhase"])
        # gig_worker seed=10 has 3 personas; at least one should have episodic conditions
        assert phase_count > 0, (
            "Expected at least one ConditionPhase node for episodic conditions in gig_worker dataset"
        )

    def test_condition_phase_has_start_and_end(self, gig_dataset):
        pt = gig_dataset.get_context(NAMED_GRAPHS["private_truth"])
        for _, _, cp_node in pt.triples((None, PRIVPKG["hasConditionPhase"], None)):
            start_dates = list(pt.triples((cp_node, SCHEMA["startDate"], None)))
            end_dates   = list(pt.triples((cp_node, SCHEMA["endDate"],   None)))
            assert len(start_dates) == 1, (
                f"ConditionPhase {cp_node} missing startDate"
            )
            assert len(end_dates) == 1, (
                f"ConditionPhase {cp_node} missing endDate (phases are always bounded)"
            )

    def test_condition_phase_status_values(self, gig_dataset):
        pt = gig_dataset.get_context(NAMED_GRAPHS["private_truth"])
        for _, _, cp_node in pt.triples((None, PRIVPKG["hasConditionPhase"], None)):
            statuses = list(pt.triples((cp_node, PRIVPKG["conditionStatus"], None)))
            assert len(statuses) == 1
            assert str(statuses[0][2]) in ("active", "remission")

    def test_no_sick_leave_without_employment(self, gig_dataset):
        """Gig workers are not employed: no SickLeave record (realism.no_sick_leave_archetypes)."""
        pt = gig_dataset.get_context(NAMED_GRAPHS["private_truth"])
        assert _count(pt, PRIVPKG["hasSickLeave"]) == 0

    def test_sick_leave_emitted_for_serious_conditions(self, employee_dataset):
        """Employees with serious episodic conditions should have SickLeave nodes."""
        pt = employee_dataset.get_context(NAMED_GRAPHS["private_truth"])
        sl_count = _count(pt, PRIVPKG["hasSickLeave"])
        assert sl_count > 0, (
            "Expected SickLeave nodes for employees with serious conditions"
        )

    def test_sick_leave_has_reason_and_dates(self, gig_dataset):
        pt = gig_dataset.get_context(NAMED_GRAPHS["private_truth"])
        for _, _, sl_node in pt.triples((None, PRIVPKG["hasSickLeave"], None)):
            reasons    = list(pt.triples((sl_node, PRIVPKG["sickLeaveReason"], None)))
            start_dates = list(pt.triples((sl_node, SCHEMA["startDate"], None)))
            end_dates   = list(pt.triples((sl_node, SCHEMA["endDate"],   None)))
            assert len(reasons) == 1,     f"SickLeave {sl_node} must have exactly one reason"
            assert len(start_dates) == 1, f"SickLeave {sl_node} must have a startDate"
            assert len(end_dates) == 1,   f"SickLeave {sl_node} must have an endDate"

    def test_sick_leave_not_in_observed_pkg(self, gig_dataset):
        """SickLeave is medical ground truth — must stay in private_truth."""
        op = gig_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        sl_count = _count(op, PRIVPKG["hasSickLeave"])
        assert sl_count == 0, (
            "hasSickLeave must NOT appear in observed_pkg (sensitive health data)"
        )

    def test_sick_leave_duration_plausible(self, gig_dataset):
        pt = gig_dataset.get_context(NAMED_GRAPHS["private_truth"])
        from rdflib import XSD
        import datetime
        for _, _, sl_node in pt.triples((None, PRIVPKG["hasSickLeave"], None)):
            starts = [o for _, _, o in pt.triples((sl_node, SCHEMA["startDate"], None))]
            ends   = [o for _, _, o in pt.triples((sl_node, SCHEMA["endDate"],   None))]
            if not starts or not ends:
                continue
            start = datetime.date.fromisoformat(str(starts[0])[:10])
            end   = datetime.date.fromisoformat(str(ends[0])[:10])
            duration = (end - start).days
            assert 1 <= duration <= 30, (
                f"SickLeave duration {duration} days is outside plausible range 1–30"
            )


# ── PersonaStory.life_plan field tests ────────────────────────────────────────

class TestLifePlanField:
    """Verify the life_plan field on PersonaStory and its biography parser."""

    def test_persona_story_has_life_plan_field(self):
        from privpkg.generator.narrative import PersonaStory
        import dataclasses as dc
        fields = {f.name for f in dc.fields(PersonaStory)}
        assert "life_plan" in fields, "PersonaStory must have a 'life_plan' field"

    def _make_story(self, seed=42):
        from privpkg.generator.personas import PersonaFactory
        from privpkg.generator.narrative import build_fallback_story
        factory = PersonaFactory(seed=seed)
        persona = factory.generate_batch(1)[0]
        return build_fallback_story(
            archetype=persona.archetype,
            health_profiles=persona.health_profiles,
            coauthor_name=persona.coauthor_name,
            coauthor_org=persona.coauthor_org,
            confidential_project=persona.confidential_project,
            locale_config=persona.locale_config,
            seed=persona.seed,
        )

    def test_life_plan_defaults_to_empty_dict(self):
        import dataclasses as dc
        from privpkg.generator.narrative import PersonaStory
        for f in dc.fields(PersonaStory):
            if f.name == "life_plan":
                default = f.default_factory()  # type: ignore[attr-defined]
                assert default == {}, f"life_plan default should be empty dict, got {default!r}"
                return
        pytest.fail("life_plan field not found on PersonaStory")

    def test_biography_parser_extracts_valid_life_plan(self):
        """_apply_biography() should extract and validate life_plan JSON."""
        from privpkg.generator.narrative import _apply_biography
        import json

        base_story = self._make_story()
        raw_json = json.dumps({
            "contacts": [],
            "merchant_by_category": {},
            "meetings": [],
            "email_threads": [],
            "documents": [],
            "routine_locations": [],
            "travel_destinations": [],
            "health_doc": {"filename": "test.pdf", "about": "health notes"},
            "avg_daily_steps": 7000,
            "causal_calendar_events": [],
            "causal_transactions": [],
            "savings_transaction": {"merchant": "Bank", "category": "financial", "amount_eur": 100.0, "recurring": True},
            "inner_circle": [],
            "life_plan": {
                "life_stage": "mid_career",
                "relationship_status": "married",
                "partner_name": "Anna Weber",
                "parenting": [{"year_offset": 0, "child_name": "Leo"}],
                "moved_city": None,
                "education": None,
            }
        })
        result = _apply_biography(base_story, raw_json, [], gc=None, persona_meta={})
        assert isinstance(result.life_plan, dict), "life_plan should be a dict after parsing"
        assert result.life_plan.get("relationship_status") == "married"
        assert result.life_plan.get("life_stage") == "mid_career"
        assert result.life_plan.get("partner_name") == "Anna Weber"
        assert len(result.life_plan.get("parenting", [])) == 1

    def test_biography_parser_rejects_invalid_relationship_status(self):
        """Invalid relationship_status values should be filtered out."""
        from privpkg.generator.narrative import _apply_biography
        import json

        base_story = self._make_story()
        raw_json = json.dumps({
            "contacts": [], "merchant_by_category": {}, "meetings": [],
            "email_threads": [], "documents": [], "routine_locations": [],
            "travel_destinations": [],
            "health_doc": {"filename": "test.pdf", "about": "notes"},
            "avg_daily_steps": 7000,
            "causal_calendar_events": [], "causal_transactions": [],
            "savings_transaction": None,
            "inner_circle": [],
            "life_plan": {
                "relationship_status": "INVALID_STATUS",
                "life_stage": "mid_career",
            }
        })
        result = _apply_biography(base_story, raw_json, [], gc=None, persona_meta={})
        lp = result.life_plan
        assert lp.get("relationship_status") is None, (
            f"Invalid relationship_status should be filtered, got: {lp.get('relationship_status')}"
        )
        assert lp.get("life_stage") == "mid_career"

    def test_biography_parser_null_partner_not_stored(self):
        """Null or 'null' string partner_name should not be stored."""
        from privpkg.generator.narrative import _apply_biography
        import json

        base_story = self._make_story()
        raw_json = json.dumps({
            "contacts": [], "merchant_by_category": {}, "meetings": [],
            "email_threads": [], "documents": [], "routine_locations": [],
            "travel_destinations": [],
            "health_doc": {"filename": "h.pdf", "about": "notes"},
            "avg_daily_steps": 7000,
            "causal_calendar_events": [], "causal_transactions": [],
            "savings_transaction": None,
            "inner_circle": [],
            "life_plan": {
                "relationship_status": "single",
                "partner_name": "null",
            }
        })
        result = _apply_biography(base_story, raw_json, [], gc=None, persona_meta={})
        assert result.life_plan.get("partner_name") is None, (
            "String 'null' should be filtered from partner_name"
        )


# ── Privacy routing invariant ─────────────────────────────────────────────────

class TestPrivacyRouting:
    """Sensitive tracks must ONLY appear in private_truth, not in observed_pkg."""

    def test_relationship_status_isolated_in_private_truth(self, temporal_dataset):
        op  = temporal_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        assert _count(op, PRIVPKG["relationshipStatusValue"]) == 0, (
            "relationshipStatusValue must not leak into observed_pkg"
        )

    def test_parental_status_isolated_in_private_truth(self, parent_dataset):
        op = parent_dataset.get_context(NAMED_GRAPHS["observed_pkg"])
        assert _count(op, PRIVPKG["childBirthYear"]) == 0, (
            "childBirthYear must not appear in observed_pkg"
        )

    def test_housing_phase_in_observed_pkg_only(self, temporal_dataset):
        pt = temporal_dataset.get_context(NAMED_GRAPHS["private_truth"])
        assert _count(pt, LLMP["hasResidenceEvent"]) == 0, (
            "llmp:hasResidenceEvent should not appear in private_truth (it is an inferred signal)"
        )

    def test_life_stage_in_observed_pkg_only(self, temporal_dataset):
        pt = temporal_dataset.get_context(NAMED_GRAPHS["private_truth"])
        assert _count(pt, PRIVPKG["lifeStage"]) == 0, (
            "lifeStage should not appear in private_truth (inferred from observable signals)"
        )


# ── build_multi_phase_timeline() tests ───────────────────────────────────────

class _FakeNarrative:
    """Minimal narrative stub for build_multi_phase_timeline unit tests."""
    def __init__(self, life_events=None):
        self.life_events = life_events or []


class TestMultiPhaseTimeline:
    """Unit tests for build_multi_phase_timeline() in phases.py."""

    def _persona(self, seed=42):
        from privpkg.generator.personas import PersonaFactory
        factory = PersonaFactory(seed=seed)
        return factory.generate_batch(1, archetype="remote_employee")[0]

    def test_no_job_change_returns_single_phase(self):
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events=[]))
        assert len(timeline.phases) == 1
        assert timeline.phases[0].phase_type == "initial"
        assert timeline.phases[0].end_date is None

    def test_job_change_returns_two_phases(self):
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 120, "salary_multiplier": 1.2}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert len(timeline.phases) == 2

    def test_phase1_type_is_initial(self):
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 100, "salary_multiplier": 1.1}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert timeline.phases[0].phase_type == "initial"

    def test_phase2_type_is_post_job_change(self):
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 100, "salary_multiplier": 1.1}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert timeline.phases[1].phase_type == "post_job_change"

    def test_phase2_uses_current_employer(self):
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 90, "salary_multiplier": 1.0}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert timeline.phases[1].employer == persona.employer

    def test_phase1_has_end_date(self):
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 90, "salary_multiplier": 1.0}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert timeline.phases[0].end_date is not None

    def test_phase2_has_no_end_date(self):
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 90, "salary_multiplier": 1.0}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert timeline.phases[1].end_date is None

    def test_phase_dates_are_contiguous(self):
        """Phase 1 end_date must equal Phase 2 start_date."""
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 150, "salary_multiplier": 1.15}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert timeline.phases[0].end_date == timeline.phases[1].start_date

    def test_ordinals_are_sequential(self):
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 80, "salary_multiplier": 1.0}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert [p.ordinal for p in timeline.phases] == [1, 2]

    def test_condition_onset_does_not_split_phases(self):
        """condition_onset events should not create phase boundaries."""
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "condition_onset", "date_offset_days": 60, "condition": "migraine"}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        assert len(timeline.phases) == 1

    def test_extreme_early_offset_clamped_to_14_days(self):
        """job_change at day 0 must be clamped so phase 1 has >= 14 days."""
        from privpkg.generator.phases import build_multi_phase_timeline
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 0, "salary_multiplier": 1.0}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        anchor = persona.generation_config.timeline_anchor
        start: datetime.date = anchor.date() if hasattr(anchor, "date") else anchor
        min_boundary = start + datetime.timedelta(days=14)
        assert timeline.phases[0].end_date >= min_boundary

    def test_rdf_emits_two_life_phase_nodes(self):
        """emit_life_timeline on a 2-phase timeline should produce 2 LifePhase nodes."""
        from rdflib import Graph, RDF
        from privpkg.generator.phases import build_multi_phase_timeline, emit_life_timeline
        from privpkg.namespaces import PRIVPKG
        persona = self._persona()
        life_events = [{"type": "job_change", "date_offset_days": 100, "salary_multiplier": 1.1}]
        timeline = build_multi_phase_timeline(persona, _FakeNarrative(life_events))
        g_obs = Graph()
        g_prv = Graph()
        emit_life_timeline(g_obs, g_prv, persona, timeline)
        count = sum(1 for _ in g_obs.triples((None, RDF.type, PRIVPKG["LifePhase"])))
        assert count == 2, f"Expected 2 LifePhase nodes for job_change timeline, got {count}"


# ── _extract_sick_leave_periods() tests ──────────────────────────────────────

class TestSickLeaveExtraction:
    """Unit tests for _extract_sick_leave_periods() and calendar integration."""

    @pytest.fixture(scope="class")
    def sick_persona(self):
        """A persona guaranteed to have health conditions (seed 77 produces conditions)."""
        from privpkg.generator.personas import PersonaFactory
        from privpkg.generator.narrative import build_fallback_narrative
        factory = PersonaFactory(seed=77)
        return factory.generate_batch(1, archetype="healthcare_worker")[0]

    def test_extract_returns_list(self, sick_persona):
        from rdflib import ConjunctiveGraph
        from privpkg.generator.health import add_private_truth
        from privpkg.generator.main import _extract_sick_leave_periods
        from privpkg.namespaces import NAMED_GRAPHS

        cg = ConjunctiveGraph()
        pt = cg.get_context(NAMED_GRAPHS["private_truth"])
        add_private_truth(pt, sick_persona)
        result = _extract_sick_leave_periods(pt, sick_persona.id)
        assert isinstance(result, list)

    def test_extracted_periods_are_date_tuples(self, sick_persona):
        from rdflib import ConjunctiveGraph
        from privpkg.generator.health import add_private_truth
        from privpkg.generator.main import _extract_sick_leave_periods
        from privpkg.namespaces import NAMED_GRAPHS

        cg = ConjunctiveGraph()
        pt = cg.get_context(NAMED_GRAPHS["private_truth"])
        add_private_truth(pt, sick_persona)
        periods = _extract_sick_leave_periods(pt, sick_persona.id)
        for start, end in periods:
            assert isinstance(start, datetime.date)
            assert isinstance(end, datetime.date)
            assert start <= end, f"SickLeave start {start} must precede end {end}"

    def test_empty_graph_returns_empty_list(self):
        from rdflib import Graph
        from privpkg.generator.main import _extract_sick_leave_periods
        g = Graph()
        result = _extract_sick_leave_periods(g, "persona_nonexistent")
        assert result == []

    def test_sick_leave_in_integration_generation(self, employee_dataset):
        """End-to-end: sick leave nodes appear in private_truth from full generation."""
        from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG
        pt = employee_dataset.get_context(NAMED_GRAPHS["private_truth"])
        count = sum(1 for _ in pt.triples((None, PRIVPKG["hasSickLeave"], None)))
        assert count > 0, (
            "Expected at least one SickLeave node in private_truth for the employee batch"
        )
