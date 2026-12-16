"""Persona identity expressed with LLM Persona Ontology (LLMP) terms."""
from __future__ import annotations

import calendar
import datetime
import hashlib
from decimal import Decimal

from rdflib import Graph, Literal, RDF, RDFS, URIRef, XSD
from rdflib.namespace import FOAF, SKOS

from privpkg.generator.behaviour import ensure_behaviour
from privpkg.generator.personas import Persona
from privpkg.generator.phases import _slug
from privpkg.llmp_vocab import concept
from privpkg.namespaces import BIO, DATA, DPV, LLMP, PRIVPKG, PROV, REL, SCHEMA
from privpkg.portrait import MIME, PORTRAIT_FILES

# personas.py samples sex as "male" | "female"; LLMP's GenderScheme uses man/woman.
_GENDER_LABELS = {"male": "man", "female": "woman"}


def birth_date(persona: Persona) -> datetime.date:
    """Full birth date consistent with ``persona.age`` on the timeline anchor.

    The month-day is the persona's observed birthday and is never altered. For
    a 02-29 birthday whose computed year is not a leap year, the year moves
    back to the nearest earlier leap year (at most 3 years), so the
    ``hasApparentAge`` may then exceed the exact age by up to 3 years (LLMP
    defines it as the *apparent* age).
    """
    anchor = persona.generation_config.timeline_anchor
    month, day = (int(x) for x in persona.birth_month_day.split("-"))
    year = anchor.year - persona.age
    if (month, day) > (anchor.month, anchor.day):
        year -= 1
    if (month, day) == (2, 29):
        while not calendar.isleap(year):
            year -= 1
    return datetime.date(year, month, day)


def _employer_node(persona: Persona):
    # Same IRI that phases.emit_life_timeline mints for the current employer.
    return DATA[f"org_{_slug(persona.employer)[:28]}"]


def add_identity(obs: Graph, priv: Graph, persona: Persona) -> None:
    """Write persona identity to both graphs.

    Nationality, apparent age and the birth facts go to ``priv`` only: they are
    withheld from ``observed_pkg``. The current career position is linked by
    ``phases.emit_life_timeline`` (it reuses the employment-role node).
    """
    gender = concept("GenderScheme", _GENDER_LABELS[persona.sex])  # KeyError: fail fast
    agent_type = concept("AgentTypeScheme", "NaturalPerson")
    me = DATA[persona.id]

    for g in (obs, priv):
        g.add((me, RDF.type, LLMP["LLMPersona"]))
        g.add((me, RDF.type, FOAF.Person))
        g.add((me, LLMP["hasAgentType"], agent_type))
        g.add((me, LLMP["hasFullName"], Literal(persona.name, lang="en")))
        g.add((me, LLMP["hasGender"], gender))

        occ = DATA[f"{persona.id}_occupation"]
        g.add((me, LLMP["hasOccupation"], occ))
        g.add((occ, RDF.type, SCHEMA["Occupation"]))
        g.add((occ, SCHEMA["name"], Literal(persona.job_title, lang="en")))

        if persona.employer:
            org = _employer_node(persona)
            g.add((me, LLMP["hasAffiliation"], org))
            g.add((org, RDF.type, SCHEMA["Organization"]))
            g.add((org, RDF.type, FOAF.Organization))
            g.add((org, SCHEMA["name"], Literal(persona.employer, lang="en")))

        g.add((me, PRIVPKG["archetype"], Literal(persona.archetype)))
        if persona.archetype != "retiree":   # a retiree has no work, hence no work mode
            g.add((me, PRIVPKG["workMode"], Literal(persona.work_mode)))
        g.add((me, PRIVPKG["heightCm"], Literal(persona.height_cm, datatype=XSD.integer)))
        g.add((me, PRIVPKG["weightKg"], Literal(persona.weight_kg, datatype=XSD.decimal)))
        g.add((me, PRIVPKG["bodyMassIndex"], Literal(persona.bmi, datatype=XSD.decimal)))

    age = DATA[f"{persona.id}_age"]
    priv.add((me, LLMP["hasApparentAge"], age))
    priv.add((age, RDF.type, SCHEMA["QuantitativeValue"]))
    priv.add((age, SCHEMA["value"], Literal(persona.age, datatype=XSD.integer)))

    if persona.nationality:
        country = DATA[f"country_{persona.nationality}"]
        priv.add((me, LLMP["hasNationality"], country))
        priv.add((country, RDF.type, SCHEMA["Country"]))
        priv.add((country, SCHEMA["name"], Literal(persona.nationality)))

    born = Literal(birth_date(persona).isoformat(), datatype=XSD.date)
    birth = DATA[f"{persona.id}_birth"]
    priv.add((me, LLMP["hasBirthDate"], born))
    priv.add((me, LLMP["hasBirthEvent"], birth))
    priv.add((birth, RDF.type, BIO["Birth"]))
    priv.add((birth, BIO["date"], born))


