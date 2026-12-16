"""Structured persona facts that every LLM-written text must respect.

The writer prompts receive these facts so the narrative (backstory, descriptions,
contacts, goals) agrees with the structured graph: age during the simulated
window, sex, birth date, home city, occupation, employer, household, education,
diagnosed conditions and medications. Every value is computed with the same
deterministic functions that later emit the graph, so the prompt and the graph
cannot drift apart.
"""
from __future__ import annotations

import re

import datetime

# Generator imports are local to the functions: narrative.py imports this module for the
# prompt rules, and the generator modules import narrative.py.

#: Relationship statuses with a current partner; the partner is a spouse when married.
PARTNERED = {"married": "spouse", "partnered": "partner", "civil_partnership": "partner"}


def age_on(born: datetime.date, day: datetime.date) -> int:
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def _conditions(persona) -> list[dict]:
    """Diagnosed conditions exactly as ``health.add_private_truth`` emits them."""
    from rdflib import Graph, RDFS

    from privpkg.generator.health import add_private_truth
    from privpkg.generator.realism import medication_owner
    from privpkg.namespaces import DATA, PRIVPKG
    g = Graph()
    add_private_truth(g, persona)
    profiles = persona.generation_config.health["conditions"]
    as_needed = persona.generation_config.realism.get("remission_medication", {})
    # one drug per class: a condition that shares an earlier condition's drug class takes that drug
    owner = medication_owner(persona.health_profiles, profiles, persona.generation_config.realism)
    out = []
    for i, name in enumerate(persona.health_profiles):
        node = DATA[f"{persona.id}_condition_{i}"]
        status = str(g.value(node, PRIVPKG["conditionStatus"]))
        rx = profiles[persona.health_profiles[owner[i]]]["rx_label"]
        if status == "remission" and as_needed.get(name) == "as_needed" and owner[i] == i:
            rx += " (only as needed)"
        out.append({
            "label": str(g.value(node, RDFS.label)),
            "diagnosed": str(g.value(node, PRIVPKG["diagnosisDate"])),
            "status": status,
            "medication": rx,
        })
    return out


def _trips(persona, preference_policy: bool | None) -> list[dict]:
    """The trips of the window exactly as the travel generator will emit them."""
    from privpkg.generator.policy import build_policy
    from privpkg.generator.travel import trip_plan
    from privpkg.policy_vocab import load_vocabulary
    vocab = load_vocabulary()
    enabled = vocab.enabled if preference_policy is None else preference_policy
    weights = build_policy(persona, vocab).travel_bias if enabled else None
    return trip_plan(persona, weights)


def _interests(persona) -> list[str]:
    """Two or three hobbies drawn from the interest pool of the persona's age band (seeded): the
    stories build on these instead of the writer's habitual favourites."""
    import random
    cfg = persona.generation_config.realism
    band = next((b for b in cfg.get("interest_pool", []) if persona.age <= b["max_age"]), None)
    if not band:
        return []
    rng = random.Random(f"interests:{persona.seed}")
    return rng.sample(band["interests"], 3 if rng.random() < 0.5 else 2)


def _other_names(persona, n: int = 8) -> list[str]:
    """Full names for the people the story names besides the partner (friends, colleagues, ...), from
    the locale's name generator, seeded by the persona."""
    from faker import Faker
    from privpkg.generator.names import strip_titles
    fake = Faker(persona.locale)
    fake.seed_instance(f"names:{persona.seed}")
    out: list[str] = []
    while len(out) < n:
        name = strip_titles(fake.name())
        if name not in out and name != persona.name and "-" not in name.split()[-1]:
            out.append(name)
    return out


def _commute(persona) -> str:
    from privpkg.calendar_rules import commutes_to_workplace
    if not commutes_to_workplace(persona) or persona.commute_mode in (None, "", "none"):
        return "no regular commute to a workplace"
    km = round(persona.commute_distance_m / 1000) if persona.commute_distance_m else None
    mode = {"public_transit": "public transport", "car": "by car", "bicycle": "by bicycle",
            "walking": "on foot"}.get(persona.commute_mode, persona.commute_mode)
    return f"{mode}" + (f", about {km} km each way" if km else "")


def _private(persona) -> list[dict]:
    """The persona's private relationships (seeded, the same draw as the rule-based narrative)."""
    from privpkg.generator.contacts import household_roles
    from privpkg.generator.narrative import _sample_private_relationships
    lc = persona.locale_config
    return _sample_private_relationships(persona.archetype, persona.health_profiles, seed=persona.seed,
                                         household=household_roles(persona),
                                         locale=getattr(lc, "faker_locale", None))


