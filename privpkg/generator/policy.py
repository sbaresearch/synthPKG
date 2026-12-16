"""Preference policy: map persona card targets to the closed activity vocabulary."""
from __future__ import annotations

import dataclasses
import random
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable, Mapping, Sequence, TypeVar

from rdflib import URIRef

from privpkg.generator.behaviour import BehaviourProfile
from privpkg.generator.grounding import _COLLAB_SIGN, _risk_sign
from privpkg.namespaces import DATA, PRIVPKG
from privpkg.policy_vocab import _METRIC_CAP, Vocabulary, is_excluded, matching_keys

T = TypeVar("T")

CONSTRAINT_FACETS = ("must_do", "must_not_do", "should_do", "should_not_do", "may_do")


@dataclass(frozen=True)
class FacetTag:
    facet: str      # goal, need, interest, entertainment, dietary, or a constraint facet
    source_iri: URIRef
    text: str
    keys: tuple[str, ...]
    polarity: str = ""
    strength: float = 1.0
    priority: int = 0


def source_iri_for(persona, facet: str, index: int = 0) -> URIRef:
    """IRI of the card node a facet came from (same scheme as llmp_persona.add_behaviour)."""
    if facet == "dietary":
        return DATA[f"{persona.id}_dietary"]
    if facet in ("goal", "need", "entertainment"):
        return DATA[f"{persona.id}_{facet}_{index}"]
    if facet == "interest":
        return DATA[f"{persona.id}_interest_{index}"]
    if facet in CONSTRAINT_FACETS:
        return DATA[f"{persona.id}_constraint_{facet}_{index}"]
    raise ValueError(f"unknown facet {facet!r}")


def _keys(vocab: Vocabulary, text: str, tags: tuple[str, ...]) -> tuple[str, ...]:
    if is_excluded(vocab, text):
        return ()
    return tuple(sorted(set(matching_keys(vocab, text)) | set(tags)))


def map_targets(persona, profile: BehaviourProfile, vocab: Vocabulary
                ) -> tuple[tuple[FacetTag, ...], tuple[FacetTag, ...]]:
    """(mapped, unmapped) facet tags. Keys = lexicon matches union writer activity_tags."""
    tags: list[FacetTag] = []
    tag = lambda o: tuple(getattr(o, "activity_tags", ()) or ())

    for i, g in enumerate(profile.goals):
        tags.append(FacetTag("goal", source_iri_for(persona, "goal", i), g.text,
                             _keys(vocab, g.text, tag(g)), priority=g.priority))
    for i, n in enumerate(profile.needs):
        tags.append(FacetTag("need", source_iri_for(persona, "need", i), n.text,
                             _keys(vocab, f"{n.text} {n.trigger}", tag(n)), priority=n.priority))

    ent = list(persona.entertainment_preferences)
    extra = 0
    for it in profile.interests:
        if it.target in ent:
            facet, iri = "entertainment", source_iri_for(persona, "entertainment", ent.index(it.target))
        elif it.target == persona.dietary_preference:
            facet, iri = "dietary", source_iri_for(persona, "dietary")
        else:
            facet, iri = "interest", source_iri_for(persona, "interest", extra)
            extra += 1
        tags.append(FacetTag(facet, iri, it.target, _keys(vocab, it.target, tag(it)),
                             polarity=it.polarity, strength=it.strength))

    for facet in CONSTRAINT_FACETS:
        for i, text in enumerate(getattr(profile, facet)):
            tags.append(FacetTag(facet, source_iri_for(persona, facet, i), text,
                                 _keys(vocab, text, ())))

    return (tuple(t for t in tags if t.keys), tuple(t for t in tags if not t.keys))


# ---------------------------------------------------------------------------
# BehaviourPolicy
# ---------------------------------------------------------------------------

W_MIN, W_MAX = 0.2, 2.0
_NEGATORS = ("skip ", "neglect ", "miss ", "stop ", "forget ")
_REFACET = {"must_not_do": "must_do", "should_not_do": "should_do"}
_LEAD_DAYS = {"decisionSpeedImpulsive": 0.3, "decisionSpeedQuick": 0.5,
              "decisionSpeedModerate": 1.0, "decisionSpeedSlow": 1.5}