# ---------------------------------------------------------------------------
# Relationships, preferences, life events
# ---------------------------------------------------------------------------

NATURE_TO_PROPERTY: dict[str, URIRef] = {
    "partner": REL["lifePartnerOf"],
    "estranged_family": PRIVPKG["estrangedRelativeOf"],
    "support_group_contact": PRIVPKG["supportGroupContactOf"],
    "secret_friend": PRIVPKG["secretFriendOf"],
}

_DPV_CATEGORY_BY_NATURE = {
    "partner":               DPV["SexualOrientationData"],
    "estranged_family":      DPV["SocialData"],
    "support_group_contact": DPV["HealthData"],
    "secret_friend":         DPV["SocialData"],
}

#: Life-event kinds. Only job_change and condition_onset are generated today; the rest are
#: reserved. Every point life event uses the private ``synthpkg:hasPrivateLifeEvent`` (a
#: subproperty of ``llmp:hasLifeEvent``); the kind stays in ``synthpkg:lifeEventType``.
LIFE_EVENT_KINDS: frozenset[str] = frozenset({
    "job_change", "condition_onset", "relocation", "move", "education", "marriage",
    "divorce", "child_birth", "award", "promotion",
})


def life_event_property(kind: str) -> URIRef:
    """Property linking a persona to a private point life event of ``kind``; KeyError if unknown."""
    if kind not in LIFE_EVENT_KINDS:
        raise KeyError(f"Unknown life-event kind {kind!r}")
    return PRIVPKG["hasPrivateLifeEvent"]


