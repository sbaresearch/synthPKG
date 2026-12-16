"""Rule-based sampling of the LLMP behaviour pillar (goals, needs, interests,
Big Five traits, decision style, constraints, narrative descriptions).

All string fields holding concepts carry LLMP labels resolvable through
``privpkg.llmp_vocab.concept``. No RDF is emitted here.
"""
from __future__ import annotations

import logging
import random
from dataclasses import dataclass

from privpkg import llmp_vocab

log = logging.getLogger(__name__)
from privpkg.config.generation_config import GenerationConfig
from privpkg.config.locale_config import LocaleConfig

BIG_FIVE = ("openness", "conscientiousness", "extraversion",
            "agreeableness", "neuroticism")


@dataclass(frozen=True)
class Goal:
    text: str
    goal_type: str
    priority: int
    activity_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Need:
    text: str
    need_type: str
    trigger: str
    priority: int
    activity_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Interest:
    target: str
    polarity: str
    strength: float
    activity_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class TraitAssessment:
    trait: str
    intensity: int
    expression: str


@dataclass(frozen=True)
class BehaviourProfile:
    goals: tuple[Goal, ...]
    needs: tuple[Need, ...]
    interests: tuple[Interest, ...]
    traits: tuple[TraitAssessment, ...]
    risk_attitude: str
    decision_speed: str
    collaboration_preference: str
    decision_criteria: tuple[str, ...]
    autonomy_level: float
    confidence_level: float
    information_seeking_level: float
    persistence_level: float
    must_do: tuple[str, ...]
    must_not_do: tuple[str, ...]
    should_do: tuple[str, ...]
    should_not_do: tuple[str, ...]
    may_do: tuple[str, ...]
    backstory: str
    personal_description: str
    social_description: str
    behavior_description: str
    # (facet, text, tag): writer activity_tags outside the closed vocabulary (or over the
    # 3-per-entry cap); dropped, not fatal, and surfaced in policy_report.json.
    dropped_activity_tags: tuple[tuple[str, str, str], ...] = ()


def validate_behaviour(gc: GenerationConfig) -> None:
    """Fail at construction time if an archetype lacks traits or decision config."""
    b = gc.behaviour
    if not b:
        raise ValueError("generation config is missing the required 'behaviour' block")
    problems = []
    for section in ("counts", "goals", "needs", "interests", "traits",
                    "decision", "constraints", "descriptions"):
        if section not in b:
            problems.append(f"  behaviour.{section} is missing")
    for name in gc.archetypes:
        for section in ("traits", "decision", "constraints"):
            sec = b.get(section, {})
            if name not in sec and "default" not in sec:
                problems.append(f"  archetype '{name}' has no behaviour.{section} "
                                f"entry and there is no default")
    if problems:
        raise ValueError("generation.yaml: incomplete behaviour block\n"
                         + "\n".join(problems))


def _pick(section: dict, archetype: str) -> dict:
    return section.get(archetype, section["default"])


def _clamp(x: float) -> float:
    return round(max(0.0, min(1.0, x)), 2)


def _weighted_sample(items: dict, archetype: str, k: int,
                     rng: random.Random) -> list[str]:
    """Weighted draw of k distinct ids; weights are per archetype with a default."""
    pool = list(items)
    out = []
    for _ in range(min(k, len(pool))):
        ws = [items[i]["weights"].get(archetype, items[i]["weights"]["default"])
              for i in pool]
        choice = rng.choices(pool, weights=ws)[0]
        out.append(choice)
        pool.remove(choice)
    return out


def _weighted_label(weights: dict, rng: random.Random) -> str:
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def _derived_levels(tv: dict[str, int], noise) -> tuple[float, float, float, float]:
    """Autonomy, confidence, information-seeking and persistence from the Big Five
    intensities; ``noise()`` is called once per level, in that order."""
    c_, e_, n_, o_ = (tv["conscientiousness"], tv["extraversion"],
                      tv["neuroticism"], tv["openness"])
    return (_clamp((c_ + e_) / 10 + noise()),
            _clamp((5 - n_ + e_) / 10 + noise()),
            _clamp((o_ + c_) / 10 + noise()),
            _clamp(c_ / 5 + noise()))