_FAMILY_ROLES = ("family", "partner", "spouse", "child", "parent", "sibling", "cousin")
_SOCIAL_ROLES = ("friend", "neighbour", "gym partner", "travel companion")
_PROFESSIONAL_ROLES = ("doctor", "colleague")
_FAMILY_BUMPED = ("family", "partner", "spouse", "child", "parent", "sibling")
_LEISURE_KEYS = frozenset({"museum", "hiking", "photography"})
_CAREER_KEYS = frozenset({"networking", "learning"})
_DAYS_POOL = {"weekday": range(0, 5), "weekend": range(5, 7), "any": range(0, 7)}


def clampw(w: float) -> float:
    return min(W_MAX, max(W_MIN, w))


def _frozen(d: Mapping) -> Mapping:
    return MappingProxyType(dict(d))


def weight(mapping: Mapping[str, float], key: str) -> float:
    """Weight of ``key``; a missing key is neutral (1.0)."""
    return mapping.get(key, 1.0)


def policy_rng(seed: int, stream: str) -> random.Random:
    return random.Random(f"policy:{seed}:{stream}")


@dataclass(frozen=True)
class Intent:
    key: str
    domain: str
    cadence_per_week: float
    time_window: tuple[int, int]
    weekdays: tuple[int, ...]
    with_role: str | None
    place_type: str | None
    event_title: str | None
    source_iri: URIRef
    priority: int


@dataclass(frozen=True)
class Decision:
    lead_days_factor: float = 1.0
    price_factor: float = 1.0
    adherence: float = 1.0
    companion_share: float = 1.0
    may_do_scale: float = 1.0


def _neutral_map() -> Mapping:
    return _frozen({})


@dataclass(frozen=True)
class BehaviourPolicy:
    enabled: bool = False
    place_affinity: Mapping[str, float] = field(default_factory=_neutral_map)
    merchant_affinity: Mapping[str, float] = field(default_factory=_neutral_map)
    recurring_intents: tuple[Intent, ...] = ()
    forbidden: Mapping[str, str] = field(default_factory=_neutral_map)
    banned_places: frozenset[str] = frozenset()
    banned_merchants: frozenset[str] = frozenset()
    channel_mix: Mapping[str, float] = field(default_factory=_neutral_map)
    contact_attention: Mapping[str, float] = field(default_factory=_neutral_map)
    hour_envelope: tuple[tuple[float, ...], tuple[float, ...]] | None = None
    travel_bias: Mapping[str, float] = field(default_factory=_neutral_map)
    goal_trends: Mapping[str, float] = field(default_factory=_neutral_map)
    decision: Decision = Decision()
    provenance: Mapping[str, URIRef] = field(default_factory=_neutral_map)
    mapped: tuple[FacetTag, ...] = ()
    unmapped: tuple[FacetTag, ...] = ()


def neutral_policy() -> BehaviourPolicy:
    """Identity policy: every consumer is a no-op and draws nothing."""
    return BehaviourPolicy()


def _t(profile: BehaviourProfile, trait: str) -> float:
    """Trait intensity 1-5 mapped to [-1, 1]."""
    for a in profile.traits:
        if a.trait == trait:
            return (a.intensity - 3) / 2
    return 0.0


def _intensity(profile: BehaviourProfile, trait: str) -> int:
    return next((a.intensity for a in profile.traits if a.trait == trait), 3)


def _refacet(tags: tuple[FacetTag, ...]) -> tuple[FacetTag, ...]:
    """A negated habit ("skip daily walks") is a positive intent, not a ban."""
    out = []
    for t in tags:
        if t.facet in _REFACET and t.text.strip().lower().startswith(_NEGATORS):
            t = dataclasses.replace(t, facet=_REFACET[t.facet])
        out.append(t)
    return tuple(out)


def _polarity_weight(tag: FacetTag, may_do_scale: float) -> float:
    if tag.polarity in ("likes", "prefers"):
        return 1 + tag.strength
    if tag.polarity == "dislikes":
        return 1 - 0.5 * tag.strength
    if tag.polarity == "avoids":
        return 1 - 0.8 * tag.strength
    if tag.facet == "may_do":
        return 1 + 0.25 * may_do_scale
    if tag.facet in ("goal", "need", "should_do", "must_do"):
        return 1.25
    return 1.0


def _forbidden(tags: tuple[FacetTag, ...]) -> dict[str, str]:
    out: dict[str, str] = {}
    for t in tags:
        if t.facet == "should_not_do":
            for k in t.keys:
                out.setdefault(k, "soft")
    for t in tags:
        if t.facet == "must_not_do":
            for k in t.keys:
                out[k] = "hard"
    return out


