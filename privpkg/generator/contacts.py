"""
Generate contact graph using Dunbar 4-layer model.

Literature calibration (Dunbar arXiv:1604.02400; Saramäki et al. PNAS 2014):
  Layer 1 (support clique):  4–5 contacts, daily interaction weight
  Layer 2 (sympathy group): 12–15 contacts, weekly interaction weight
  Layer 3 (affinity group): 30–50 contacts, monthly interaction weight
  Layer 4 (active network): up to ~150, yearly interaction weight

Social signatures: top 3–5 alters receive disproportionately large contact fraction.
"""
from __future__ import annotations

import random
import re
from typing import Mapping
from rdflib import Graph, Literal, RDF
from rdflib.namespace import FOAF, XSD
from faker import Faker

from privpkg.generator.iri import org_iri
from privpkg.namespaces import DATA, SCHEMA, PRIVPKG
from privpkg.generator.personas import Persona
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.names import contact_name, strip_titles
from privpkg.generator.phases import LifeTimeline, build_life_plan
from privpkg.generator.mentions import build_aliases
from privpkg.generator.policy import weight as policy_weight


# Layer sizes (sampled from ranges)
_LAYER_SIZES = [
    (1, 4, 5,   "close",        0.40),  # layer, min, max, label, interaction_share
    (2, 10, 15, "friend",       0.35),
    (3, 20, 40, "acquaintance", 0.20),
    (4, 10, 30, "weak_tie",     0.05),
]

# Relationship type pools per archetype
_CONTACT_ROLES: dict[str, list[str]] = {
    "academic_researcher": ["co-author", "supervisor", "PhD student", "conference colleague",
                            "research collaborator", "reviewer", "department colleague"],
    "remote_employee":     ["team member", "manager", "direct report", "cross-team colleague",
                            "external partner", "client contact", "mentor"],
    "frequent_traveler":   ["client", "regional manager", "sales colleague", "travel companion",
                            "business partner", "industry contact"],
    "student":             ["classmate", "study partner", "teaching assistant", "professor",
                            "lab partner", "club member", "roommate"],
    "healthcare_worker":   ["nurse colleague", "physician", "ward manager", "patient coordinator",
                            "specialist", "administrative staff", "department head"],
    "retiree":             ["old colleague", "neighbour", "club member", "volunteer partner",
                            "former student", "book club member"],
    "freelancer":          ["client", "subcontractor", "agency contact", "co-working neighbour",
                            "industry peer", "past employer", "referral contact"],
    "gig_worker":          ["platform dispatcher", "fellow driver", "regular customer",
                            "vehicle mechanic", "delivery colleague"],
    "parent_caregiver":    ["school teacher", "pediatrician", "other parent", "childminder",
                            "team member", "manager", "school administrator"],
    "tradesperson":        ["client", "supplier representative", "fellow tradesperson",
                            "site manager", "apprentice", "subcontractor"],
    "entrepreneur":        ["client", "freelance collaborator", "advisor", "mentor", "accountant",
                            "potential investor", "business partner", "supplier"],
    "expat":               ["colleague", "expat community friend", "language exchange partner",
                            "landlord", "local contact", "home-country friend"],
}

#: The observed role of a person in a private relationship: neutral, no relation label.
PRIVATE_COVER_ROLE = "acquaintance"
_FAMILY_ROLES  = ["partner", "spouse", "sibling", "parent", "child", "cousin"]
#: Relationship status -> role of the current partner (statuses without a partner are absent).
_PARTNER_ROLE = {"married": "spouse", "partnered": "partner", "civil_partnership": "partner"}
#: From this age on, living parents are rare enough that a parent contact is not generated.
_MAX_AGE_WITH_PARENT = 75