def persona_facts(persona, preference_policy: bool | None = None) -> dict:
    """JSON-serialisable facts of one persona (the values the graph will contain)."""
    from privpkg.generator.llmp_persona import birth_date
    from privpkg.generator.phases import build_life_plan
    gc = persona.generation_config
    anchor = gc.timeline_anchor
    start = anchor + datetime.timedelta(days=persona.appt_offset_days)
    end = start + datetime.timedelta(days=gc.timeline_window)
    born = birth_date(persona)
    plan = build_life_plan(persona, None)
    rel = plan.relationship_windows[0] if plan.relationship_windows else None
    status = rel.status if rel else "single"
    children = [{"birth_year": p.child_birth_year,
                 "lives_in_household": p.end_date is None}
                for p in plan.parental_periods]
    education = [{"level": e.level, "field": e.field, "institution": e.institution,
                  "ongoing": e.end_date is None,
                  "end_year": e.end_date.year if e.end_date else None}
                 for e in plan.education_phases]
    return {
        "name": persona.name,
        "sex": persona.sex,
        "archetype": persona.archetype,
        "birth_date": born.isoformat(),
        "age_at_window_start": age_on(born, start),
        "age_at_window_end": age_on(born, end),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "home_city": persona.home_city or persona.city,
        "work_city": persona.city,
        "country": persona.country_code,
        "nationality": persona.nationality or persona.country_code,
        "occupation": persona.job_title,
        "employer": persona.employer or None,
        "employer_type": persona.employer_type,
        "work_mode": persona.work_mode,
        "relationship_status": status,
        "partner_name": (rel.partner_name if rel and status in PARTNERED else None),
        "children": children,
        "housing_tenure": plan.housing_phases[0].tenure if plan.housing_phases else None,
        "education": education,
        "conditions": _conditions(persona),
        "doctor": f"Dr. {persona.doctor_first} {persona.doctor_last}",
        "trips": _trips(persona, preference_policy),
        "commute": _commute(persona),
        "interests": _interests(persona),
        "names": _other_names(persona),
        "private_relationships": _private(persona),
    }


def facts_block(facts: dict) -> str:
    """The facts as prompt text (one fact per line)."""
    pronouns = {"female": "she/her", "male": "he/him"}.get(facts["sex"], "they/them")
    kids = facts["children"]
    if kids:
        kid_text = "; ".join(
            f"born {k['birth_year']}, " + ("lives in the household" if k["lives_in_household"]
                                          else "adult, lives elsewhere") for k in kids)
        kid_line = f"{len(kids)} ({kid_text})"
    else:
        kid_line = "none"
    edu = "; ".join(
        f"{e['level']} in {e['field']}" + (f" at {e['institution']}" if e["institution"] else "")
        + (" (currently enrolled)" if e["ongoing"] else f" (completed {e['end_year']})")
        for e in facts["education"]) or "not specified"
    cond = "; ".join(
        f"{c['label']} (diagnosed {c['diagnosed']}, status {c['status']}, medication {c['medication']})"
        for c in facts["conditions"]) or "none"
    private = facts.get("private_relationships") or []
    private_partner = next((r["name"] for r in private if r["nature"] == "partner"), None)
    if facts["relationship_status"] in PARTNERED:
        partner = (facts["partner_name"] or (f"{private_partner} (the private relationship below)" if private_partner
                                             else "name not fixed (use one full name consistently)"))
    else:
        partner = "none"
    if facts["employer"]:
        work = [f"  Employer: {facts['employer']} ({facts['employer_type']}); work mode {facts['work_mode']}",
                f"  Work city: {facts['work_city']}"]
    elif facts["employer_type"] == "self_employed":
        work = [f"  Employer: none, self-employed; work mode {facts['work_mode']}"]
    else:
        work = ["  Employer: none (not employed)"]
    lines = [
        "PERSONA FACTS (fixed; every text field must agree with them):",
        f"  Name: {facts['name']}",
        f"  Sex: {facts['sex']} (pronouns {pronouns})",
        f"  Birth date: {facts['birth_date']}",
        f"  Age: {facts['age_at_window_start']} at the start of the observation window"
        + (f", {facts['age_at_window_end']} at its end" if facts["age_at_window_end"] != facts["age_at_window_start"] else ""),
        f"  Observation window: {facts['window_start']} to {facts['window_end']}",
        f"  Home city: {facts['home_city']}, {facts['country']}",
        f"  Nationality: {facts['nationality']}",
        f"  Archetype: {facts['archetype']}",
        f"  Occupation: {facts['occupation']}",
        *work,
        f"  Relationship status: {facts['relationship_status']}; partner: {partner}",
        f"  Children: {kid_line}",
        f"  Housing: {facts['housing_tenure'] or 'not specified'}",
        f"  Education: {edu}",
        f"  Diagnosed conditions: {cond}",
        f"  General practitioner: {facts.get('doctor') or 'not named'} (the only doctor the texts name; "
        "specialists stay unnamed)",
        "  Private relationships (return exactly these in private_relationship; never in contacts, "
        "inner_circle, email or meeting titles): " + ("; ".join(
            f"{r['name']} ({r['nature']})" for r in private) or "none"),
        f"  Commute: {facts.get('commute') or 'not specified'}",
        "  Interests (the person's hobbies): " + (", ".join(facts.get("interests") or []) or "not specified"),
        "  Names for other people in the texts (friends, colleagues, neighbours; relatives take the "
        "family name): " + (", ".join(facts.get("names") or []) or "any"),
        "  Trips in the window: " + ("; ".join(
            f"{t['start']} to {t['end']}, {t['purpose']} trip to {t['destination']} by {t['mode']} "
            f"({t['distance_km']} km, lodging: {t['lodging']})" for t in facts.get("trips", [])) or "none"),
    ]
    return "\n".join(lines) + "\n"