def sample_behaviour(*, archetype: str, age: int, job_title: str, city: str,
                     entertainment: list[str], dietary: str,
                     rng: random.Random, gc: GenerationConfig,
                     lc: LocaleConfig) -> BehaviourProfile:
    b = gc.behaviour
    fmt = {"age": age, "job_title": job_title, "city": city,
           "archetype_label": archetype.replace("_", " ")}
    lo, hi = b["counts"]["goals"]
    goal_ids = _weighted_sample(b["goals"], archetype, rng.randint(lo, hi), rng)
    goals = tuple(
        Goal(text=b["goals"][g]["text"].format(**fmt),
             goal_type=b["goals"][g]["type"], priority=len(goal_ids) - i)
        for i, g in enumerate(goal_ids))

    lo, hi = b["counts"]["needs"]
    need_ids = _weighted_sample(b["needs"], archetype, rng.randint(lo, hi), rng)
    needs = tuple(
        Need(text=b["needs"][n]["text"].format(**fmt),
             need_type=b["needs"][n]["type"],
             trigger=b["needs"][n]["trigger"].format(**fmt),
             priority=len(need_ids) - i)
        for i, n in enumerate(need_ids))

    interests = [Interest(e, "likes", round(rng.uniform(0.5, 1.0), 2))
                 for e in entertainment]
    interests.append(Interest(dietary, "prefers", round(rng.uniform(0.6, 1.0), 2)))
    lo, hi = b["counts"]["extra_interests"]
    taken = {i.target for i in interests}
    cat = {k: v for k, v in b["interests"].items() if v["target"] not in taken}
    for iid in _weighted_sample(cat, archetype, rng.randint(lo, hi), rng):
        interests.append(Interest(
            cat[iid]["target"], _weighted_label(b["polarity_weights"], rng),
            round(rng.uniform(0.5, 1.0), 2)))

    tcfg = _pick(b["traits"], archetype)
    traits = []
    for t in BIG_FIVE:
        mean, sd = tcfg[t]
        level = max(1, min(5, round(rng.gauss(mean, sd))))
        band = "low" if level <= 2 else "mid" if level == 3 else "high"
        traits.append(TraitAssessment(t, level, b["trait_expressions"][t][band]))
    tv = {t.trait: t.intensity for t in traits}

    dec = _pick(b["decision"], archetype)
    risk = _weighted_label(dec["risk_attitude"], rng)
    speed = _weighted_label(dec["decision_speed"], rng)
    collab = _weighted_label(dec["collaboration_preference"], rng)
    crit_ids = list(dec["decision_criteria"])
    crit_n = min(len(crit_ids), rng.randint(2, 3))
    criteria = []
    for _ in range(crit_n):
        c = rng.choices(crit_ids, weights=[dec["decision_criteria"][x] for x in crit_ids])[0]
        criteria.append(c)
        crit_ids.remove(c)

    autonomy, confidence, info_seek, persistence = _derived_levels(
        tv, lambda: rng.gauss(0, 0.05))

    con = _pick(b["constraints"], archetype)
    desc = b["descriptions"]

    def text(key: str) -> str:
        return rng.choice(desc[key]).format(**fmt)

    return BehaviourProfile(
        goals=goals, needs=needs, interests=tuple(interests), traits=tuple(traits),
        risk_attitude=risk, decision_speed=speed, collaboration_preference=collab,
        decision_criteria=tuple(criteria),
        autonomy_level=autonomy, confidence_level=confidence,
        information_seeking_level=info_seek, persistence_level=persistence,
        must_do=tuple(con["must_do"]), must_not_do=tuple(con["must_not_do"]),
        should_do=tuple(con["should_do"]), should_not_do=tuple(con["should_not_do"]),
        may_do=tuple(con["may_do"]),
        backstory=text("backstory"), personal_description=text("personal"),
        social_description=text("social"), behavior_description=text("behavior"))


def behaviour_rng(seed: int) -> random.Random:
    """The behaviour sampler's own RNG stream.

    Salted with a string (hashed via sha512 by ``random``, so it is
    process-independent) so it does not replay the sensor generator's
    ``Random(persona.seed)`` stream.
    """
    return random.Random(f"behaviour:{seed}")