def _hard_targets(tags, vocab: Vocabulary, forbidden: Mapping[str, str]
                  ) -> tuple[frozenset[str], frozenset[str]]:
    """Place types and merchant categories that hard-banned keys resolve to, through the
    vocabulary, minus targets a non-banned positive key still needs (one shared helper)."""
    hard = [k for k, lv in forbidden.items() if lv == "hard"]
    kept = [vocab.activities[k] for t in _positive(tags) for k in t.keys
            if forbidden.get(k) != "hard"]
    out = []
    for attr in ("place_types", "merchant_categories"):
        keep = {x for a in kept for x in getattr(a, attr)}
        out.append(frozenset(x for k in hard for x in getattr(vocab.activities[k], attr)
                             if x not in keep))
    return out[0], out[1]


def _positive(tags):
    """Tags that express a liking: not a constraint ban, not a dislike/avoid polarity."""
    return tuple(t for t in tags
                 if t.facet not in ("must_not_do", "should_not_do")
                 and t.polarity not in ("dislikes", "avoids"))


def _affinities(tags, vocab: Vocabulary, forbidden: Mapping[str, str], may_do_scale: float
                ) -> tuple[dict[str, float], dict[str, float]]:
    """Product of polarity weights; a soft ban halves the result; clamp is last.

    Hard bans are not encoded here: they live in ``forbidden`` (effective weight 0).
    """
    raw: tuple[dict[str, float], dict[str, float]] = ({}, {})
    soft: tuple[set[str], set[str]] = (set(), set())
    for t in tags:
        if t.facet in ("must_not_do", "should_not_do"):
            continue
        w = _polarity_weight(t, may_do_scale)
        for i, attr in enumerate(("place_types", "merchant_categories")):
            for target in {x for k in t.keys for x in getattr(vocab.activities[k], attr)}:
                raw[i][target] = raw[i].get(target, 1.0) * w
    for k, level in forbidden.items():
        if level != "soft":
            continue
        for i, attr in enumerate(("place_types", "merchant_categories")):
            for target in getattr(vocab.activities[k], attr):
                if target in raw[i]:
                    raw[i][target] *= 0.5
                else:
                    raw[i][target] = 0.5
    return ({k: clampw(v) for k, v in raw[0].items()},
            {k: clampw(v) for k, v in raw[1].items()})


def _decision(profile: BehaviourProfile) -> Decision:
    return Decision(
        lead_days_factor=_LEAD_DAYS.get(profile.decision_speed, 1.0),
        price_factor=0.9 if "costCriterion" in profile.decision_criteria else 1.0,
        adherence=0.5 + 0.5 * profile.persistence_level,
        companion_share=1 - 0.5 * profile.autonomy_level,
        may_do_scale=profile.confidence_level)


def _intent_cadence(tag: FacetTag, base: float, may_do_scale: float) -> float:
    if tag.facet == "goal":
        return base * (1 + 0.1 * (tag.priority - 1))
    if tag.facet in ("interest", "entertainment", "dietary"):
        return base * tag.strength
    if tag.facet == "must_do":
        return base * 1.5
    if tag.facet == "may_do":
        return base * may_do_scale
    return base


def _intents(tags, vocab: Vocabulary, place_types: frozenset[str], decision: Decision,
             seed: int, forbidden: Mapping[str, str] = MappingProxyType({})) -> tuple[Intent, ...]:
    rng = policy_rng(seed, "build")
    cands = []
    for t in tags:
        if t.facet in ("must_not_do", "should_not_do"):
            continue
        if t.facet in ("interest", "entertainment", "dietary"):
            if t.polarity not in ("likes", "prefers") or t.strength < 0.6:
                continue
        for key in t.keys:
            if forbidden.get(key) == "hard":
                continue
            cands.append((str(t.source_iri), key, t))
    out = []
    for _, key, t in sorted(cands, key=lambda c: c[:2]):
        a = vocab.activities[key]
        if not (a.cadence_per_week > 0 or a.domain == "health"):
            continue
        place = next((p for p in a.place_types if p in place_types), None)
        if place:
            domain = "commute"
        elif a.event_title:
            domain = "calendar"
        elif a.domain == "health":
            domain = "health"
        else:
            continue
        cadence = _intent_cadence(t, a.cadence_per_week, decision.may_do_scale)
        pool = list(_DAYS_POOL[a.days])
        days = tuple(sorted(rng.sample(pool, k=min(len(pool), max(1, round(cadence))))))
        out.append(Intent(
            key=key, domain=domain, cadence_per_week=cadence, time_window=a.time_window,
            weekdays=days, with_role=a.with_role, place_type=place,
            event_title=a.event_title if domain == "calendar" else None,
            source_iri=t.source_iri,
            priority=100 if t.facet == "must_do" else (t.priority if t.facet in ("goal", "need") else 0)))
    return tuple(out)


