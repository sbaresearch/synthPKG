"""T4 — backbone dates are immutable during refinement patch application.

For each of the five patch categories, applying a representative patch must
leave the backbone-date signature unchanged; a deliberately malformed patch
that smuggles a dated life-plan entry must raise BackboneMutationError; and no
refinement code may import rdflib (patches are compiled to RDF downstream by
the deterministic projections, never directly).
"""
from __future__ import annotations

import dataclasses
import inspect
import json

import pytest

from privpkg.generator import narrative as narrative_mod
from privpkg.generator.narrative import (
    BackboneMutationError,
    BehavioralTexture,
    CausalChainItem,
    EmergentItems,
    GroundingRefinement,
    PersonaRefinement,
    SocialCoherenceRefinement,
    _parse_refinement,
    apply_refinement,
    assert_backbone_unchanged,
    backbone_date_signature,
    build_fallback_story,
)


@pytest.fixture()
def story():
    s = build_fallback_story(
        archetype="academic_researcher", health_profiles=["migraine"],
        coauthor_name="Eva Berger", coauthor_org="TU Wien",
        confidential_project="Project Aurora", seed=42)
    # give the backbone something date-bearing to protect
    s.life_events = [{"type": "job_change", "date_offset_days": 120,
                      "salary_multiplier": 1.2}]
    s.life_plan = {"life_stage": "mid_career", "relationship_status": "married",
                   "parenting": [{"year_offset": -3, "child_name": "Mia"}]}
    return s


_CATEGORY_PATCHES = {
    "grounding": PersonaRefinement(grounding=GroundingRefinement(
        merchant_renames={"Grocery Merchant 0": "BILLA Mariahilfer Str."},
        meeting_title_renames={"checkpoint 1": "1:1 with Dr. Weber"})),
    "causal_chains": PersonaRefinement(causal_chains=[CausalChainItem(
        trigger="migraine", effect_domain="finance",
        description="migraine flare triggers pharmacy purchase",
        items=[{"merchant": "Apotheke zur Hoffnung", "category": "pharmacy",
                "amount_eur": 14.9, "recurring": False}])]),
    "behavioral_texture": PersonaRefinement(behavioral_texture=BehavioralTexture(
        transaction_time_bias="evening", weekend_splurge_category="restaurant")),
    "social_coherence": PersonaRefinement(social_coherence=SocialCoherenceRefinement(
        contact_mentions_in_emails={"Re: meeting notes": "Re: notes for Eva Berger"})),
    "emergent_items": PersonaRefinement(emergent_items=EmergentItems(
        extra_meetings=[{"title": "Grant review with Eva", "category": "work",
                         "duration_h": 1}],
        extra_transactions=[{"merchant": "Cafe Central", "category": "cafe",
                             "amount_eur": 9.8, "recurring": False}],
        extra_contacts=[{"name": "Jonas Pichler", "role": "PhD student",
                         "org": "TU Wien", "relationship_type": "professional"}])),
}


@pytest.mark.parametrize("category", sorted(_CATEGORY_PATCHES))
def test_patch_category_leaves_backbone_dates_unchanged(story, category):
    before = backbone_date_signature(story)
    refined = apply_refinement(story, _CATEGORY_PATCHES[category])
    assert backbone_date_signature(refined) == before
    assert_backbone_unchanged(before, refined)  # must not raise


def test_malformed_patch_raises_backbone_mutation_error(story):
    before = backbone_date_signature(story)
    bad = PersonaRefinement(life_plan_refinement={
        "parenting": [{"year_offset": 2, "child_name": "Neo"}]})
    mutated = apply_refinement(story, bad)
    with pytest.raises(BackboneMutationError):
        assert_backbone_unchanged(before, mutated)


def test_backbone_signature_tracks_life_event_dates(story):
    before = backbone_date_signature(story)
    shifted = dataclasses.replace(
        story, life_events=[{**story.life_events[0], "date_offset_days": 121}])
    with pytest.raises(BackboneMutationError):
        assert_backbone_unchanged(before, shifted)


def test_parser_strips_date_bearing_life_plan_keys():
    raw = json.dumps({
        "life_plan_refinement": {
            "life_stage": "mid_career",
            "relationship_status": "married",
            "partner_name": "Eva Berger",
            "parenting": [{"year_offset": 1, "child_name": "Neo"}],
            "moved_city": {"year_offset": 2, "city": "Graz", "tenure": "rental"},
        },
    })
    notes: list[str] = []
    ref = _parse_refinement(raw, notes)
    assert ref.life_plan_refinement.get("life_stage") == "mid_career"
    assert ref.life_plan_refinement.get("partner_name") == "Eva Berger"
    assert "parenting" not in ref.life_plan_refinement
    assert "moved_city" not in ref.life_plan_refinement


def test_patch_schemas_have_no_date_fields():
    """A date must be structurally unreachable in the five category schemas."""
    banned = ("date", "day", "interval", "year", "offset", "when", "time")
    for cls in (GroundingRefinement, CausalChainItem, BehavioralTexture,
                SocialCoherenceRefinement, EmergentItems):
        for f in dataclasses.fields(cls):
            # transaction_time_bias is a time-of-day *label* pool, not a date
            if (cls, f.name) == (BehavioralTexture, "transaction_time_bias"):
                continue
            assert not any(b in f.name.lower() for b in banned), \
                f"{cls.__name__}.{f.name} looks date-bearing"


def test_refinement_module_does_not_import_rdflib():
    src = inspect.getsource(narrative_mod)
    assert "import rdflib" not in src
    assert "from rdflib" not in src