def ensure_behaviour(persona) -> BehaviourProfile:
    """Return ``persona.behaviour``, sampling it from ``behaviour_rng(persona.seed)`` if unset."""
    if persona.behaviour is None:
        persona.behaviour = sample_behaviour(
            archetype=persona.archetype, age=persona.age,
            job_title=persona.job_title, city=persona.city,
            entertainment=persona.entertainment_preferences,
            dietary=persona.dietary_preference,
            rng=behaviour_rng(persona.seed),
            gc=persona.generation_config, lc=persona.locale_config)
    return persona.behaviour


# ---------------------------------------------------------------------------
# LLM-written behaviour block: prompt spec and strict validation
# ---------------------------------------------------------------------------

_SCHEMES = {
    "goal": "GoalTypeScheme", "need": "NeedTypeScheme",
    "polarity": "PreferencePolarityScheme", "trait": "BigFiveTraitScheme",
    "risk": "RiskAttitudeScheme", "speed": "DecisionSpeedScheme",
    "collab": "CollaborationPreferenceScheme", "criterion": "DecisionCriterionScheme",
}


def _spec_labels(key: str) -> str:
    return ", ".join(llmp_vocab.labels(_SCHEMES[key]))


def _activity_keys() -> tuple[str, ...]:
    from privpkg.policy_vocab import load_vocabulary
    return tuple(sorted(load_vocabulary().activities))


def _build_spec() -> tuple[str, str]:
    """(example object, rules text) for the writer prompts."""
    example = """\
"behaviour": {
    "goals": [{"text": "a concrete goal of this person", "type": "primaryGoal", "priority": 2,
               "activity_tags": ["learning"]},
              {"text": "another goal", "type": "learningGoal", "priority": 1}],
    "needs": [{"text": "a need", "type": "functionalNeed", "trigger": "when the need arises", "priority": 1}],
    "interests": [{"target": "a topic or activity", "polarity": "likes", "strength": 0.7,
                   "activity_tags": ["chess"]}],
    "traits": {
      "openness": {"intensity": 4, "expression": "how it shows in daily life"},
      "conscientiousness": {"intensity": 3, "expression": "..."},
      "extraversion": {"intensity": 2, "expression": "..."},
      "agreeableness": {"intensity": 4, "expression": "..."},
      "neuroticism": {"intensity": 2, "expression": "..."}
    },
    "decision": {"risk_attitude": "riskNeutral", "decision_speed": "decisionSpeedModerate",
                 "collaboration_preference": "collaborationPreferenceConsultative",
                 "criteria": ["costCriterion", "trustCriterion"]},
    "constraints": {"must_do": ["..."], "must_not_do": ["..."], "should_do": ["..."],
                    "should_not_do": ["..."], "may_do": ["..."]},
    "descriptions": {"backstory": "...", "personal": "...", "social": "...", "behavior": "..."}
  }"""
    rules = f"""\
Behaviour rules (the "behaviour" object is required and checked strictly):
- goals: 2-4 entries, priority is an integer (higher = more important), type is one of: {_spec_labels("goal")}
- needs: 1-3 entries, priority is an integer, type is one of: {_spec_labels("need")}
- interests: 1-3 EXTRA entries (not the entertainment preferences or the diet), polarity is one of: {_spec_labels("polarity")}; strength is a number from 0 to 1
- activity_tags (optional, on goals, needs and interests): 0-3 keys, ONLY from this list (anything else is discarded): {", ".join(_activity_keys())}
- traits: exactly the five keys openness, conscientiousness, extraversion, agreeableness, neuroticism; intensity is an integer 1-5 (1 = very low, 5 = very high); expression is one short sentence
- decision.risk_attitude is one of: {_spec_labels("risk")}
- decision.decision_speed is one of: {_spec_labels("speed")}
- decision.collaboration_preference is one of: {_spec_labels("collab")}
- decision.criteria: 1-3 entries from: {_spec_labels("criterion")}
- constraints: five lists of short rules the person follows
- descriptions: backstory is a life story of 4-6 sentences (background, work path, household, place, interests); personal, social and behavior are 3-5 sentences each about daily life, relationships and habits; all consistent with the persona
- behaviour enums must match the listed values exactly"""
    return example, rules