def _channel_mix(profile: BehaviourProfile) -> dict[str, float]:
    d = 0.15 * _t(profile, "extraversion")
    c = _COLLAB_SIGN.get(profile.collaboration_preference, 0)
    return {"email": 1 - d, "call": 1 + d, "in_person": 1 + d + 0.1 * c}


def _contact_attention(profile: BehaviourProfile, tags, intents) -> dict[str, float]:
    family = any("family_time" in t.keys for t in _positive(tags))
    health = any(i.domain == "health" for i in intents)
    ext, agr = _t(profile, "extraversion"), _t(profile, "agreeableness")
    out = {}
    for role in _FAMILY_ROLES + _SOCIAL_ROLES + _PROFESSIONAL_ROLES:
        w = 1.0
        if role in _FAMILY_BUMPED and family:
            w += 0.3
        if role == "friend":
            w += 0.3 * ext
        if role == "doctor" and health:
            w += 0.3
        if role not in _PROFESSIONAL_ROLES:
            w += 0.2 * agr
        out[role] = clampw(w)
    return out


def _hour_envelope(profile: BehaviourProfile, tags):
    wd = [1.0] * 24
    c = _intensity(profile, "conscientiousness")
    if c >= 4 or c <= 2:
        morning, evening = (1.3, 0.7) if c >= 4 else (0.7, 1.3)
        for h in (6, 7, 8):
            wd[h] *= morning
        for h in (21, 22, 23):
            wd[h] *= evening
    if any("sleep_hygiene" in t.keys for t in _positive(tags)):
        for h in (22, 23):
            wd[h] *= 0.5
    we = list(wd)
    for h in (6, 7, 8):
        we[h] *= 0.8
    if all(v == 1.0 for v in wd):
        return None
    fix = lambda v: tuple(clampw(max(0.1, x)) for x in v)
    return (fix(wd), fix(we))


def _travel_bias(profile: BehaviourProfile, tags) -> dict[str, float]:
    keys = [k for t in _positive(tags) for k in t.keys]
    n_leisure = sum(k in _LEISURE_KEYS for k in keys)
    n_career = sum(k in _CAREER_KEYS for k in keys)
    risk = _risk_sign(profile.risk_attitude)
    career = clampw(1 + 0.1 * n_career)
    return {"leisure": clampw(1 + 0.2 * _t(profile, "openness") + 0.1 * n_leisure + 0.1 * risk),
            "conference": career, "business": career, "medical": 1.0}


def _goal_trends(tags, vocab: Vocabulary) -> dict[str, float]:
    out: dict[str, float] = {}
    for t in tags:
        if t.facet != "goal":
            continue
        for k in t.keys:
            a = vocab.activities[k]
            if a.metric:
                out[a.metric] = out.get(a.metric, 0.0) + a.direction * a.monthly_delta
    return {m: max(-_METRIC_CAP[m], min(_METRIC_CAP[m], v)) for m, v in out.items()}


def _provenance(tags) -> dict[str, URIRef]:
    """Card node that motivates each key: only liking tags, never a ban or a dislike."""
    best: dict[str, FacetTag] = {}
    for t in _positive(tags):
        for k in t.keys:
            cur = best.get(k)
            rank = lambda x: (-(100 if x.facet == "must_do" else x.priority), str(x.source_iri))
            if cur is None or rank(t) < rank(cur):
                best[k] = t
    return {k: t.source_iri for k, t in best.items()}


def ban_source(policy: BehaviourPolicy, key: str) -> URIRef | None:
    """Card node of the must_not_do rule that hard-bans ``key`` (first by IRI), or None."""
    srcs = sorted(t.source_iri for t in policy.mapped
                  if t.facet == "must_not_do" and key in t.keys)
    return srcs[0] if srcs else None