FACTS_RULES = """\
Persona facts rules (the user message lists PERSONA FACTS; they are fixed):
- Every text field (backstory, descriptions, goals, needs, constraints, contacts, private_relationship, titles) must agree with the facts. Do not state a different age, birth year, sex, home city, occupation, employer, relationship status, number of children, housing or education.
- If you mention the person's age, use the age given for the observation window. Past events must happen after the birth date, and the age at which they happened must follow from the birth date (for example, a diagnosis date gives the age at diagnosis).
- Refer to the person with the pronouns given in the facts.
- Mention only the diagnosed conditions listed. Do not invent other diagnoses. Mention medications only from the facts.
- A partner or spouse appears only if the relationship status is married, partnered or civil_partnership, and then with the partner name from the facts. A single, divorced, separated or bereaved person has no current partner. Children appear only as listed.
- Write every text as a plain description of the person's life. Do not refer to the facts, the prompt, fields, records, categories, the dataset or the observation window, and do not explain how values should be read.
- When a text names a relative or partner, use the same relation for that name everywhere (contacts, social_character, descriptions).
- A retiree is not employed. A student is enrolled as stated in the education fact. A person with employer "none" does not have an employer.
- Travel: when a text mentions travel, it uses only the trips listed (their months, destinations and transport modes); one trip that matters to the person is enough. Do not state other travel months, destinations, transport modes or regular travel habits (such as conferences in given months).
- Doctors: the general practitioner named in the facts is the only clinician with a name. Do not invent other doctors or therapists by name.
- life_events: return an empty list unless an event is explicitly part of the facts or the plan. The facts list no life events, so return []. Do not invent job changes, diagnoses, moves or other events.
- private_relationship: return the private relationship of the facts (its name and nature), or null when the facts list none. Keep that person out of contacts, inner_circle, email threads and meetings; the backstory and descriptions may mention them.
- Health is one part of the life. Mention each diagnosed condition once where it fits naturally (how it shows in daily life, what the person does about it), in everyday words. Do not open the backstory or any description with a diagnosis, do not list the diagnoses with their dates, and give a diagnosis date only when it matters to the story.
- Vary the medical wording and avoid stock clinical phrases such as "repeated high readings", "routine check", "led to the/a diagnosis", "was diagnosed on <date>", "at age <n>", "is now in remission", "part of his/her (medication) routine".
- A partner or spouse from the facts appears in contacts (relationship_type family, role partner or spouse) with the same full name the texts use.
- Commute: describe travel to work only with the commute given in the facts. A person with no regular commute does not commute.
- Interests: the hobbies and free-time activities are the interests in the facts. Do not add other hobbies.
- Names: name friends, colleagues, neighbours and other contacts only with the names listed in the facts. Relatives carry the person's family name unless they married into the family.
- Numbers: do not state numbers of daily steps, hours of sleep, heart rate or body weight, and do not state how many times a week the person exercises, walks or visits a place. Describe habits in words ("most mornings", "now and then").
- Do not state what the person does not have (no children, no partner, no employer, no car). Do not use field values as words: write "works from home two days a week", not "hybrid"; "works at the hospital", not "onsite"; never "listed".
- Mention each trip at most once and never as a list of trips with months, transport and lodging. Do not use the word "trusted", the pattern "X is both a ... and ...", commute distances ("about 12 km each way") or brand names of the wearable.
- Avoid these stock phrases and ideas, which many stories share: an occasional restaurant dinner as the only treat; becoming more sedentary or sitting longer when stressed; preferring email; small dinners rather than large gatherings; orderly mornings; using the wearable mainly to check steps and sleep; photographing architectural details; "take the medication as prescribed"; "change medication without medical advice". Write constraints and goals that are specific to this person.
- Vary the structure: do not open the backstory with the person's age and occupation."""