BEHAVIOUR_EXAMPLE, BEHAVIOUR_RULES = _build_spec()
BEHAVIOUR_JSON_SPEC: str = BEHAVIOUR_EXAMPLE + "\n\n" + BEHAVIOUR_RULES


class BehaviourValidationError(ValueError):
    """The writer's behaviour block is malformed; ``errors`` lists every defect."""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("invalid behaviour block: " + "; ".join(self.errors))


def _local(scheme_key: str, value, where: str, errors: list[str]) -> str | None:
    """Canonical LLMP local name for ``value``, or None (recording an error)."""
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{where}: expected a label string")
        return None
    try:
        iri = str(llmp_vocab.concept(_SCHEMES[scheme_key], value))
    except KeyError:
        errors.append(f"{where}: unknown label {value!r}; allowed: {_spec_labels(scheme_key)}")
        return None
    return iri[len(str(llmp_vocab.LLMPV)):]


def _text(d, key: str, where: str, errors: list[str]) -> str:
    v = d.get(key) if isinstance(d, dict) else None
    if not isinstance(v, str) or not v.strip():
        errors.append(f"{where}.{key}: expected a non-empty string")
        return ""
    return v.strip()


def _int(v, lo: int | None, hi: int | None, where: str, errors: list[str]) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        errors.append(f"{where}: expected an integer")
        return 0
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        errors.append(f"{where}: {v} outside {lo}..{hi}")
    return v


def _entries(d: dict, key: str, lo: int, hi: int, errors: list[str]) -> list[dict]:
    v = d.get(key)
    if not isinstance(v, list):
        errors.append(f"{key}: expected a list")
        return []
    if not lo <= len(v) <= hi:
        errors.append(f"{key}: expected {lo}-{hi} entries, got {len(v)}")
    out = []
    for i, e in enumerate(v):
        if isinstance(e, dict):
            out.append(e)
        else:
            errors.append(f"{key}[{i}]: expected an object")
    return out


def _tags(entry: dict, where: str, errors: list[str], dropped: list) -> tuple[str, ...]:
    """Optional ``activity_tags``: up to 3 keys of the closed activity vocabulary.

    Unknown keys and keys beyond the third are dropped and appended to ``dropped``
    as ``(where, text, tag)``: a stray tag costs one policy hook, not the run.
    A non-list value is still a shape error.
    """
    v = entry.get("activity_tags")
    if v is None:
        return ()
    if not isinstance(v, list):
        errors.append(f"{where}.activity_tags: expected a list of 0-3 keys")
        return ()
    allowed = set(_activity_keys())
    text = str(entry.get("text") or entry.get("target") or "")
    out: list[str] = []
    for t in v:
        if isinstance(t, str) and t in allowed and len(out) < 3:
            if t not in out:
                out.append(t)
        elif not (isinstance(t, str) and t in out):
            dropped.append((where, text, str(t)))
    return tuple(out)


def _rank(items: list, priorities: list[int]) -> list[int]:
    """Priorities as given when distinct; otherwise re-ranked by list order (first = highest)."""
    if len(set(priorities)) == len(priorities):
        return priorities
    return [len(items) - i for i in range(len(items))]


def profile_from_dict(d: dict, *, entertainment: list[str], dietary: str) -> BehaviourProfile:
    """Build a BehaviourProfile from the writer's ``behaviour`` block.

    Raises BehaviourValidationError listing every defect found; any unexpected
    exception on a malformed shape is converted to the same typed error.
    """
    try:
        return _profile_from_dict(d, entertainment, dietary)
    except BehaviourValidationError:
        raise
    except Exception as exc:  # malformed JSON shape we did not anticipate
        raise BehaviourValidationError(
            [f"behaviour: malformed ({type(exc).__name__}: {exc})"]) from exc