def build_policy(persona, vocab: Vocabulary, *,
                 place_types: frozenset[str] = frozenset()) -> BehaviourPolicy:
    """Pure: the persona's behaviour profile -> a frozen BehaviourPolicy."""
    profile = persona.behaviour
    mapped, unmapped = map_targets(persona, profile, vocab)
    mapped = _refacet(mapped)
    decision = _decision(profile)
    forbidden = _forbidden(mapped)
    place_aff, merch_aff = _affinities(mapped, vocab, forbidden, decision.may_do_scale)
    banned_p, banned_m = _hard_targets(mapped, vocab, forbidden)
    for target in banned_p:
        place_aff.pop(target, None)
    for target in banned_m:
        merch_aff.pop(target, None)
    intents = _intents(mapped, vocab, place_types, decision, persona.seed, forbidden)
    return BehaviourPolicy(
        enabled=True,
        place_affinity=_frozen(place_aff), merchant_affinity=_frozen(merch_aff),
        recurring_intents=intents, forbidden=_frozen(forbidden),
        banned_places=banned_p, banned_merchants=banned_m,
        channel_mix=_frozen(_channel_mix(profile)),
        contact_attention=_frozen(_contact_attention(profile, mapped, intents)),
        hour_envelope=_hour_envelope(profile, mapped),
        travel_bias=_frozen(_travel_bias(profile, mapped)),
        goal_trends=_frozen(_goal_trends(mapped, vocab)),
        decision=decision, provenance=_frozen(_provenance(mapped)),
        mapped=mapped, unmapped=unmapped)


def policy_report(policy: BehaviourPolicy, private, persona_id: str,
                  behaviour_questions: dict | None = None,
                  dropped_activity_tags=()) -> dict:
    """What the policy mapped, forbade and intended, and which intents the graph realised."""
    from privpkg.namespaces import PRIVPKG
    mapped = [{"facet": t.facet, "source": str(t.source_iri), "text": t.text,
               "keys": list(t.keys), "polarity": t.polarity} for t in policy.mapped]
    unmapped = [{"facet": t.facet, "source": str(t.source_iri), "text": t.text}
                for t in policy.unmapped]
    intents = [{"key": i.key, "domain": i.domain, "source": str(i.source_iri),
                "realised": sum(1 for _ in private.subjects(PRIVPKG["motivatedBy"], i.source_iri))}
               for i in policy.recurring_intents]
    return {"persona": persona_id, "enabled": policy.enabled, "mapped": mapped,
            "unmapped": unmapped, "forbidden": dict(policy.forbidden),
            "intents": intents, "unrealised": [i for i in intents if i["realised"] == 0],
            "behaviour_questions": dict(behaviour_questions or {}),
            "dropped_activity_tags": [{"facet": f, "text": x, "tag": t}
                                      for f, x, t in dropped_activity_tags]}


# ---------------------------------------------------------------------------
# Constraint semantics and slot helpers
# ---------------------------------------------------------------------------

def allowed(key: str, policy: BehaviourPolicy) -> bool:
    """False only for must_not_do ("hard") keys; should_not_do is a down-weight."""
    return policy.forbidden.get(key) != "hard"


def substitute(drawn: T, candidates: Sequence[T], weight_of: Callable[[T], float],
               prng: random.Random) -> T:
    """Keep ``drawn`` with probability w/max_w, else redraw by weight. No-op when weights are equal."""
    ws = [weight_of(c) for c in candidates]
    if not ws or len(set(ws)) == 1:
        return drawn
    max_w = max(ws)
    if max_w <= 0:
        return drawn
    if prng.random() < weight_of(drawn) / max_w:
        return drawn
    return prng.choices(list(candidates), ws)[0]


def apportion(counts: Sequence[int], weights: Sequence[float]) -> list[int]:
    """Largest-remainder reallocation of sum(counts) over counts[i]*weights[i]; keeps the sum."""
    counts = list(counts)
    total = sum(counts)
    raw = [c * w for c, w in zip(counts, weights)]
    if len(set(weights)) <= 1 and (not weights or weights[0] > 0) or sum(raw) <= 0:
        return counts
    scale = total / sum(raw)
    quota = [r * scale for r in raw]
    out = [int(q) for q in quota]
    order = sorted(range(len(out)), key=lambda i: (-(quota[i] - out[i]), i))
    for i in order[: total - sum(out)]:
        out[i] += 1
    # a slot with positive weight and visits keeps at least one; borrow from the largest slot
    for i in range(len(out)):
        if counts[i] > 0 and weights[i] > 0 and out[i] == 0:
            donor = max(range(len(out)), key=lambda j: (out[j], -j))
            if out[donor] > 1:
                out[donor] -= 1
                out[i] = 1
    return out