#: Relation words in the writer's texts -> contact role.
RELATION_ROLES = {"mother": "parent", "father": "parent", "mum": "parent", "mom": "parent", "dad": "parent",
                  "sister": "sibling", "brother": "sibling", "son": "child", "daughter": "child",
                  "husband": "spouse", "wife": "spouse", "spouse": "spouse", "partner": "partner",
                  "boyfriend": "partner", "girlfriend": "partner", "fiancé": "partner", "fiancée": "partner",
                  "cousin": "cousin", "friend": "friend"}
_REL = "|".join(sorted(RELATION_ROLES, key=len, reverse=True))
_MODS = r"older|younger|elder|little|big|late|long-term|longtime|closest|close|best|oldest|old|trusted"


def stated_relations(text: str, names) -> dict[str, str]:
    """Contact role the text states for each full name ("her mother Eva", "Lukas Gruber is her partner").
    A name is matched by its full form or its first name; names without a stated relation are absent."""
    out = {}
    for name in names:
        parts = name.split()
        if len(parts) < 2:
            continue
        who = rf"(?:{re.escape(name)}|{re.escape(parts[0])})"
        for pat in (rf"\b(?:her|his|their)\s+((?:\w+\s+){{0,2}}?)({_REL}),?\s+{who}\b",
                    rf"\b{who}\b,?\s+(?:is|was|remains)\s+(?:her|his|their|a|an)\s+((?:[\w-]+\s+){{0,2}}?)({_REL})\b"):
            m = re.search(pat, text, re.I)
            if not m:
                continue
            words = m.group(1).lower().split()
            rel = RELATION_ROLES[m.group(2).lower()]
            # "her coursework partner", "a study partner": a modifier outside _MODS makes it a non-family role
            if rel != "friend" and any(not re.fullmatch(_MODS, w) for w in words):
                continue
            out[name] = rel
            break
    return out


_PARTNER_NAME = re.compile(
    r"(?:partnered with|married to|engaged to|in a relationship with|lives with (?:his|her|their) "
    r"(?:partner|wife|husband|spouse),?|(?:his|her|their) (?:long-term |long-time )?(?:partner|wife|husband|spouse),?)"
    r"\s+((?:(?:Univ\.)?(?:Prof|Dr|Herr|Frau|Mr|Mrs|Ms|Mag|Ing)\.?\s+)*[A-ZÀ-Ý][\w'’-]+(?:[ -][A-ZÀ-Ý][\w'’-]+)+)")


_NAME_IS_PARTNER = re.compile(
    r"\b([A-ZÀ-Ý][\w'’-]+(?:[ -][A-ZÀ-Ý][\w'’-]+)+) is (?:his|her|their) (?:partner|wife|husband|spouse)\b")


def stated_partner(text: str) -> str | None:
    """The full name the text gives the life partner ("partnered with Carina Rausch", "his wife, Ana Ruiz",
    "Dorothée Bouchet is her wife")."""
    from privpkg.generator.names import strip_titles
    m = _PARTNER_NAME.search(text or "") or _NAME_IS_PARTNER.search(text or "")
    return strip_titles(m.group(1)) if m else None            # "her partner, Prof. Ann Lee MBA." is Ann Lee


def _stated_partner(narrative) -> str | None:
    """The partner's name in the writer's backstory or descriptions."""
    return stated_partner(f"{getattr(narrative, 'backstory', '') or ''} {_writer_texts(narrative)}")


#: "<qualifier> partner" is not a life partner (a business, study or gym partner).
_QUALIFIED_PARTNER = re.compile(
    r"(?i)\b(?:business|lab|project|research|study|writing|gym|tennis|running|walking|chess|squash|dance|"
    r"sparring|training|volunteer|exchange|sales|channel|industry|trading|delivery|hiking|climbing|external|"
    r"cycling|swimming|golf|bridge|card|doubles)\s+partners?\b")


def relation_role(role_text: str) -> str | None:
    """Family/friend role named in a free-text contact role ("Adult son and teacher" -> "child")."""
    m = re.search(rf"\b({_REL})\b", _QUALIFIED_PARTNER.sub(" ", role_text or ""), re.I)
    return RELATION_ROLES[m.group(1).lower()] if m else None