def add_relationships(priv: Graph, persona: Persona, narrative, registry=None) -> None:
    """Private relationships, one LLMP-rooted sub-property per relationship. The object is the person's
    ordinary observed contact node (``registry`` entries with ``private_nature``), so the relation type is
    an inference target; without a registry entry it is a private-only node."""
    me = DATA[persona.id]
    by_name = {c["name"]: c["uri"] for c in (registry or []) if c.get("private_nature")}
    for i, pr in enumerate(getattr(narrative, "private_relationships", None) or []):
        nature = pr["nature"]
        if nature not in NATURE_TO_PROPERTY:
            raise ValueError(f"Unknown private-relationship nature {nature!r}")
        node = next((u for n, u in by_name.items() if n == pr["name"] or n.endswith(pr["name"])), None) \
            or DATA[f"{persona.id}_contact_private_{i}"]
        priv.add((me, NATURE_TO_PROPERTY[nature], node))
        priv.add((node, RDF.type, FOAF.Person))
        priv.add((node, FOAF.name, Literal(pr["name"], lang="en")))
        priv.add((node, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        priv.add((node, DPV["hasPersonalDataCategory"], _DPV_CATEGORY_BY_NATURE[nature]))


def topic_iri(text: str) -> URIRef:
    """``data:topic_<slug>_<hash>``: the hash of the full text keeps distinct
    texts that share a truncated slug apart; identical texts share an IRI."""
    digest = hashlib.sha1(text.lower().strip().encode("utf-8")).hexdigest()[:6]
    return DATA[f"topic_{_slug(text)[:24]}_{digest}"]


def add_topic(g: Graph, text: str) -> URIRef:
    """Shared ``skos:Concept`` node for a preference target text, written to ``g``."""
    topic = topic_iri(text)
    g.add((topic, RDF.type, SKOS.Concept))
    g.add((topic, SKOS.prefLabel, Literal(text, lang="en")))
    return topic


def add_preference_terms(g: Graph, node, persona: Persona, target: str,
                         polarity: str, *, with_strength: bool = True) -> None:
    """``llmp:preferenceTarget/Polarity/Strength`` on ``node``.

    ``llmp:preferenceTarget`` is an object property upstream, so the target is a
    shared ``skos:Concept`` node ``data:topic_<slug>_<hash>`` written to ``g`` as well.
    Strength comes from the persona's behaviour ``Interest`` with this target; a
    missing interest raises ``KeyError`` naming the target. ``with_strength=False``
    omits the strength (the behaviour pillar is private; observed nodes carry
    target and polarity only).
    """
    strengths = {i.target: i.strength for i in ensure_behaviour(persona).interests}
    if target not in strengths:
        raise KeyError(f"No behaviour Interest for preference target {target!r}")
    g.add((node, LLMP["preferenceTarget"], add_topic(g, target)))
    g.add((node, LLMP["preferencePolarity"], concept("PreferencePolarityScheme", polarity)))
    if with_strength:
        g.add((node, LLMP["preferenceStrength"],
               Literal(Decimal(str(strengths[target])), datatype=XSD.decimal)))


def add_dietary_preference(priv: Graph, persona: Persona) -> None:
    """Dietary preference as a private ``llmp:PreferenceStatement`` node."""
    node = DATA[f"{persona.id}_dietary"]
    priv.add((DATA[persona.id], PRIVPKG["hasDietaryPreference"], node))
    priv.add((node, RDF.type, PRIVPKG["DietaryPreference"]))
    add_preference_terms(priv, node, persona, persona.dietary_preference, "prefers")


# ---------------------------------------------------------------------------
# Behaviour pillar
# ---------------------------------------------------------------------------

def _text(value: str, field: str) -> Literal:
    if not value:
        raise ValueError(f"Behaviour field {field!r} is empty")
    return Literal(value, lang="en")


def add_behaviour(priv: Graph, persona: Persona) -> None:
    """Goals, needs, extra interests, traits, decision style, constraints and
    descriptions as private LLMP terms. Unknown concept labels raise KeyError."""
    b = ensure_behaviour(persona)
    me = DATA[persona.id]

    for i, goal in enumerate(b.goals):
        node = DATA[f"{persona.id}_goal_{i}"]
        priv.add((me, LLMP["hasGoal"], node))
        priv.add((node, RDF.type, LLMP["Goal"]))
        priv.add((node, RDFS.label, _text(goal.text, f"goals[{i}].text")))
        priv.add((node, LLMP["hasGoalType"], concept("GoalTypeScheme", goal.goal_type)))
        priv.add((node, LLMP["hasPriority"], Literal(goal.priority, datatype=XSD.integer)))

    for i, need in enumerate(b.needs):
        node = DATA[f"{persona.id}_need_{i}"]
        priv.add((me, LLMP["hasNeed"], node))
        priv.add((node, RDF.type, LLMP["Need"]))
        priv.add((node, RDFS.label, _text(need.text, f"needs[{i}].text")))
        priv.add((node, LLMP["hasNeedType"], concept("NeedTypeScheme", need.need_type)))
        priv.add((node, LLMP["hasNeedTrigger"], _text(need.trigger, f"needs[{i}].trigger")))
        priv.add((node, LLMP["hasPriority"], Literal(need.priority, datatype=XSD.integer)))

    # Entertainment and dietary interests are emitted elsewhere.
    known = set(persona.entertainment_preferences) | {persona.dietary_preference}
    extra = [it for it in b.interests if it.target not in known]
    for i, it in enumerate(extra):
        node = DATA[f"{persona.id}_interest_{i}"]
        priv.add((me, LLMP["hasInterest"], node))
        priv.add((node, RDF.type, LLMP["PreferenceStatement"]))
        add_preference_terms(priv, node, persona, it.target, it.polarity)

    for t in b.traits:
        node = DATA[f"{persona.id}_trait_{t.trait}"]
        priv.add((me, LLMP["hasTraitAssessment"], node))
        priv.add((node, RDF.type, LLMP["TraitAssessment"]))
        priv.add((node, LLMP["assessesTrait"], concept("BigFiveTraitScheme", t.trait)))
        priv.add((node, LLMP["hasTraitIntensity"], Literal(t.intensity, datatype=XSD.integer)))
        priv.add((node, LLMP["hasTraitExpression"], _text(t.expression, f"traits[{t.trait}].expression")))

    priv.add((me, LLMP["hasRiskAttitude"], concept("RiskAttitudeScheme", b.risk_attitude)))
    priv.add((me, LLMP["hasDecisionSpeed"], concept("DecisionSpeedScheme", b.decision_speed)))
    priv.add((me, LLMP["hasCollaborationPreference"],
              concept("CollaborationPreferenceScheme", b.collaboration_preference)))
    for c in b.decision_criteria:
        priv.add((me, LLMP["usesDecisionCriterion"], concept("DecisionCriterionScheme", c)))
    for pred, val in (("hasAutonomyLevel", b.autonomy_level),
                      ("hasConfidenceLevel", b.confidence_level),
                      ("hasInformationSeekingLevel", b.information_seeking_level),
                      ("hasPersistenceLevel", b.persistence_level)):
        priv.add((me, LLMP[pred], Literal(Decimal(str(val)), datatype=XSD.decimal)))

    for pred, kind, vals in (("mustDo", "must_do", b.must_do),
                             ("mustNotDo", "must_not_do", b.must_not_do),
                             ("shouldDo", "should_do", b.should_do),
                             ("shouldNotDo", "should_not_do", b.should_not_do),
                             ("mayDo", "may_do", b.may_do)):
        for i, v in enumerate(vals):
            priv.add((me, LLMP[pred], _text(v, pred)))
            # Target of synthpkg:motivatedBy. No edge from the persona, so the
            # persona card walk never reaches it.
            node = DATA[f"{persona.id}_constraint_{kind}_{i}"]
            priv.add((node, RDF.type, PRIVPKG["BehaviourConstraint"]))
            priv.add((node, RDFS.label, _text(v, pred)))
            priv.add((node, PRIVPKG["constraintKind"], Literal(kind, datatype=XSD.string)))

    # a diagnosed condition the writer left out of all four texts closes the backstory
    from privpkg.generator.persona_facts import missing_condition_sentences
    missing = missing_condition_sentences(persona, " ".join(
        x or "" for x in (b.backstory, b.personal_description, b.social_description, b.behavior_description)))
    backstory = f"{b.backstory.rstrip()} {missing}" if missing and b.backstory else b.backstory
    for pred, val in (("hasBackstory", backstory),
                      ("hasPersonalDescription", b.personal_description),
                      ("hasSocialDescription", b.social_description),
                      ("hasBehaviorDescription", b.behavior_description)):
        priv.add((me, LLMP[pred], _text(val, pred)))


def add_portrait_link(obs: Graph, priv: Graph, persona: Persona,
                      mode: str, model: str) -> None:
    """Link the persona to its portrait file (both graphs); provenance private only.

    Deterministic and independent of whether the file was written.
    """
    if mode == "none":
        return
    me = DATA[persona.id]
    img = DATA[f"{persona.id}_portrait"]
    for g in (obs, priv):
        g.add((me, FOAF.img, img))
        g.add((img, RDF.type, FOAF.Image))
        g.add((img, SCHEMA.contentUrl, Literal(PORTRAIT_FILES[mode], datatype=XSD.string)))
        g.add((img, SCHEMA.encodingFormat, Literal(MIME[mode], datatype=XSD.string)))
    act = DATA[f"{persona.id}_portrait_activity"]
    priv.add((act, RDF.type, PROV.Activity))
    priv.add((act, PROV.generated, img))
    priv.add((act, PRIVPKG.portraitBackend, Literal(mode, datatype=XSD.string)))
    priv.add((act, PRIVPKG.portraitModel, Literal(model, datatype=XSD.string)))
