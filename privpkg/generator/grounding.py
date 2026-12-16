"""Behaviour-derived grounding factors (pure, no RNG, no I/O).

``grounding_factors(persona)`` turns the persona's LLMP ``BehaviourProfile``
into multiplicative factors (neutral = 1.0) that generators apply to their
baseline rates. A neutral profile (all trait intensities 3, all levels 0.5,
neutral labels, no interests) yields the identity.

Notation: ``t(x)`` = trait intensity 1..5 mapped to (i-3)/2 in [-1, 1];
``lvl(x)`` = level - 0.5 in [-0.5, 0.5]. Every multiplicative factor is clamped
to [LO, HI] = [0.6, 1.5], except the visit factors (``visits_default`` and
every ``visits_by_place_type`` value), which use the narrower band
[VISIT_LO, VISIT_HI] = [0.85, 1.15]. Other bands: group_share [0.5, 1.0],
virtual_shift +-0.15, social_role_weight 1-3, leisure_first is a boolean.
Visits are placed WITHOUT the backbone's blocked ranges and a post-filter drops
those that fall in a blocked range; which ones are dropped differs between the
real and the decoy backbone. Scaling the visit
count scales that asymmetry, so 1.15 keeps the observed-triples delta of the
backbone-severing operator under the 0.75% volume-invariance budget.
No meeting-count factor: changing the ad-hoc meeting count re-rolls calendar
placement noise between the real and severed backbone beyond the 0.75%
volume-invariance budget (see docs/handoff-llmp-grounding.md).

Label mappings (from the LLMP concept schemes):
  risk   (RiskAttitudeScheme): riskAverse -> -1, riskSeeking -> +1,
         riskNeutral and anything else -> 0.
  collab (CollaborationPreferenceScheme):
         collaborationPreferenceIndependent    -> -1 (works alone),
         collaborationPreferenceConsultative   ->  0,
         collaborationPreferenceGroupDecision  -> +1 (team / group);
         any other label -> 0.

Direction table (+ raises the factor):
  openness           visits_default, trips, weak_tie contacts, leisure_first
  conscientiousness  transactions (-), weekend_spend (-), sensor_cadence (+)
  extraversion       cafe/restaurant visits, group_share, emails,
                     calls, friend/acquaintance contacts
  agreeableness      social_role_weight
  neuroticism        appointments
  risk               transactions, weekend_spend, loan_probability, trips
  collab             group_share (+; neutral = 1.0, clamped to [0.5, 1.0]), virtual_shift (-)
  information_seeking  library visits, emails, appointments
  interests          gym/park (sport-like likes), orders (likes beyond three)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

from privpkg.generator.behaviour import ensure_behaviour

LO, HI = 0.6, 1.5

_SPORT = re.compile(r"sport|fitness|gym|hik|run|yoga|outdoor", re.I)
_PLACE_TYPES = ("gym", "pharmacy", "supermarket", "cafe", "library",
                "restaurant", "park", "church", "community_centre")
_COLLAB_SIGN = {
    "collaborationPreferenceIndependent": -1,
    "collaborationPreferenceConsultative": 0,
    "collaborationPreferenceGroupDecision": 1,
}


VISIT_LO, VISIT_HI = 0.85, 1.15


def clamp(f: float) -> float:
    return max(LO, min(HI, f))


def vclamp(f: float) -> float:
    return max(VISIT_LO, min(VISIT_HI, f))


@dataclass(frozen=True)
class GroundingFactors:
    visits_by_place_type: Mapping[str, float]
    visits_default: float
    orders: float
    transactions: float
    weekend_spend: float
    loan_probability: float
    group_share: float
    virtual_shift: float
    emails: float
    calls: float
    contacts_by_layer: Mapping[str, float]
    social_role_weight: int
    trips: float
    leisure_first: bool
    sensor_cadence: float
    appointments: float


def _risk_sign(label: str) -> int:
    if "averse" in label.lower():
        return -1
    if "seeking" in label.lower():
        return 1
    return 0


def grounding_factors(persona) -> GroundingFactors:
    b = ensure_behaviour(persona)
    intensity = {tr.trait: tr.intensity for tr in b.traits}

    def t(name: str) -> float:
        return (intensity.get(name, 3) - 3) / 2

    info = b.information_seeking_level - 0.5
    risk = _risk_sign(b.risk_attitude)
    collab = _COLLAB_SIGN.get(b.collaboration_preference, 0)
    likes = [i for i in b.interests if i.polarity == "likes"]
    sporty = any(i.strength >= 0.6 and _SPORT.search(i.target) for i in likes)

    visits_default = vclamp(1 + 0.25 * t("openness"))
    sport_boost = 1.3 if sporty else 1.0
    visits = {p: visits_default for p in _PLACE_TYPES}
    visits["gym"] = vclamp(visits_default * sport_boost)
    visits["park"] = vclamp(visits_default * sport_boost)
    visits["cafe"] = vclamp(visits_default * (1 + 0.2 * t("extraversion")))
    visits["restaurant"] = visits["cafe"]
    visits["library"] = vclamp(visits_default * (1 + 0.4 * info))

    ext, con, opn = t("extraversion"), t("conscientiousness"), t("openness")
    agr = t("agreeableness")
    return GroundingFactors(
        visits_by_place_type=visits,
        visits_default=visits_default,
        orders=clamp(1 + 0.08 * max(0, len(likes) - 3)),
        transactions=clamp(1 - 0.15 * con + 0.15 * risk),
        weekend_spend=clamp(1 + 0.25 * risk - 0.1 * con),
        loan_probability=clamp(1 + 0.4 * risk),
        group_share=min(1.0, max(0.5, 1.0 + 0.3 * collab + 0.15 * ext)),
        virtual_shift=max(-0.15, min(0.15, -0.15 * collab)),
        emails=clamp(1 + 0.15 * ext + 0.3 * info),
        calls=clamp(1 + 0.3 * ext),
        contacts_by_layer={
            "close": 1.0,
            "friend": clamp(1 + 0.25 * ext),
            "acquaintance": clamp(1 + 0.3 * ext),
            "weak_tie": clamp(1 + 0.2 * opn),
        },
        social_role_weight=1 + (1 if agr > 0 else 0) + (1 if agr >= 0.75 else 0),
        trips=clamp(1 + 0.25 * opn + 0.15 * risk),
        leisure_first=opn > 0,
        sensor_cadence=clamp(1 + 0.3 * con),
        appointments=clamp(1 + 0.2 * t("neuroticism") + 0.2 * info),
    )