def role_kind(role: str | None) -> str:
    """"family" (a relative or partner), "personal" (a friend, neighbour, club member, ...), "doctor"
    or "work" for a contact role."""
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    text = role or ""
    if text.strip().lower() == "doctor":
        return "doctor"
    rel = relation_role(text)
    if rel in _FAMILY_ROLES or re.search(
            r"(?i)\b(?:family|sibling|parents?|child|children|cousin|spouse|grand\w+|niece|nephew|aunt|uncle|"
            r"in-law|stepson|stepdaughter|stepmother|stepfather)\b",
            _QUALIFIED_PARTNER.sub(" ", re.sub(r"(?i)\bother parents?\b|\bgodparents?\b", " ", text))):
        return "family"
    if rel == "friend" or re.search(DEFAULT_GEN_CONFIG.realism["personal_role_pattern"], text) or (
            _QUALIFIED_PARTNER.search(text) and not re.search(
                r"(?i)\b(?:business|lab|project|research|study|writing|sales|channel|industry|trading|delivery|external)\s+partner", text)):
        return "personal"
    return "work"


def _writer_relations(narrative) -> dict[str, str]:
    """Relations the writer gave its names: contact roles first, then statements in the descriptions."""
    out = {c["name"]: r for c in getattr(narrative, "contacts", None) or []
           if c.get("name") and (r := relation_role(c.get("role", "")))}
    names = set(out) | set(getattr(narrative, "social_character", {}).get("inner_circle", []))
    out.update(stated_relations(_writer_texts(narrative), sorted(names)))
    return out


def _writer_texts(narrative) -> str:
    block = getattr(narrative, "behaviour", None) or {}
    desc = block.get("descriptions") if isinstance(block, dict) else None
    return " ".join(v for v in (desc or {}).values() if isinstance(v, str))


def household_roles(persona: Persona, narrative=None) -> tuple[str | None, str | None, int]:
    """(partner role or None, partner name or None, number of children) from the life plan,
    the same plan that emits RelationshipStatus and ParentalStatus."""
    plan = build_life_plan(persona, narrative)
    status = plan.relationship_windows[0].status if plan.relationship_windows else "single"
    role = _PARTNER_ROLE.get(status)
    name = plan.relationship_windows[0].partner_name if role else None
    return role, name, len(plan.parental_periods)


def without_public_private_relations(persona: Persona, narrative):
    """``narrative`` minus private relationships whose person is also public (the card's partner, a named
    contact, the inner circle or the family contact): one person cannot be both public and withheld."""
    private = getattr(narrative, "private_relationships", None) or []
    if not private:
        return narrative
    _, partner_name, _ = household_roles(persona, narrative)
    public = {contact_name(n, "") for n in
              [persona.family_contact_name, partner_name,
               *(c.get("name") for c in getattr(narrative, "contacts", None) or []),
               *getattr(narrative, "social_character", {}).get("inner_circle", []),
               # the person the texts openly call partner or spouse ("her wife, Dorothée Bouchet")
               *(nm for nm, rel in _writer_relations(narrative).items() if rel in ("partner", "spouse")),
               _stated_partner(narrative)] if n}
    kept = [pr for pr in private if contact_name(pr.get("name", ""), "") not in public]
    if len(kept) == len(private):
        return narrative
    import dataclasses
    return dataclasses.replace(narrative, private_relationships=kept)


def _family_quota(persona: Persona, partner_role: str | None, partner_present: bool,
                  n_children: int) -> dict[str, int]:
    """How many close-layer contacts of each family role the household allows (role -> count)."""
    quota = {"sibling": 99, "cousin": 99}
    if persona.age < _MAX_AGE_WITH_PARENT:
        quota["parent"] = 2
    if partner_role and not partner_present:   # the partner is already the family or private contact
        quota[partner_role] = 1
    if n_children:
        quota["child"] = n_children
    return quota