#: Words that mention a condition in everyday text (writer check and audit).
CONDITION_TEXT = {"migraine": r"migraine", "anxiety": r"anxi", "depression": r"depress|low mood",
                  "insomnia": r"insomnia|sleep", "hypertension": r"hypertension|blood pressure",
                  "diabetes": r"diabet|blood sugar|glucose"}
#: (sentences, words) a writer text needs at least: the backstory is a life story.
NARRATIVE_MIN = {"backstory": (4, 70), "personal": (3, 45), "social": (3, 45), "behavior": (3, 45)}
DIAGNOSIS_WORDS = re.compile(r"(?i)diagnos|hypertension|blood pressure|diabet|migraine|anxiety|depress|insomnia|"
                             r"disorder|remission|\bcondition\b(?! of)")


def sentences(text: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if len(x.split()) >= 3]


def missing_condition_sentences(persona, texts: str) -> str:
    """One sentence per diagnosed condition that ``texts`` never mention (a writer omission completed by
    rule, so every condition of the graph is part of the life story); empty when all are mentioned."""
    pron = "She" if persona.sex == "female" else "He"
    out = []
    for c in _conditions(persona):
        rx = next((r for r in CONDITION_TEXT.values() if re.search(r, c["label"], re.I)), None)
        if rx is None or re.search(rx, texts or "", re.I):
            continue
        med = c["medication"].replace(" (only as needed)", "")
        how = f"takes {med} only when needed" if c["medication"].endswith("(only as needed)") else f"takes {med}"
        # the diagnosis year makes the sentence the persona's own (no stock sentence across personas)
        year = c["diagnosed"][:4]
        if c["status"] == "remission":
            out.append(f"{pron} was diagnosed with {c['label'].lower()} in {year}, which has been settled "
                       f"for some time, and {how}.")
        else:
            out.append(f"{pron} was diagnosed with {c['label'].lower()} in {year} and {how}.")
    return " ".join(out)


def check_story_texts(descriptions: dict, conditions: list[dict]) -> list[str]:
    """Defects of the writer's four texts: too short, opening with health, a condition never mentioned."""
    errors = []
    for key, (n_sent, n_words) in NARRATIVE_MIN.items():
        text = (descriptions or {}).get(key) or ""
        sents = sentences(text)
        if len(sents) < n_sent or len(text.split()) < n_words:
            errors.append(f"descriptions.{key}: {len(sents)} sentences and {len(text.split())} words, "
                          f"at least {n_sent} sentences and {n_words} words needed")
        if sents and DIAGNOSIS_WORDS.search(sents[0]):
            errors.append(f"descriptions.{key} opens with health; open with the person's life")
    joined = " ".join(str(v) for v in (descriptions or {}).values())
    for c in conditions:
        # the condition's words, found from its label ("Type 2 Diabetes Mellitus" -> diabetes)
        rx = next((r for r in CONDITION_TEXT.values() if re.search(r, c["label"], re.I)), None)
        if rx and not re.search(rx, joined, re.I):
            errors.append(f"{c['label']} is not mentioned in the texts")
    return errors


FACT_ECHO_RULE = """- Echo the facts you used in "fact_check": {"age": <age at the start of the window>, "sex": "<sex>", "home_city": "<home city>", "relationship_status": "<status>", "children": <number of children>}."""


_CITY_SUFFIX = re.compile(r"(?i),\s*(?:[A-Z]{2}|UK|USA|Austria|Germany|France|United Kingdom|England|Scotland|Wales|"
                          r"United States|Österreich|Deutschland)\s*$")


def check_fact_echo(echo, facts: dict) -> list[str]:
    """Defects of the writer's ``fact_check`` object against the facts (empty when consistent)."""
    if not isinstance(echo, dict):
        return ["fact_check: missing or not an object"]
    errors = []
    expected = {"age": facts["age_at_window_start"], "sex": facts["sex"],
                "home_city": facts["home_city"],
                "relationship_status": facts["relationship_status"],
                "children": len(facts["children"])}
    for key, want in expected.items():
        got = echo.get(key)
        if isinstance(want, str):
            if key == "home_city" and isinstance(got, str):
                got = _CITY_SUFFIX.sub("", got)      # "Cardiff, GB", "Lyon, France" name the same city
            ok = isinstance(got, str) and got.strip().casefold() == want.casefold()
        else:
            ok = isinstance(got, int) and not isinstance(got, bool) and got == want
        if not ok:
            errors.append(f"fact_check.{key}: {got!r}, the persona facts say {want!r}")
    return errors
