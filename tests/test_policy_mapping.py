import yaml
from pathlib import Path

from tests.grounding_helpers import REF_SEED, persona_with, retiree_with
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.namespaces import DATA
from privpkg.policy_vocab import load_vocabulary, matching_keys
from privpkg.generator.policy import map_targets

LOCALES = Path(__file__).parent.parent / "privpkg" / "config" / "locales"

# Pool targets that deliberately map to no activity key (small, documented).
UNMAPPED_ALLOWED = {
    # goals / needs: no observable activity behind them
    "Advance my career as {job_title}",
    "Finish and publish current work",
    "Make frequent travel less tiring and better organised",
    "Avoid unnecessary exposure of my personal data",
    "Find reliable tools and services that fit my daily routine",
    "Pass on my experience to younger colleagues",
    "Clear, timely information before deciding",
    "A reliable and predictable schedule",
    "Reassurance and emotional support",
    "Fast tools that save time on routine tasks",
    "Recognition for the work I do",
    "Reliable people to ask for help",
    "Prompt updates about changes that affect me",
    # dietary: the absence of a restriction
    "omnivore",
    # collateral of the privacy exclusion ("private" in the text)
    "Keep a healthy balance between work and private life",
    "keep children's data private",
    # constraints: privacy, security, compliance and work-conduct rules that leave
    # no trace as a leisure/health/spending activity
    "back up research data", "carry valid travel documents", "check in online ahead of travel",
    "cite sources accurately", "comply with tax and company law", "disclose investor information",
    "discuss patients outside of work", "document every shift", "extend trips for leisure",
    "fabricate or misreport data", "ignore security warnings", "keep contact with home country",
    "keep residence and visa paperwork current", "leave dependents unsupervised",
    "leave devices unattended", "maintain patient confidentiality", "miss registration deadlines",
    "pivot when the market demands", "plagiarise coursework", "plan the week in advance",
    "protect confidential personal data", "protect unpublished results",
    "rely on a single contact abroad", "review privacy settings regularly",
    "share bank details by phone", "share drafts before they are ready",
    "share health details with strangers", "swap shifts with colleagues", "take part-time work",
    "try new tools after checking reviews", "use public wifi for banking",
}


def test_persona42_mapping():
    p = persona_with(REF_SEED)
    mapped, unmapped = map_targets(p, p.behaviour, load_vocabulary())
    by_text = {t.text: t for t in mapped}
    assert by_text["non-fiction books"].keys == ("reading",)
    assert by_text["non-fiction books"].source_iri == DATA[f"{p.id}_entertainment_1"]
    assert by_text["jazz"].keys == ("concert",)
    assert by_text["jazz"].source_iri == DATA[f"{p.id}_entertainment_2"]
    assert by_text["photography"].polarity == "dislikes"
    assert by_text["vegetarian"].keys == ("healthy_eating",)
    assert by_text["vegetarian"].source_iri == DATA[f"{p.id}_dietary"]
    assert by_text["Avoid burnout and chronic overwork"].keys == ("sleep_hygiene",)
    assert "Reassurance and emotional support" in {t.text for t in unmapped}


def test_retiree_must_do_maps_to_checkup():
    p = retiree_with(42)
    mapped, _ = map_targets(p, p.behaviour, load_vocabulary())
    must = [t for t in mapped if t.facet == "must_do"]
    assert must[0].keys == ("health_checkup",)
    assert must[0].source_iri == DATA[f"{p.id}_constraint_must_do_0"]


def _pool_targets():
    b = DEFAULT_GEN_CONFIG.behaviour
    out = [("goal", g["text"]) for g in b["goals"].values()]
    out += [("need", n["text"]) for n in b["needs"].values()]
    out += [("interest", i["target"]) for i in b["interests"].values()]
    for con in b["constraints"].values():
        out += [(f, t) for f, ts in con.items() for t in ts]
    for f in sorted(LOCALES.glob("*.yaml")):
        d = yaml.safe_load(f.read_text())
        for ents in (d.get("entertainment") or {}).values():
            out += [("entertainment", e) for e in ents]
        out += [("dietary", x) for x in d.get("dietary_default_pool") or []]
        out += [("dietary", x) for x in d.get("dietary_orders") or {}]
    return out


def test_config_pools_map_or_are_allow_listed():
    vocab = load_vocabulary()
    stray = sorted({t for _, t in _pool_targets()
                    if not matching_keys(vocab, t) and t not in UNMAPPED_ALLOWED})
    assert stray == [], f"unmapped pool targets not in the allow-list: {stray}"
    assert len(UNMAPPED_ALLOWED) <= 50


def test_pool_coverage_counts():
    targets = {t for _, t in _pool_targets()}
    vocab = load_vocabulary()
    unmapped = {t for t in targets if not matching_keys(vocab, t)}
    assert unmapped == UNMAPPED_ALLOWED & targets
    print(f"mapped={len(targets) - len(unmapped)} unmapped={len(unmapped)}")


def test_privacy_rule_is_unmapped_not_family_time():
    from dataclasses import replace
    p = persona_with(REF_SEED)
    prof = replace(p.behaviour, must_not_do=("keep children's data private",),
                   should_do=("rotate the password and review account security",),
                   goals=p.behaviour.goals[:1] and (replace(p.behaviour.goals[0],
                         text="Spend more time with family and close friends"),))
    mapped, unmapped = map_targets(p, prof, load_vocabulary())
    assert {t.text for t in unmapped} >= {"keep children's data private",
                                          "rotate the password and review account security"}
    goal = [t for t in mapped if t.facet == "goal"]
    assert goal and goal[0].keys == ("family_time",)
    assert not [t for t in mapped if t.facet in ("must_not_do", "should_do")
                and ("data" in t.text or "password" in t.text)]


def test_writer_tags_union_with_lexicon():
    from privpkg.generator.behaviour import profile_from_dict
    from tests.test_realism import valid_behaviour_block
    b = valid_behaviour_block(); b["goals"][0]["activity_tags"] = ["focus_time"]
    p = persona_with(7)
    prof = profile_from_dict(b, entertainment=p.entertainment_preferences, dietary=p.dietary_preference)
    mapped, _ = map_targets(p, prof, load_vocabulary())
    goal0 = next(t for t in mapped if t.source_iri == DATA[f"{p.id}_goal_0"])
    assert "focus_time" in goal0.keys


def test_writer_tag_on_privacy_text_is_dropped():
    from privpkg.generator.behaviour import profile_from_dict
    from tests.test_realism import valid_behaviour_block
    b = valid_behaviour_block()
    b["goals"][0]["text"] = "Review privacy settings"
    b["goals"][0]["activity_tags"] = ["focus_time"]
    p = persona_with(7)
    prof = profile_from_dict(b, entertainment=p.entertainment_preferences, dietary=p.dietary_preference)
    mapped, unmapped = map_targets(p, prof, load_vocabulary())
    iri = DATA[f"{p.id}_goal_0"]
    assert all(t.source_iri != iri for t in mapped)
    assert any(t.source_iri == iri for t in unmapped)