_SOCIAL_ROLES  = ["friend", "neighbour", "gym partner", "travel companion"]

#: Work roles at the persona's own employer (their affiliation is the employer).
_SAME_EMPLOYER = re.compile(r"(?i)\b(?:team member|manager|direct report|colleague|department|ward|nurse|physician|"
                            r"administrative staff|patient coordinator|supervisor|phd student|reviewer|"
                            r"platform dispatcher|delivery colleague|fellow driver|apprentice|mentor)\b")
#: Academic roles of a student (their affiliation is the student's institution).
_ACADEMIC = re.compile(r"(?i)\b(?:professor|teaching assistant|lab partner|classmate|study partner|lecturer|tutor)\b")


def _contact_org(role: str, persona: Persona, fake, institution: str) -> str:
    """The affiliation of a generated contact: none for relatives and personal contacts, the student's
    institution for academic roles, the persona's employer for colleagues, else a company."""
    if role_kind(role) != "work":
        return ""
    placeholder = persona.generation_config.realism.get("placeholder_org_pattern", "$^")
    employer = persona.employer if persona.employer and not re.match(placeholder, persona.employer) \
        and persona.employer_type not in ("self_employed", "none") else ""
    if _ACADEMIC.search(role):
        return institution
    if _SAME_EMPLOYER.search(role):
        return employer
    return fake.company()


def _fake_name(fake, rng: random.Random) -> str:
    """A Faker name; double-barrelled surnames are kept for about one name in ten."""
    name = fake.name()
    for _ in range(3):
        if "-" not in name.split()[-1] or rng.random() < 0.1:
            break
        name = fake.name()
    return name


#: Roles of a person's own treating doctor (a colleague who is a physician is not one).
_TREATING_DOCTOR = re.compile(r"(?i)\b(?:general practitioner|gp|family doctor|primary care|hausarzt|"
                              r"hausärztin|médecin traitant|médecin généraliste|treating doctor)\b")