def _profile_from_dict(d: dict, entertainment: list[str], dietary: str) -> BehaviourProfile:
    if not isinstance(d, dict) or not d:
        raise BehaviourValidationError(["behaviour: missing"])
    errors: list[str] = []
    dropped: list[tuple[str, str, str]] = []

    gs = _entries(d, "goals", 2, 4, errors)
    goal_rows = [(_text(g, "text", f"goals[{i}]", errors),
                  _local("goal", g.get("type"), f"goals[{i}].type", errors),
                  _int(g.get("priority"), None, None, f"goals[{i}].priority", errors),
                  _tags(g, f"goals[{i}]", errors, dropped))
                 for i, g in enumerate(gs)]
    ns = _entries(d, "needs", 1, 3, errors)
    need_rows = [(_text(n, "text", f"needs[{i}]", errors),
                  _local("need", n.get("type"), f"needs[{i}].type", errors),
                  _text(n, "trigger", f"needs[{i}]", errors),
                  _int(n.get("priority"), None, None, f"needs[{i}].priority", errors),
                  _tags(n, f"needs[{i}]", errors, dropped))
                 for i, n in enumerate(ns)]

    extra = []
    for i, it in enumerate(_entries(d, "interests", 1, 3, errors)):
        target = _text(it, "target", f"interests[{i}]", errors)
        pol = _local("polarity", it.get("polarity"), f"interests[{i}].polarity", errors)
        st = it.get("strength", 0.7)
        if isinstance(st, bool) or not isinstance(st, (int, float)):
            errors.append(f"interests[{i}].strength: expected a number")
            st = 0.7
        extra.append(Interest(target, pol or "", _clamp(float(st)),
                              _tags(it, f"interests[{i}]", errors, dropped)))

    traits_in = d.get("traits")
    traits = []
    if not isinstance(traits_in, dict):
        errors.append("traits: expected an object")
    else:
        if set(traits_in) != set(BIG_FIVE):
            errors.append(f"traits: expected exactly {', '.join(BIG_FIVE)}; got "
                          f"{', '.join(sorted(map(str, traits_in))) or 'none'}")
        for t in BIG_FIVE:
            tv = traits_in.get(t)
            if not isinstance(tv, dict):
                if t in traits_in:
                    errors.append(f"traits.{t}: expected an object")
                continue
            traits.append(TraitAssessment(
                t, _int(tv.get("intensity"), 1, 5, f"traits.{t}.intensity", errors),
                _text(tv, "expression", f"traits.{t}", errors)))

    dec = d.get("decision")
    risk = speed = collab = None
    criteria: list[str] = []
    if not isinstance(dec, dict):
        errors.append("decision: expected an object")
    else:
        risk = _local("risk", dec.get("risk_attitude"), "decision.risk_attitude", errors)
        speed = _local("speed", dec.get("decision_speed"), "decision.decision_speed", errors)
        collab = _local("collab", dec.get("collaboration_preference"),
                        "decision.collaboration_preference", errors)
        cs = dec.get("criteria")
        if not isinstance(cs, list) or not 1 <= len(cs) <= 3:
            errors.append("decision.criteria: expected a list of 1-3 labels")
        else:
            for i, c in enumerate(cs):
                lab = _local("criterion", c, f"decision.criteria[{i}]", errors)
                if lab and lab not in criteria:
                    criteria.append(lab)

    con = d.get("constraints")
    lists: dict[str, tuple[str, ...]] = {}
    if not isinstance(con, dict):
        errors.append("constraints: expected an object")
    else:
        for k in ("must_do", "must_not_do", "should_do", "should_not_do", "may_do"):
            v = con.get(k)
            if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
                errors.append(f"constraints.{k}: expected a list of strings")
            else:
                lists[k] = tuple(x.strip() for x in v)
    desc = d.get("descriptions")
    if not isinstance(desc, dict):
        errors.append("descriptions: expected an object")
        desc = {}
    texts = {k: _text(desc, k, "descriptions", errors)
             for k in ("backstory", "personal", "social", "behavior")}

    if errors:
        raise BehaviourValidationError(errors)

    gp = _rank(goal_rows, [r[2] for r in goal_rows])
    np_ = _rank(need_rows, [r[3] for r in need_rows])
    interests = [Interest(e, "likes", 0.75) for e in entertainment]
    if dietary:
        interests.append(Interest(dietary, "prefers", 0.8))
    interests.extend(extra)
    autonomy, confidence, info_seek, persistence = _derived_levels(
        {t.trait: t.intensity for t in traits}, lambda: 0.0)
    return BehaviourProfile(
        goals=tuple(Goal(r[0], r[1], p, r[3]) for r, p in zip(goal_rows, gp)),
        needs=tuple(Need(r[0], r[1], r[2], p, r[4]) for r, p in zip(need_rows, np_)),
        interests=tuple(interests), traits=tuple(traits),
        risk_attitude=risk, decision_speed=speed, collaboration_preference=collab,
        decision_criteria=tuple(criteria),
        autonomy_level=autonomy, confidence_level=confidence,
        information_seeking_level=info_seek, persistence_level=persistence,
        must_do=lists["must_do"], must_not_do=lists["must_not_do"],
        should_do=lists["should_do"], should_not_do=lists["should_not_do"],
        may_do=lists["may_do"],
        backstory=texts["backstory"], personal_description=texts["personal"],
        social_description=texts["social"], behavior_description=texts["behavior"],
        dropped_activity_tags=tuple(dropped))