def assign_slots(n_slots: int, intents: Sequence[Intent], weeks: float,
                 adherence: float) -> list[Intent | None]:
    """Fill slots with intents by priority (round-robin within equal priority); rest None."""
    quota = {id(it): round(it.cadence_per_week * weeks * adherence) for it in intents}
    ordered = sorted(intents, key=lambda it: (-it.priority, it.key, str(it.source_iri)))
    out: list[Intent | None] = []
    i = 0
    while i < len(ordered):
        tier = [it for it in ordered if it.priority == ordered[i].priority]
        i += len(tier)
        left = {id(it): quota[id(it)] for it in tier}
        while any(left.values()):
            for it in tier:
                if left[id(it)] > 0:
                    out.append(it)
                    left[id(it)] -= 1
    out = out[:n_slots]
    return out + [None] * (n_slots - len(out))


def _window_envelope(window: tuple[int, int]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Hour weights for one intent: 1 inside ``[start, end)``, 0.1 outside, clamped (F5)."""
    start, end = window
    if not (0 <= start < end <= 24):
        raise ValueError(f"invalid time window {window!r}")
    env = tuple(clampw(1.0 if start <= h < end else 0.1) for h in range(24))
    return (env, env)


def top_intent(policy: BehaviourPolicy | None, domain: str, key: str | None = None) -> Intent | None:
    """Highest-priority recurring intent of ``domain`` (optionally one ``key``); ties keep order."""
    if policy is None:
        return None
    cands = [i for i in policy.recurring_intents
             if i.domain == domain and (key is None or i.key == key)]
    return max(cands, key=lambda i: i.priority) if cands else None


def emit_motivation(priv, activity: URIRef, source: URIRef) -> None:
    """Private ground truth: ``activity`` was caused by the card node ``source``."""
    priv.add((activity, PRIVPKG["motivatedBy"], source))


# ---------------------------------------------------------------------------
# Merchant-category consumers (orders, transactions)
# ---------------------------------------------------------------------------

def contact_motive(policy: BehaviourPolicy, role: str) -> URIRef | None:
    """Card node behind a favoured counterpart role (attention > 1), or None."""
    if weight(policy.contact_attention, role) <= 1.0:
        return None
    if role in _FAMILY_BUMPED and "family_time" in policy.provenance:
        return policy.provenance["family_time"]
    if role == "doctor":
        return next((i.source_iri for i in policy.recurring_intents if i.domain == "health"), None)
    return None


def merchant_weight(policy: BehaviourPolicy, category: str) -> float:
    """Effective weight of a merchant category: 0 when hard-banned, else its affinity."""
    if category in policy.banned_merchants or not allowed(category, policy):
        return 0.0
    return weight(policy.merchant_affinity, category)


def place_weight(policy: BehaviourPolicy, place_type: str) -> float:
    """Effective weight of a place type: 0 when a hard ban resolves to it, else its affinity."""
    if place_type in policy.banned_places or not allowed(place_type, policy):
        return 0.0
    return weight(policy.place_affinity, place_type)


def merchant_motive(policy: BehaviourPolicy, category: str) -> URIRef | None:
    """Card node behind a favoured category (affinity > 1), or None."""
    if weight(policy.merchant_affinity, category) <= 1.0:
        return None
    from privpkg.policy_vocab import load_vocabulary
    acts = load_vocabulary().activities
    for key in sorted(policy.provenance):
        if key in acts and category in acts[key].merchant_categories:
            return policy.provenance[key]
    return None


def substitute_merchant(drawn: dict, pool: Sequence[dict], policy: BehaviourPolicy,
                        prng: random.Random, *, eligible: Callable[[dict], bool] = lambda c: True,
                        priv=None, record: URIRef | None = None) -> dict:
    """Swap ``drawn`` for a pool entry by merchant affinity (substitution only: the caller
    still emits exactly one record). ``eligible`` must hold for every replacement so the
    record survives the caller's own filters. Emits motivatedBy when the category changed
    into a favoured one."""
    cands = [c for c in pool if c is drawn or eligible(c)]
    out = substitute(drawn, cands, lambda c: merchant_weight(policy, c["category"]), prng)
    if out["category"] != drawn["category"]:
        if not eligible(out):
            raise AssertionError(f"substitution produced an ineligible record: {out!r}")
        if priv is not None and record is not None:
            src = merchant_motive(policy, out["category"])
            if src is not None:
                emit_motivation(priv, record, src)
    return out