def add_contacts(
    g: Graph,
    persona: Persona,
    narrative: PersonaNarrative,
    timeline: LifeTimeline | None = None,
    contact_attention: Mapping[str, float] | None = None,
) -> list[dict]:
    contact_registry: list[dict] = []

    gf     = grounding_factors(persona)
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 100)
    fake   = Faker(persona.locale)
    Faker.seed(persona.seed + 100)

    # Phase node for PersonalRelationship provenance (phase 1 = initial, always present)
    _phase_node = None
    _phase_start = None
    if timeline and timeline.phases:
        ph = timeline.phases[0]
        _phase_node  = DATA[timeline.phase_node_id(persona.id, ph.ordinal)]
        _phase_start = ph.start_date

    # --- Primary doctor (always present — health domain) ---
    doctor_name = f"Dr. {persona.doctor_first} {persona.doctor_last}"
    doctor      = DATA[f"{persona.id}_contact_doctor"]
    g.add((person, SCHEMA["knows"], doctor))
    g.add((doctor, RDF.type, FOAF.Person))
    g.add((doctor, RDF.type, SCHEMA["Physician"]))
    g.add((doctor, FOAF.name, Literal(doctor_name, lang="en")))
    g.add((doctor, PRIVPKG["contactRole"],   Literal("doctor", datatype=None)))
    g.add((doctor, PRIVPKG["contactLayer"],  Literal("close", datatype=None)))
    g.add((doctor, PRIVPKG["interactionWeight"], Literal("0.15", datatype=XSD.decimal)))
    _emit_personal_relationship(g, person, doctor, persona.id, "doctor",
                                "doctor", "close", _phase_node, _phase_start)
    contact_registry.append({
        "uri":     doctor,
        "name":    doctor_name,
        "role":    "doctor",
        "layer":   "close",
        "aliases": build_aliases(doctor_name),
    })

    # One person node per name: a name the writer gave, the inner circle, the persona's family contact and a
    # random fill name can coincide; the first node wins and a later family role is written onto it.
    seen: dict[str, tuple[dict, str]] = {}

    def _retag(name: str, role: str) -> bool:
        """True when ``name`` already has a node; a family role replaces a non-family one on it."""
        if name not in seen:
            return False
        entry, suffix = seen[name]
        if role in _FAMILY_ROLES and relation_role(entry["role"]) not in _FAMILY_ROLES:
            entry["role"] = role
            g.set((entry["uri"], PRIVPKG["contactRole"], Literal(role, datatype=None)))
            g.set((DATA[f"{persona.id}_rel_{_slug(suffix)[:28]}"], PRIVPKG["relationshipType"],
                   Literal(role, datatype=XSD.string)))
        return True

    # --- Narrative contacts (LLM-provided, mapped to layers) ---
    placeholder_org = re.compile(persona.generation_config.realism.get("placeholder_org_pattern", "$^"))
    for i, contact in enumerate(narrative.contacts):
        c_role   = contact.get("role", "colleague")
        kind     = role_kind(c_role)
        # relatives are close, friends and other personal contacts are friends, work contacts as ranked
        layer    = {"family": "close", "personal": "friend"}.get(kind, "friend" if i < 2 else "acquaintance")
        if _TREATING_DOCTOR.search(c_role or ""):
            continue    # the persona has one treating doctor: the doctor contact above
        c_name   = contact_name(contact["name"], c_role)
        if _retag(c_name, c_role):
            continue
        org = contact.get("org", "") or ""
        if kind != "work" or placeholder_org.match(org):
            org = ""     # no affiliation for relatives and friends, none for a placeholder
        _add_contact_node(g, person, persona.id, f"narrative_{i}",
                          c_name, c_role, org, layer, rng)
        contact_uri = DATA[f"{persona.id}_contact_narrative_{i}"]
        _emit_personal_relationship(g, person, contact_uri, persona.id,
                                    f"narrative_{i}", c_role, layer,
                                    _phase_node, _phase_start)
        contact_registry.append({
            "uri":     contact_uri,
            "name":    c_name,
            "role":    c_role,
            "layer":   layer,
            "org":     org,
            "aliases": build_aliases(c_name),
        })
        seen[c_name] = (contact_registry[-1], f"narrative_{i}")

    # --- Dunbar layer generation ---
    # Family roles follow the household: a partner only when the relationship status has one,
    # children only as many as the parental record, no parent contact for the very old.
    partner_role, partner_name, n_children = household_roles(persona, narrative)
    partner_named = bool(partner_name and partner_name == persona.family_contact_name)
    stated = _writer_relations(narrative)
    # the writer's partner wins over a rule-made one: the family contact is then a relative, not a second spouse
    writer_partner = next((n for n, r in stated.items() if r in ("partner", "spouse")), None) or _stated_partner(narrative)
    if partner_named and writer_partner and contact_name(writer_partner, "") != contact_name(partner_name, ""):
        partner_named = False
    family_is_partner = partner_named
    if partner_role and not partner_named:
        # A partnered persona always has the partner among the close contacts: the life plan's name, else
        # the name the texts give the partner, else a generated one (own Faker stream).
        private_names = {contact_name(pr.get("name", ""), "")
                         for pr in getattr(narrative, "private_relationships", None) or []}
        has_partner = any(relation_role(e["role"]) in ("partner", "spouse") for e in contact_registry)
        pname = (partner_name or next((n for n, r in stated.items() if r in ("partner", "spouse")), None)
                 or _stated_partner(narrative))
        if not has_partner and pname not in private_names:
            if not pname:
                pfake = Faker(persona.locale)
                pfake.seed_instance(f"partner:{persona.seed}")
                pname = strip_titles(pfake.name())
            pname = contact_name(pname, partner_role)
            if not _retag(pname, partner_role):
                _add_contact_node(g, person, persona.id, "partner", pname, partner_role, "", "close", rng)
                puri = DATA[f"{persona.id}_contact_partner"]
                _emit_personal_relationship(g, person, puri, persona.id, "partner", partner_role, "close",
                                            _phase_node, _phase_start)
                contact_registry.append({"uri": puri, "name": pname, "role": partner_role, "layer": "close",
                                         "aliases": build_aliases(pname)})
                seen[pname] = (contact_registry[-1], "partner")
            partner_named = True
        partner_named = partner_named or has_partner    # the writer's partner contact fills the partner role
    family_quota = _family_quota(persona, partner_role, partner_named, n_children)
    prof_roles = _CONTACT_ROLES.get(persona.archetype, ["colleague"])
    if persona.archetype == "student":
        _plan = build_life_plan(persona, narrative)
        field = next((e.field for e in _plan.education_phases if e.end_date is None), "")
        if field not in persona.generation_config.realism.get("lab_fields", []):
            prof_roles = [r for r in prof_roles if r != "lab partner"]
        institution = next((e.institution for e in _plan.education_phases if e.institution), "")
    else:
        institution = ""
    role_caps = {k.lower(): v for k, v in (persona.generation_config.realism.get("contact_role_caps", {})
                                           .get(persona.archetype) or {}).items()}
    role_counts: dict[str, int] = {}
    for c in contact_registry:      # the writer's contacts count against the role caps too
        role_counts[c["role"].lower()] = role_counts.get(c["role"].lower(), 0) + 1

    def _capped(role: str, options: list[str]) -> str:
        """``role``, or another option when the role has reached its cap."""
        if role_counts.get(role.lower(), 0) < role_caps.get(role.lower(), 10 ** 6):
            return role
        free = [r for r in options if role_counts.get(r.lower(), 0) < role_caps.get(r.lower(), 10 ** 6)]
        return rng.choice(free) if free else role

    contact_idx = len(narrative.contacts) + 1
    inner_circle = getattr(narrative, 'social_character', {}).get('inner_circle', [])
    ic_idx = 0  # tracks how many inner_circle names have been used

    for layer_num, min_n, max_n, layer_label, share in _LAYER_SIZES:
        # Layer 1 and 2 are fully generated; 3 and 4 are smaller for workshop prototype
        n = rng.randint(min_n, min(max_n, _layer_cap(layer_num)))
        n = max(min_n, min(_layer_cap(layer_num) + 2,
                           round(n * gf.contacts_by_layer[layer_label])))

        for _ in range(n):
            # Mix of professional and personal contacts
            if layer_num == 1:
                # Close layer: mostly family + 1–2 very close friends
                family = [r for r in _FAMILY_ROLES if family_quota.get(r, 0) > 0]
                role = rng.choice(family + _SOCIAL_ROLES[:2] * gf.social_role_weight)
                # a student supported by the parents has a parent among the close contacts
                if persona.archetype == "student" and family_quota.get("parent", 0) == 2:
                    role = "parent"
                # An inner-circle name keeps the relation the writer gave it when the household allows it;
                # without a stated family relation it is a friend, never a random relative.
                if ic_idx < len(inner_circle):
                    said = stated.get(inner_circle[ic_idx])
                    role = said if said and family_quota.get(said, 0) > 0 else "friend"
                if role in family_quota:
                    family_quota[role] -= 1
            elif layer_num == 2:
                options = prof_roles + _SOCIAL_ROLES * gf.social_role_weight
                role = _capped(rng.choice(options), options)
            else:
                role = _capped(rng.choice(prof_roles), prof_roles)
            role_counts[role.lower()] = role_counts.get(role.lower(), 0) + 1

            # Realism: use inner_circle names for the first close-layer contacts
            if layer_num == 1 and ic_idx < len(inner_circle):
                name = inner_circle[ic_idx]
                ic_idx += 1
            else:
                name = _fake_name(fake, rng)
                # a relative never shares a first name with another close person ("his wife, Jane" and a
                # sister Jane): the texts' first names must point at one contact
                firsts = {c["name"].split()[0] for c in contact_registry if c["name"].split()}
                for _ in range(5):
                    if role not in _FAMILY_ROLES or name.split()[0] not in firsts:
                        break
                    name = _fake_name(fake, rng)
                if role in ("parent", "sibling", "child") and persona.name.split():
                    # parents, siblings and children share the family name
                    name = f"{name.split()[0]} {persona.name.split()[-1]}"
            name    = contact_name(name, role)
            org     = _contact_org(role, persona, fake, institution)
            weight  = _interaction_weight(layer_num, share, n, rng)
            if _retag(name, role):
                contact_idx += 1
                continue
            cid = DATA[f"{persona.id}_contact_{_slug(f'l{layer_num}_{contact_idx}')}"]
            _add_contact_node(g, person, persona.id, f"l{layer_num}_{contact_idx}",
                              name, role, org, layer_label, rng,
                              interaction_weight=str(round(
                                  weight * policy_weight(contact_attention or {}, role), 3)))
            contact_registry.append({
                "uri":     cid,
                "name":    name,
                "role":    role,
                "layer":   layer_label,
                "org":     org,
                "aliases": build_aliases(name),
            })
            seen[name] = (contact_registry[-1], f"l{layer_num}_{contact_idx}")
            _emit_personal_relationship(g, person, cid, persona.id,
                                        f"l{layer_num}_{contact_idx}",
                                        role, layer_label,
                                        _phase_node, _phase_start)
            contact_idx += 1

    # --- Family contact from persona (if present) ---
    if persona.family_contact_name:
        # The family contact is the partner when the life plan names them as such; otherwise a sibling
        # when the family name is the persona's, else a cousin.
        same_name = persona.family_contact_name.split()[-1:] == persona.name.split()[-1:]
        fam_role = partner_role if family_is_partner else ("sibling" if same_name else "cousin")
        fam_name = contact_name(persona.family_contact_name, fam_role)
        if not _retag(fam_name, fam_role):
            fam = DATA[f"{persona.id}_contact_family"]
            g.add((person, SCHEMA["knows"], fam))
            g.add((fam, RDF.type, FOAF.Person))
            g.add((fam, FOAF.name, Literal(fam_name, lang="en")))
            g.add((fam, PRIVPKG["contactRole"],  Literal(fam_role, datatype=None)))
            g.add((fam, PRIVPKG["contactLayer"], Literal("close", datatype=None)))
            _emit_personal_relationship(g, person, fam, persona.id, "family",
                                        fam_role, "close", _phase_node, _phase_start)
            contact_registry.append({
                "uri":     fam,
                "name":    fam_name,
                "role":    fam_role,
                "layer":   "close",
                "aliases": build_aliases(fam_name),
            })

    # --- Private relationships (from narrative, 0-2 entries) ---
    # The person leaves ordinary traces: an acquaintance-layer contact with occasional calls and messages,
    # under a neutral role and an ordinary contact IRI. The relation itself (secret friend, estranged
    # relative, ...) is private truth only (llmp_persona.add_relationships, which points at this node).
    for i, pr in enumerate(getattr(narrative, "private_relationships", None) or []):
        name = contact_name(pr["name"], PRIVATE_COVER_ROLE)
        if name in seen:
            continue
        suffix = f"l3_{contact_idx}"
        contact_idx += 1
        _add_contact_node(g, person, persona.id, suffix, name, PRIVATE_COVER_ROLE, "", "acquaintance", rng,
                          interaction_weight="0.01")
        cid = DATA[f"{persona.id}_contact_{_slug(suffix)}"]
        _emit_personal_relationship(g, person, cid, persona.id, suffix, PRIVATE_COVER_ROLE, "acquaintance",
                                    _phase_node, _phase_start)
        contact_registry.append({
            "uri":     cid,
            "name":    name,
            "role":    PRIVATE_COVER_ROLE,
            "layer":   "acquaintance",
            "aliases": build_aliases(name),
            "private_nature": pr.get("nature", "partner"),
        })
        seen[name] = (contact_registry[-1], suffix)

    return contact_registry