def apply_written_behaviour(persona, narrative) -> str:
    """Adopt the writer's behaviour block on ``persona``; return "writer" or "rules".

    Rule-based narratives carry no block and leave the sampled profile untouched.
    Raises ``BehaviourValidationError`` when the block is present but invalid.
    """
    block = getattr(narrative, "behaviour", None)
    if not block:
        return "rules"
    if getattr(persona, "travel_behaviour", None) is None and getattr(persona, "behaviour", None) is not None:
        persona.travel_behaviour = persona.behaviour   # the trip plan stays as stated in the facts
    persona.behaviour = profile_from_dict(
        block, entertainment=persona.entertainment_preferences,
        dietary=persona.dietary_preference)
    if persona.behaviour.dropped_activity_tags:
        log.warning("persona %s: dropped %d writer activity_tags outside the vocabulary: %s",
                    getattr(persona, "id", "?"), len(persona.behaviour.dropped_activity_tags),
                    "; ".join(f"{w}={t!r}" for w, _, t in persona.behaviour.dropped_activity_tags))
    return "writer"


def _profile_view(p: BehaviourProfile) -> dict:
    """The writer-block shape of a BehaviourProfile (labels only, no RDF)."""
    return {
        "goals": [{"type": g.goal_type, "text": g.text} for g in p.goals],
        "needs": [{"type": n.need_type, "text": n.text} for n in p.needs],
        "traits": {t.trait: {"intensity": t.intensity} for t in p.traits},
        "decision": {"risk_attitude": p.risk_attitude, "decision_speed": p.decision_speed,
                     "collaboration_preference": p.collaboration_preference},
        "constraints": {"must_do": list(p.must_do), "must_not_do": list(p.must_not_do)},
    }


def behaviour_text(block: dict | BehaviourProfile | None) -> str:
    """Compact plain-text behaviour summary (<= ~8 lines, no RDF terms) for prompts.

    Accepts the writer's raw block or a BehaviourProfile; '' when there is nothing.
    One formatter serves the SynthPKG critic/refiner context and the baseline arm's
    later steps and critic.
    """
    if isinstance(block, BehaviourProfile):
        block = _profile_view(block)
    if not block:
        return ""
    out = ["Behaviour:"]
    goals = [f"{g.get('type', '')}: {g.get('text', '')}" for g in block.get("goals", [])]
    needs = [f"{x.get('type', '')}: {x.get('text', '')}" for x in block.get("needs", [])]
    if goals:
        out.append("  Goals: " + "; ".join(goals))
    if needs:
        out.append("  Needs: " + "; ".join(needs))
    traits = block.get("traits", {})
    if traits:
        out.append("  Traits: " + ", ".join(
            f"{k}={v.get('intensity', '?')}" for k, v in traits.items()))
    d = block.get("decision", {})
    if d:
        out.append(f"  Decisions: risk={d.get('risk_attitude', '?')}, "
                   f"speed={d.get('decision_speed', '?')}, "
                   f"collaboration={d.get('collaboration_preference', '?')}")
    c = block.get("constraints", {})
    if c.get("must_do") or c.get("must_not_do"):
        out.append("  Constraints: must " + ", ".join(c.get("must_do", []))
                   + " | must not " + ", ".join(c.get("must_not_do", [])))
    return "\n".join(out)