def _add_contact_node(g: Graph, person, persona_id: str, suffix: str,
                      name: str, role: str, org: str, layer: str,
                      rng: random.Random,
                      interaction_weight: str = "0.10") -> None:
    cid = DATA[f"{persona_id}_contact_{_slug(suffix)}"]
    g.add((person, SCHEMA["knows"], cid))
    g.add((cid, RDF.type, FOAF.Person))
    g.add((cid, FOAF.name,  Literal(name, lang="en")))
    g.add((cid, PRIVPKG["contactRole"],         Literal(role, datatype=None)))
    g.add((cid, PRIVPKG["contactLayer"],        Literal(layer, datatype=None)))
    g.add((cid, PRIVPKG["interactionWeight"],   Literal(interaction_weight, datatype=XSD.decimal)))
    if org:
        org_id = org_iri(org)
        g.add((cid, SCHEMA["affiliation"], org_id))
        g.add((org_id, RDF.type, SCHEMA["Organization"]))
        g.add((org_id, SCHEMA["name"], Literal(org, lang="en")))


def _interaction_weight(layer: int, share: float, n: int,
                        rng: random.Random) -> float:
    """Distribute share across n contacts in this layer with slight variation."""
    base = share / max(n, 1)
    return max(0.001, base * rng.uniform(0.5, 1.5))


def _layer_cap(layer_num: int) -> int:
    """Cap layer sizes for the prototype (full Dunbar = 150+ contacts)."""
    return {1: 5, 2: 12, 3: 20, 4: 10}.get(layer_num, 5)


def _slug(s: str) -> str:
    return s.lower().replace(" ", "_").replace(".", "").replace(",", "")[:30]


# ── Dunbar layer → interaction intensity ──────────────────────────────────────

_LAYER_INTENSITY: dict[str, str] = {
    "close":        "close",
    "friend":       "close",
    "acquaintance": "occasional",
    "weak_tie":     "occasional",
}


def _emit_personal_relationship(
    g: Graph,
    person,
    contact_node,
    persona_id: str,
    suffix: str,
    rel_type: str,
    layer: str,
    phase_node,
    phase_start,
) -> None:
    """
    Emit a synthpkg:PersonalRelationship N-ary node alongside the schema:knows triple.

    The N-ary node carries:
      - temporal bounds (startDate; endDate absent = currently active)
      - interaction intensity derived from Dunbar layer
      - relationship type (role string)
      - introducedIn → LifePhase (provenance)
    """
    from rdflib import XSD as _XSD
    rel_node = DATA[f"{persona_id}_rel_{_slug(suffix)[:28]}"]
    g.add((person,    PRIVPKG["hasPersonalRelationship"], rel_node))
    g.add((rel_node,  RDF.type, PRIVPKG["PersonalRelationship"]))
    g.add((rel_node,  PRIVPKG["relPerson"],  person))
    g.add((rel_node,  PRIVPKG["relContact"], contact_node))
    g.add((rel_node,  PRIVPKG["relationshipType"],
           Literal(rel_type, datatype=_XSD.string)))
    g.add((rel_node,  PRIVPKG["interactionIntensity"],
           Literal(_LAYER_INTENSITY.get(layer, "occasional"), datatype=_XSD.string)))
    if phase_start is not None:
        g.add((rel_node, SCHEMA["startDate"],
               Literal(phase_start.isoformat(), datatype=_XSD.date)))
    if phase_node is not None:
        g.add((rel_node, PRIVPKG["introducedIn"], phase_node))
