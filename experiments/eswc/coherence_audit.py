"""Coherence and diversity audit of a built collection (gate before release).

Per persona it compares the LLM-written text (backstory, descriptions, goals, needs, constraints) with the
structured graph, checks temporal plausibility and household consistency, and per collection it measures
diversity. Any violation makes the exit status 1.

CLI: python -m experiments.eswc.coherence_audit <collection dir> [--out DIR] [--jobs N]
Writes <out>/coherence_audit.json and <out>/coherence_audit.txt (default out: the collection dir).

Checks and thresholds (THRESHOLDS below):
  narrative  age        stated current age ("NN-year-old", "aged NN", "NN years old", "in her NNs") of the
                        persona vs its age in the window (age at anchor to age at window end, +-1 year)
             past ages  "in 2016, aged 70" must follow from the birth year (+-1)
             pronouns   she/her vs he/him counts against the recorded gender (majority must agree)
             home       "lives/based/resides/flat/home in <known city>" must name the home or work city
             work       retiree or not-employed persona described as working or employed; employer named in
                        "works at/for <locale employer>" must be the recorded employer
             household  partner/spouse words without a partnered status; possessive child words without a
                        recorded child; "lives alone" with a partner
             meta       text about the data ("observation window", "recorded as", "fields") instead of the person
             relations  relation the text states for a named contact ("her mother Eva") vs its role
             health     condition or medication names from the condition catalogue that the persona does
                        not have
             years      four-digit years in descriptions before the birth year or after the window end
             echo       the writer's fact_check (llm_trace) must match the graph (age +-1, sex, home city)
  temporal   activity dates (orders, refills, trips, sensor results, events) inside the window
             [anchor, anchor + max offset + window + slack]; no dated fact before the birth date;
             age within the archetype's configured range; retiree has no employer
  structure  one name has one relation (not friend and cousin, not sibling and parent); housing phase city equals the home location; spouse/partner contacts only with a partnered status and at most one; child contacts at
             most the recorded children; parent age at a child's birth in [16, 55]
  privacy    the observed graph must not reveal a private relationship's type: no private-relation property,
             isPrivateContact flag or _contact_private_ IRI; the person may be an ordinary contact, but
             without a relation role or type, outside the close layer, not named with a relation word in a
             title, and with one node only
  contacts   one person node per name; no honorific or post-nominal on a name unless the role is professional
             (doctor, professor, ...)
  consistency  email subject/body, repetition and senders; contact layers and dangling references;
             pay bands, rent payees and household costs; meetings, commute and worship places; numbers
             stated in the text (experiments/eswc/consistency_audit.py)
  realism    travel modes and purposes, spending vs income, merchant frequencies, income types, housing
             payees, archetype templates, gig titles, condition phases and medication, doctors,
             appointments and sick leave (experiments/eswc/realism_audit.py)
  diversity  duplicate full names; per locale the most common home city share and distinct cities;
             distinct birth dates; contact full names shared by personas; near-duplicate sentences across
             personas (5-word shingle Jaccard) among LLM-written texts; sex and relationship status per
             archetype and sex per locale not 100 % one value (groups of >= 4); housing tenure, children and
             nationality per archetype are reported
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rdflib import RDF, RDFS, Dataset, Literal, URIRef
from rdflib.namespace import FOAF

from experiments.eswc.lib.layout import persona_dirs
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.contacts import relation_role, stated_relations
from privpkg.generator.names import TITLED_ROLES, has_title
from privpkg.namespaces import LLMP, NAMED_GRAPHS, PRIVPKG, REL, SCHEMA

from experiments.eswc.consistency_audit import check_consistency, extract_consistency
from experiments.eswc.realism_audit import check_realism, extract_realism

THRESHOLDS = {
    "age_tolerance_years": 1,          # stated age vs age in the window
    "window_slack_days": 7,            # activity dates after the latest possible window end
    "max_home_city_share": 0.34,       # most common home city among one locale's personas
    "min_distinct_home_city_ratio": 0.5,
    "min_distinct_birthdate_ratio": 0.95,
    "max_duplicate_names": 0,
    "max_contact_collision_ratio": 0.01,   # shared contact full names / distinct contact full names
    "shingle_size": 5,
    "near_duplicate_jaccard": 0.6,     # sentence pairs at or above this are near duplicates
    "min_sentence_words": 8,
    "max_near_duplicate_pairs": 0,
    "stock_phrase_share": 0.2,         # a 5-word phrase in this share of LLM personas (at least 3) is stock
    "parent_age_at_child_birth": (16, 55),
    "min_group_for_attribute_checks": 4,   # archetype / locale groups smaller than this are only reported
    "max_single_value_share": 0.999,
    "max_trip_length_share": 0.5,          # one trip length for more than this share of the trips       # sex and relationship status: a group may not be 100 % one value
}

TEXT_PREDICATES = {
    "backstory": LLMP.hasBackstory, "personal": LLMP.hasPersonalDescription,
    "social": LLMP.hasSocialDescription, "behavior": LLMP.hasBehaviorDescription,
}
CONSTRAINT_PREDICATES = (LLMP.mustDo, LLMP.mustNotDo, LLMP.shouldDo, LLMP.shouldNotDo, LLMP.mayDo)
ACTIVITY_DATE_PREDICATES = (SCHEMA.orderDate, PRIVPKG.refillDate, PRIVPKG.travelDeparture,
                            PRIVPKG.travelReturn, URIRef("http://www.w3.org/ns/sosa/resultTime"),
                            PRIVPKG.resultDate)
EVENT_TYPES = (SCHEMA.Event, PRIVPKG.CallEvent, PRIVPKG.Transaction, PRIVPKG.LocationVisit)
PRIVATE_RELATION_PROPERTIES = (REL.lifePartnerOf, PRIVPKG.estrangedRelativeOf, PRIVPKG.supportGroupContactOf,
                               PRIVPKG.secretFriendOf)
PARTNER_STATUSES = {"married", "partnered", "civil_partnership"}
GENDER = {"woman": "female", "man": "male"}
RELATIONAL = (r"son|daughter|sons|daughters|child|children|kid|kids|brother|sister|mother|father|mum|mom|"
              r"dad|parent|parents|partner|husband|wife|friend|colleague|niece|nephew|grandchild|"
              r"grandchildren|granddaughter|grandson|cousin|neighbour|neighbor|dog|cat|patient|client")


# ── extraction ────────────────────────────────────────────────────────────────

def _s(v):
    return None if v is None else str(v)


def _date(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


RELATION_LABEL = re.compile(r"(?i)\b(?:partner|spouse|husband|wife|secret|estranged|support group|"
                            r"sibling|parent|child|cousin|mother|father|sister|brother|relative|lover|affair)\b")


def private_relation_leaks(observed, private=None) -> list[str]:
    """Ways the observed graph reveals a private relationship's TYPE (empty = none).

    The person may leave ordinary traces (a contact with occasional calls and messages), but the observed
    graph carries no private-relation property, no ``isPrivateContact`` flag, no ``_contact_private_`` IRI,
    and the person's contact node has no relation label: its role and relationship type name no family,
    partner or private relation, it is not in the close layer, and no thread or event title pairs the
    name with such a word.
    """
    def short(x):
        return str(x).rsplit("/", 1)[-1]

    leaks = [f"{short(s)} {short(p)} {short(o)}" for s, p, o in observed
             if "_contact_private_" in str(s) or "_contact_private_" in str(o)]
    leaks += [f"isPrivateContact flag on {short(s)}" for s in observed.subjects(PRIVPKG.isPrivateContact, None)]
    for prop in PRIVATE_RELATION_PROPERTIES:
        leaks += [f"{short(s)} {short(prop)} {short(o)} in observed" for s, o in observed.subject_objects(prop)]
    if private is None:
        return sorted(set(leaks))
    nodes = {o for prop in PRIVATE_RELATION_PROPERTIES for o in private.objects(None, prop)}
    titles = [str(o) for p_ in (SCHEMA.name,) for o in observed.objects(None, p_)]
    for n in sorted(nodes, key=str):
        names = {str(x) for x in private.objects(n, FOAF.name)} | {str(x) for x in observed.objects(n, FOAF.name)}
        for role in observed.objects(n, PRIVPKG.contactRole):
            if RELATION_LABEL.search(str(role)):
                leaks.append(f"{short(n)} has the relation role '{role}'")
        if str(observed.value(n, PRIVPKG.contactLayer) or "") == "close":
            leaks.append(f"{short(n)} is in the close layer")
        for rel in observed.subjects(PRIVPKG.relContact, n):
            t = str(observed.value(rel, PRIVPKG.relationshipType) or "")
            if RELATION_LABEL.search(t):
                leaks.append(f"{short(n)} has the relationship type '{t}'")
        for name in names:
            for t in titles:
                if name and name in t and RELATION_LABEL.search(t):
                    leaks.append(f"title '{t[:80]}' names {name} with a relation word")
        # a second public node with the person's name would be an unlabeled duplicate of them
        others = {s for nm in names for s in observed.subjects(FOAF.name, Literal(nm, lang="en")) if s != n}
        leaks += [f"public node {short(o)} has the name of a private contact" for o in others]
    return sorted(set(leaks))


def extract(pdir: Path) -> dict:
    """Structured facts and texts of one persona, read from its persona.nq."""
    ds = Dataset(default_union=True)
    ds.parse(str(pdir / "persona.nq"), format="nquads")
    me = next(s for s in ds.subjects(LLMP.hasFullName, None) if (s, LLMP.hasBirthDate, None) in ds)
    age_node = ds.value(me, LLMP.hasApparentAge)
    home = ds.value(me, LLMP.hasHomeLocation)
    occ = ds.value(me, LLMP.hasOccupation)
    employer = ds.value(me, LLMP.hasAffiliation)
    rs = ds.value(me, LLMP.hasRelationshipEvent)
    texts = {k: _s(ds.value(me, p)) for k, p in TEXT_PREDICATES.items()}
    lists = [str(o) for p in CONSTRAINT_PREDICATES for o in ds.objects(me, p)]
    lists += [str(ds.value(g, RDFS.label)) for p in (LLMP.hasGoal, LLMP.hasNeed) for g in ds.objects(me, p)
              if ds.value(g, RDFS.label) is not None]
    contacts = []
    for c in set(ds.objects(me, SCHEMA.knows)):
        name = ds.value(c, FOAF.name)
        if name is not None:
            contacts.append({"name": str(name), "role": _s(ds.value(c, PRIVPKG.contactRole)) or ""})
    children = [int(str(ds.value(ps, PRIVPKG.childBirthYear))[:4])
                for ps in ds.objects(me, PRIVPKG.hasParentalStatus)
                if ds.value(ps, PRIVPKG.childBirthYear) is not None]
    housing = sorted({str(ds.value(h, SCHEMA.addressLocality)) for h in ds.objects(me, LLMP.hasResidenceEvent)
                      if ds.value(h, SCHEMA.addressLocality) is not None})
    typed_events = {s for t in EVENT_TYPES for s in ds.subjects(RDF.type, t)}
    activity = [d for p in ACTIVITY_DATE_PREDICATES for o in ds.objects(None, p) if (d := _date(o))]
    activity += [d for s in typed_events for o in ds.objects(s, SCHEMA.startDate) if (d := _date(o))]
    all_dates = [(str(p), d) for _, p, o in ds.triples((None, None, None))
                 if isinstance(o, Literal) and o.datatype is not None
                 and str(o.datatype).endswith(("#date", "#dateTime")) and (d := _date(o))]
    gender = ds.value(me, LLMP.hasGender)
    return {
        "dir": str(pdir), "group": pdir.parent.name, "locale": pdir.parent.name.split("_", 1)[0],
        "name": _s(ds.value(me, LLMP.hasFullName)),
        "birth_date": _s(ds.value(me, LLMP.hasBirthDate)),
        "age": int(ds.value(age_node, SCHEMA.value)) if age_node is not None else None,
        "sex": GENDER.get(str(gender).rsplit("/", 1)[-1]) if gender is not None else None,
        "home_city": _s(ds.value(home, SCHEMA.addressLocality)) if home is not None else None,
        "occupation": _s(ds.value(occ, SCHEMA.name)) if occ is not None else None,
        "employer": _s(ds.value(employer, SCHEMA.name)) if employer is not None else None,
        "archetype": _s(ds.value(me, PRIVPKG.archetype)),
        "conditions": sorted(str(ds.value(c, RDFS.label)) for c in ds.objects(me, PRIVPKG.hasCondition)),
        "medications": sorted({str(ds.value(m, RDFS.label)) for m in ds.objects(me, PRIVPKG.hasMedication)
                               if ds.value(m, RDFS.label) is not None}),
        "relationship_status": _s(ds.value(rs, PRIVPKG.relationshipStatusValue)) if rs is not None else None,
        "children_birth_years": sorted(children),
        "tenure": sorted({str(t) for h in ds.objects(me, LLMP.hasResidenceEvent)
                          for t in ds.objects(h, PRIVPKG.housingTenure)})[:1],
        "nationality": _s(ds.value(ds.value(me, LLMP.hasNationality), SCHEMA.name))
        if ds.value(me, LLMP.hasNationality) is not None else None,
        "housing_cities": housing,
        "contacts": contacts,
        "privacy_leaks": private_relation_leaks(ds.graph(NAMED_GRAPHS["observed_pkg"]),
                                                ds.graph(NAMED_GRAPHS["private_truth"])),
        "texts": texts, "list_texts": lists,
        "activity_dates": [min(activity).isoformat(), max(activity).isoformat()] if activity else None,
        "dates_before_birth": sorted({p.rsplit("/", 1)[-1].rsplit("#", 1)[-1] for p, d in all_dates
                                      if ds.value(me, LLMP.hasBirthDate) is not None
                                      and d < _date(ds.value(me, LLMP.hasBirthDate))}),
        "llm_story": _story_trace(pdir),
        "field": next((str(f) for e in ds.objects(me, LLMP.hasEducationTrainingEvent)
                       for f in ds.objects(e, PRIVPKG.degreeField)), None),
        "realism": extract_realism(ds, me),
        "consistency": extract_consistency(ds, me),
        "employer_type": (DEFAULT_GEN_CONFIG.archetypes.get(_s(ds.value(me, PRIVPKG.archetype)), {})
                          .get("employer_type") if ds.value(me, PRIVPKG.archetype) is not None else None),
    }


def _story_trace(pdir: Path) -> dict | None:
    """The writer's story response (fact_check echo) when the story was LLM-written."""
    index = pdir / "llm_trace" / "index.jsonl"
    if not index.exists():
        return None
    rows = [json.loads(x) for x in index.read_text().splitlines() if x.strip()]
    row = next((r for r in rows if r.get("role") == "story" and not r.get("error")), None)
    if row is None:
        return None
    try:
        resp = json.loads((pdir / "llm_trace" / row["file"]).read_text()).get("response") or ""
        start, end = resp.find("{"), resp.rfind("}")
        data = json.loads(resp[start:end + 1]) if start >= 0 else {}
    except (OSError, ValueError):
        data = {}
    return {"fact_check": data.get("fact_check") if isinstance(data, dict) else None}


# ── per-persona checks ─────────────────────────────────────────────────────────

def _cities() -> dict[str, set[str]]:
    out = {}
    for cc in ("AT", "DE", "FR", "GB", "US"):
        lc = get_locale(cc)
        names = set(lc.cities)
        for towns in lc.satellite_towns.values():
            for pool in towns.values():
                names |= {t["name"] for t in pool}
        out[cc] = names
    return out


def _metros() -> dict[tuple[str, str], set[str]]:
    """(locale, satellite town) -> the cities it commutes to: "living in Bordeaux" fits a suburb of it."""
    out = defaultdict(set)
    for cc in ("AT", "DE", "FR", "GB", "US"):
        for city, towns in get_locale(cc).satellite_towns.items():
            for pool in towns.values():
                for t in pool:
                    out[(cc, t["name"])].add(city)
    return dict(out)


def _employers(cc: str) -> set[str]:
    return {e for pool in get_locale(cc).employer_pools.values() for e in pool if e}


def _window():
    gc = DEFAULT_GEN_CONFIG
    start = gc.timeline_anchor
    end = start + datetime.timedelta(days=gc.timeline.get("persona_offset_max_days", 90) + gc.timeline_window)
    return start, end


def _age_on(born: datetime.date, day: datetime.date) -> int:
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


AGE_PATTERNS = (
    re.compile(r"(?P<pre>\b\w+\s+)?\b(?P<n>\d{1,3})[- ]year[- ]old\b(?P<post>\s+\w+)?", re.I),
    re.compile(r"(?P<pre>\b\w+\s+)?\baged (?P<n>\d{1,3})\b(?P<post>)", re.I),
    re.compile(r"(?P<pre>\b\w+\s+)?\b(?P<n>\d{1,3}) years old\b(?P<post>)", re.I),
)
DECADE = re.compile(r"\b(?:is|was|now|still)?\s*in (?:her|his|their) (?P<q>early|mid|mid-|late)?[- ]?(?P<d>[1-9]0)s\b", re.I)
META = re.compile(r"\b(?:observation (?:window|year|period)|fact_check|persona facts|work[- ]category|"
                  r"\w+[- ]style fields|structured data|(?:is|are|was) recorded as|records show|in the records|"
                  r"the dataset|this persona)\b", re.I)
POSSESSIVE = {"her", "his", "their", "my", "a", "whose"}


def stated_ages(text: str) -> list[int]:
    """Current ages the text states for the persona (ages of relatives and past ages are skipped)."""
    return [n for n, year in dated_ages(text) if year is None]


def dated_ages(text: str) -> list[tuple[int, int | None]]:
    """(age, year) the text states for the persona; year is the year named just before the age
    ("diagnosed on 8 November 2016, aged 70") or None for a current age. Ages of relatives and
    undated past ages ("when she was 22") are skipped."""
    out = []
    for pat in AGE_PATTERNS:
        for m in pat.finditer(text):
            pre = (m.group("pre") or "").strip().lower()
            post = (m.group("post") or "").strip().lower()
            if pre in POSSESSIVE - {"a"} or re.fullmatch(RELATIONAL, post or "-"):
                continue
            before = text[:m.start()]
            clause = re.split(r"[.;]", before)[-1][-60:]
            years = re.findall(r"\b(19\d\d|20\d\d)\b", clause)
            if years:
                out.append((int(m.group("n")), int(years[-1])))
            elif re.search(r"\b(when|at|since|until|from)\b[^.]{0,20}$", before[-30:], re.I) and pre != "a":
                continue
            else:
                out.append((int(m.group("n")), None))
    return out


def stated_decades(text: str) -> list[tuple[int, int]]:
    spans = {"early": (0, 4), "mid": (3, 7), "mid-": (3, 7), "late": (6, 9), None: (0, 9)}
    out = []
    for m in DECADE.finditer(text):
        lo, hi = spans[(m.group("q") or None) and m.group("q").lower()]
        d = int(m.group("d"))
        out.append((d + lo, d + hi))
    return out


def _pronouns(text: str) -> tuple[int, int]:
    words = re.findall(r"[a-z]+", text.lower())
    c = Counter(words)
    return c["she"] + c["her"] + c["hers"] + c["herself"], c["he"] + c["him"] + c["his"] + c["himself"]


CONDITION_TERMS = {
    "Migraine": r"migraines?", "Hypertension": r"hypertension|high blood pressure",
    "Anxiety Disorder": r"anxiety disorder|generali[sz]ed anxiety|panic disorder",
    "Type 2 Diabetes Mellitus": r"diabet(?:es|ic)", "Insomnia": r"insomnia",
    "Depressive Disorder": r"depressi(?:on|ve)",
}


def check_persona(p: dict, cities: dict[str, set[str]],
                  metros: dict[tuple[str, str], set[str]] | None = None) -> list[dict]:
    v = []

    def add(kind, detail):
        v.append({"persona": p["dir"], "check": kind, "detail": detail})

    metros = metros or {}
    texts = {k: t for k, t in p["texts"].items() if t}
    full = " ".join(list(texts.values()) + p["list_texts"])
    w_start, w_end = _window()
    born = _date(p["birth_date"]) if p["birth_date"] else None
    tol = THRESHOLDS["age_tolerance_years"]

    # narrative: age
    if born:
        lo, hi = _age_on(born, w_start), _age_on(born, w_end)
        for k, t in texts.items():
            for a, year in dated_ages(t):
                if year is None and not lo - tol <= a <= hi + tol:
                    add("narrative.age", f"{k}: states {a}, age in window {lo}-{hi}")
                elif year is not None and not year - born.year - 1 - tol <= a <= year - born.year + tol:
                    add("narrative.age", f"{k}: states {a} in {year}, born {born.year}")
            for a_lo, a_hi in stated_decades(t):
                if a_hi < lo - tol or a_lo > hi + tol:
                    add("narrative.age", f"{k}: states {a_lo}-{a_hi} (decade), age in window {lo}-{hi}")
    # narrative: pronouns
    she, he = _pronouns(" ".join(texts.values()))
    if p["sex"] == "female" and he > she or p["sex"] == "male" and she > he:
        add("narrative.pronouns", f"{p['sex']} persona, she/her={she}, he/him={he}")
    # narrative: home city (only clauses about the persona; the home's metro city also counts)
    known = cities.get(p["locale"], set())
    metro = {p["home_city"]} | metros.get((p["locale"], p["home_city"]), set())
    own = set((p["name"] or "").split()) | {"She", "He", "Her", "His", "They", "Their"}
    for m in re.finditer(r"\b(?:lives|living|live|based|resides|residing|home|flat|apartment|house|rents)\b"
                         r"[^.;]{0,40}?\bin ([A-ZÀ-Ý][\w'\-]+(?: [A-ZÀ-Ý\w'\-]+){0,3})", full):
        named = next((c for c in sorted(known, key=len, reverse=True) if m.group(1).startswith(c)), None)
        if not named or named in metro:
            continue
        clause = re.split(r"[.;,]|\bwhile\b|\band\b|\bwhere\b", full[:m.start()])[-1]
        if re.search(rf"\b(?:{RELATIONAL})\b", clause, re.I) or set(re.findall(r"\b[A-Z][\w\-]+", clause)) - own:
            continue
        add("narrative.home", f"'{m.group(0)}' names {named}, home city is {p['home_city']}")
    # narrative: work
    if p["archetype"] == "retiree" or not p["employer"]:
        work_re = (r"\b(?:currently works|works full[- ]time|is employed|employed (?:at|by)|works as an? |"
                   r"works at|works for)\b")
        if p["archetype"] in ("freelancer", "tradesperson", "entrepreneur"):
            work_re = r"\b(?:is employed|employed (?:at|by))\b"
        if p["archetype"] == "student":
            work_re = r"\b(?:works full[- ]time|is employed full[- ]time)\b"
        for m in re.finditer(work_re, full, re.I):
            add("narrative.work", f"{p['archetype']} without employer: '{full[max(0, m.start() - 30):m.end() + 30]}'")
    for m in re.finditer(r"\b(?:works|working|employed) (?:at|for|by) ([A-Z][^,.;]{2,60})", full):
        named = next((e for e in _employers(p["locale"]) if m.group(1).startswith(e)), None)
        if named and named != p["employer"]:
            add("narrative.work", f"text names employer {named}, recorded employer {p['employer']}")
    # narrative: household
    status = p["relationship_status"]
    partner_words = re.findall(r"\b(?:her|his|their) (husband|wife|spouse|partner|boyfriend|girlfriend|fianc[ée]e?)\b",
                               full, re.I)
    if partner_words and status not in PARTNER_STATUSES:
        prior = re.findall(r"\b(?:late|former|ex-|ex|deceased) (?:husband|wife|spouse|partner)\b", full, re.I)
        if len(prior) < len(partner_words) or status in ("single", None):
            add("narrative.household", f"mentions {sorted(set(w.lower() for w in partner_words))}, status {status}")
    if status in PARTNER_STATUSES and re.search(r"\blives alone\b", full, re.I):
        add("narrative.household", f"'lives alone' with status {status}")
    kid_words = re.findall(r"\b(?:her|his|their) (son|daughter|sons|daughters|children|kids|child|"
                           r"grandchildren|grandchild|granddaughter|grandson)\b", full, re.I)
    if kid_words and not p["children_birth_years"]:
        add("narrative.household", f"mentions {sorted(set(w.lower() for w in kid_words))}, no recorded child")
    # narrative: meta language (text that talks about the data instead of the person)
    for m in META.finditer(full):
        add("narrative.meta", f"'{full[max(0, m.start() - 40):m.end() + 20]}'")
    # narrative: relation the text states for a contact vs the contact's role
    family = {"parent", "sibling", "child", "spouse", "partner", "cousin"}
    roles_by_name = defaultdict(set)
    for c in p["contacts"]:
        roles_by_name[c["name"]].add(relation_role(c["role"]) or c["role"])
    for name, said in stated_relations(full, list(roles_by_name)).items():
        conflict = {r for r in roles_by_name[name] & family
                    if r != said and not (said == "partner" and r == "spouse")}
        if conflict:
            add("narrative.contact_role", f"text calls {name} '{said}', contact roles {sorted(roles_by_name[name])}")
    # narrative: health
    for label, pat in CONDITION_TERMS.items():
        # a diagnosis, not a symptom: "diagnosed with X", "her X", "X diagnosis", "lives with X", ...
        diag = (rf"(?:diagnos\w*|treated for|treatment for|suffers from|lives with|living with|history of|"
                rf"manag\w* (?:her|his|their)|(?:her|his|their))\s+(?:\w+\s+){{0,3}}(?:{pat})\b"
                rf"|\b(?:{pat})\s+(?:diagnosis|medication|flare)")
        if re.search(diag, full, re.I) and label not in p["conditions"]:
            add("narrative.health", f"mentions {label}, not a recorded condition ({p['conditions']})")
    for rx in {c["rx_label"].split()[0] for c in DEFAULT_GEN_CONFIG.health["conditions"].values()}:
        if re.search(rf"\b{rx}\b", full, re.I) and not any(m.startswith(rx) for m in p["medications"]):
            add("narrative.health", f"mentions medication {rx}, not recorded")
    # narrative: years
    if born:
        for k, t in texts.items():
            for y in map(int, re.findall(r"\b(19\d\d|20\d\d)\b", t)):
                if y < born.year or y > w_end.year:
                    add("narrative.years", f"{k}: year {y} outside {born.year}..{w_end.year}")
    # narrative: writer echo
    echo = (p["llm_story"] or {}).get("fact_check")
    if p["llm_story"] is not None and echo is not None and born:
        if not isinstance(echo.get("age"), int) or not _age_on(born, w_start) - tol <= echo["age"] <= _age_on(born, w_end) + tol:
            add("narrative.echo", f"fact_check.age {echo.get('age')!r}, birth {p['birth_date']}")
        if str(echo.get("sex", "")).lower() != (p["sex"] or ""):
            add("narrative.echo", f"fact_check.sex {echo.get('sex')!r}, graph {p['sex']}")
        if str(echo.get("home_city", "")).casefold() != (p["home_city"] or "").casefold():
            add("narrative.echo", f"fact_check.home_city {echo.get('home_city')!r}, graph {p['home_city']}")

    # temporal
    slack = datetime.timedelta(days=THRESHOLDS["window_slack_days"])
    if p["activity_dates"]:
        first, last = (datetime.date.fromisoformat(x) for x in p["activity_dates"])
        if first < w_start or last > w_end + slack:
            add("temporal.window", f"activity {first}..{last} outside {w_start}..{w_end + slack}")
    if p["dates_before_birth"]:
        add("temporal.before_birth", f"dated facts before birth: {p['dates_before_birth']}")
    rng = DEFAULT_GEN_CONFIG.age_ranges.get(p["archetype"])
    if rng and p["age"] is not None and not rng[0] <= p["age"] <= rng[1]:
        add("temporal.archetype_age", f"age {p['age']} outside {rng} for {p['archetype']}")
    if p["archetype"] == "retiree" and p["employer"]:
        add("temporal.retired_employed", f"retiree with employer {p['employer']}")
    # privacy
    for leak in p.get("privacy_leaks", []):
        add("privacy.private_relation", leak)
    # contacts: one node per person, no honorifics outside professional roles
    per_name = Counter(c["name"] for c in p["contacts"])
    for name, n in sorted(per_name.items()):
        if n > 1:
            add("contacts.one_node_per_name", f"{name} has {n} contact nodes")
    for c in p["contacts"]:
        if has_title(c["name"]) and not any(w in c["role"].lower() for w in TITLED_ROLES):
            add("contacts.titles", f"{c['name']} ({c['role']}) carries a title")
    # structure
    roles = Counter(c["role"] for c in p["contacts"])
    # one person can have several contact nodes (writer contact, close layer, private relationship)
    partners = len({c["name"] for c in p["contacts"] if c["role"] in ("spouse", "partner")})
    if partners > 1 or (partners and status not in PARTNER_STATUSES):
        add("structure.partner", f"{partners} spouse/partner contacts, status {status}")
    family = {"parent", "sibling", "child", "spouse", "partner", "cousin"}
    by_name = defaultdict(set)
    for c in p["contacts"]:
        by_name[c["name"]].add(relation_role(c["role"]) or c["role"])
    for name, rs in by_name.items():
        fam = rs & family
        if len(fam - {"partner"} if fam >= {"spouse", "partner"} else fam) > 1 or (fam and "friend" in rs):
            add("structure.contact_roles", f"{name} has conflicting roles {sorted(rs)}")
    if p["housing_cities"] and p["home_city"] not in p["housing_cities"]:
        add("structure.housing", f"housing phase in {p['housing_cities']}, home location {p['home_city']}")
    check_realism(p, add)
    check_consistency(p, add)
    if roles["child"] > len(p["children_birth_years"]):
        add("structure.children", f"{roles['child']} child contacts, {len(p['children_birth_years'])} recorded children")
    if born:
        lo_p, hi_p = THRESHOLDS["parent_age_at_child_birth"]
        for y in p["children_birth_years"]:
            if not lo_p <= y - born.year <= hi_p:
                add("structure.children", f"child born {y}, parent born {born.year}")
    return v


# ── collection checks ─────────────────────────────────────────────────────────

def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def _shingles(sentence: str, k: int) -> frozenset:
    w = re.findall(r"[a-z0-9']+", sentence.lower())
    return frozenset(tuple(w[i:i + k]) for i in range(len(w) - k + 1))


def near_duplicates(personas: list[dict]) -> list[dict]:
    """Sentence pairs of different personas whose shingle Jaccard reaches the threshold."""
    k, thr, mn = THRESHOLDS["shingle_size"], THRESHOLDS["near_duplicate_jaccard"], THRESHOLDS["min_sentence_words"]
    items = []
    for i, p in enumerate(personas):
        for t in p["texts"].values():
            for s in _sentences(t or ""):
                if len(s.split()) >= mn:
                    sh = _shingles(s, k)
                    if sh:
                        items.append((i, s, sh))
    index = defaultdict(set)
    for n, (_, _, sh) in enumerate(items):
        for g in sh:
            index[g].add(n)
    pairs, seen = [], set()
    for n, (i, s, sh) in enumerate(items):
        cand = set().union(*(index[g] for g in sh)) - {n}
        for m in cand:
            j, s2, sh2 = items[m]
            if j == i or (min(n, m), max(n, m)) in seen:
                continue
            seen.add((min(n, m), max(n, m)))
            jac = len(sh & sh2) / len(sh | sh2)
            if jac >= thr:
                pairs.append({"a": personas[i]["dir"], "b": personas[j]["dir"], "jaccard": round(jac, 2),
                              "sentence_a": s, "sentence_b": s2})
    return pairs


_STOP = set("a an the and or of to in on at for with by from his her their he she they is are was were be "
             "been has have had it its as that this into than then when while who which what about over "
             "after before more most less some any each every one two not no but also so very just".split())


def _texts(p: dict) -> str:
    return " ".join([t for t in p["texts"].values() if t] + p["list_texts"])


def stock_phrases(personas: list[dict]) -> list[tuple[str, int]]:
    """5-word phrases (at least two content words) that recur in many LLM personas: at least
    max(3, THRESHOLDS["stock_phrase_share"] x personas). Names of the personas do not count."""
    if len(personas) < 3:
        return []
    k = THRESHOLDS["shingle_size"]
    need = max(3, round(THRESHOLDS["stock_phrase_share"] * len(personas)))
    owners = defaultdict(set)
    for i, p in enumerate(personas):
        w = re.findall(r"[a-z']+", _texts(p).lower())
        for j in range(len(w) - k + 1):
            g = tuple(w[j:j + k])
            if sum(1 for x in g if x not in _STOP and len(x) > 3) >= 2:
                owners[" ".join(g)].add(i)
    hits = sorted(((g, len(o)) for g, o in owners.items() if len(o) >= need), key=lambda x: (-x[1], x[0]))
    # one report per run of overlapping phrases
    out = []
    for g, n in hits:
        if not any(len(set(g.split()) & set(h.split())) >= k - 1 for h, _ in out):
            out.append((g, n))
    return out


#: Stock wording that recurs across LLM stories (medical clichés and the 28c3 review's C20 phrases);
#: a pattern in at least max(3, a third of the LLM personas) is a violation.
STOCK_PATTERNS = {
    "repeated high readings": r"(?i)repeated(?: high| elevated)?(?: blood[- ]pressure)? readings",
    "routine check": r"(?i)routine (?:check|checks|check-up|testing|screening|test)",
    "led to the diagnosis": r"(?i)led to (?:his|her|their|the|a) (?:\w+ ){0,3}diagnosis",
    "diagnosed on/at age": r"(?i)diagnosed (?:on|in) [A-Z]?\w* ?\d{1,2},? \d{4}|at (?:the )?age (?:of )?\d\d",
    "is now in remission": r"(?i)(?:is|are) now in remission",
    "part of the routine": r"(?i)part of (?:his|her|their) (?:established |daily |medication )?routine",
    "trip itinerary": r"(?i)(?:trips|travels?) (?:were|was|included|took (?:him|her|them)) to [A-Z]",
    "trusted": r"(?i)\btrusted\b",
    "is both a ... and": r"(?i)\bis both an? \w+",
    "km each way": r"(?i)\d+ ?km each way",
    "device brand": r"(?i)\b(?:garmin|fitbit|apple watch|withings|polar|galaxy watch|oura)\b",
}


def stock_patterns(personas: list[dict]) -> list[tuple[str, int]]:
    """STOCK_PATTERNS used by at least max(3, a third of) the LLM personas."""
    if len(personas) < 3:
        return []
    need = max(3, round(len(personas) / 3))
    counts = {k: sum(1 for p in personas if re.search(rx, _texts(p))) for k, rx in STOCK_PATTERNS.items()}
    return sorted(((k, n) for k, n in counts.items() if n >= need), key=lambda x: -x[1])


def shared_hobbies(personas: list[dict]) -> list[tuple[str, int]]:
    """Hobbies of the interest pool (and stock ones) named by more than max(3, 25 %) of the LLM personas."""
    if len(personas) < 3:
        return []
    pool = {h for b in DEFAULT_GEN_CONFIG.realism.get("interest_pool", []) for h in b["interests"]}
    pool |= {"chess", "photography", "park walks"}
    limit = max(3, round(0.25 * len(personas)))
    counts = Counter()
    for p in personas:
        text = _texts(p).lower()
        counts.update({h for h in pool if re.search(rf"\b{re.escape(h.lower())}\b", text)})
    return sorted(((h, n) for h, n in counts.items() if n > limit), key=lambda x: -x[1])


def diversity(personas: list[dict]) -> tuple[dict, list[dict]]:
    v, metrics = [], {}
    n = len(personas)
    names = Counter(p["name"] for p in personas)
    dups = {k: c for k, c in names.items() if c > 1}
    metrics["names"] = {"personas": n, "distinct": len(names), "duplicates": dups}
    if sum(c - 1 for c in dups.values()) > THRESHOLDS["max_duplicate_names"]:
        v.append({"check": "diversity.names", "detail": f"{len(names)} distinct names for {n} personas: {dups}"})
    by_loc = defaultdict(list)
    for p in personas:
        by_loc[p["locale"]].append(p)
    metrics["home_cities"] = {}
    for loc, ps in sorted(by_loc.items()):
        cities = Counter(p["home_city"] for p in ps)
        top_city, top = cities.most_common(1)[0]
        metrics["home_cities"][loc] = {"personas": len(ps), "distinct": len(cities), "top": [top_city, top]}
        if len(ps) >= 4 and (top / len(ps) > THRESHOLDS["max_home_city_share"]
                             or len(cities) / len(ps) < THRESHOLDS["min_distinct_home_city_ratio"]):
            v.append({"check": "diversity.home_city",
                      "detail": f"{loc}: {len(cities)} distinct of {len(ps)}, {top_city} x{top}"})
    births = Counter(p["birth_date"] for p in personas)
    metrics["birth_dates"] = {"distinct": len(births), "duplicates": {k: c for k, c in births.items() if c > 1}}
    if n and len(births) / n < THRESHOLDS["min_distinct_birthdate_ratio"]:
        v.append({"check": "diversity.birth_dates", "detail": f"{len(births)} distinct of {n}"})
    employers = defaultdict(Counter)
    for p in personas:
        if p["employer"]:
            employers[p["locale"]][p["employer"]] += 1
    metrics["employers"] = {loc: {"employed": sum(c.values()), "distinct": len(c), "top": c.most_common(1)[0]}
                            for loc, c in sorted(employers.items())}
    owners = defaultdict(set)
    for i, p in enumerate(personas):
        for c in p["contacts"]:
            if len(c["name"].split()) >= 2:
                owners[c["name"]].add(i)
        owners[p["name"]].add(i)
    shared = {k: len(o) for k, o in owners.items() if len(o) > 1}
    ratio = len(shared) / max(1, len(owners))
    metrics["contact_names"] = {"distinct": len(owners), "shared_across_personas": len(shared),
                                "ratio": round(ratio, 4), "examples": dict(sorted(shared.items())[:10])}
    if ratio > THRESHOLDS["max_contact_collision_ratio"]:
        v.append({"check": "diversity.contact_names", "detail": f"{len(shared)} contact names shared ({ratio:.2%})"})
    by_locale_writer = defaultdict(lambda: defaultdict(set))
    for i, p in enumerate(personas):
        for c in (p.get("consistency") or {}).get("contacts", []):
            if "_contact_narrative_" in c["iri"] and len(c["name"].split()) >= 2:
                by_locale_writer[p["locale"]][c["name"]].add(i)
    for loc, names_ in sorted(by_locale_writer.items()):
        for name, owners_ in sorted(names_.items()):
            if len(owners_) > 1:
                v.append({"check": "diversity.contact_names",
                          "detail": f"{loc}: writer contact '{name}' in {len(owners_)} personas"})
    llm = [p for p in personas if p["llm_story"] is not None]
    phrases, hobbies = stock_phrases(llm), shared_hobbies(llm)
    metrics["stock_phrases"] = phrases[:20]
    metrics["shared_hobbies"] = hobbies
    for g, k in phrases:
        v.append({"check": "diversity.phrases", "detail": f"'{g}' in {k} of {len(llm)} LLM personas"})
    for h, k in hobbies:
        v.append({"check": "diversity.hobbies", "detail": f"hobby '{h}' in {k} of {len(llm)} LLM personas"})
    nights = Counter()
    for p in personas:
        for t in (p.get("realism") or {}).get("trips", []):
            if t["start"] and t["end"] and t["purpose"] != "medical":
                nights[(datetime.date.fromisoformat(t["end"][:10]) - datetime.date.fromisoformat(t["start"][:10])).days] += 1
    metrics["trip_nights"] = dict(sorted(nights.items()))
    if sum(nights.values()) >= 10 and nights.most_common(1)[0][1] / sum(nights.values()) > THRESHOLDS["max_trip_length_share"]:
        length, k = nights.most_common(1)[0]
        v.append({"check": "diversity.trip_length", "detail": f"{k} of {sum(nights.values())} trips last {length} days"})
    stock = stock_patterns(llm)
    metrics["stock_patterns"] = stock
    for g, k in stock:
        v.append({"check": "diversity.medical_phrases" if g not in ("trusted", "is both a ... and", "km each way",
                                                                    "device brand", "trip itinerary")
                  else "diversity.phrases", "detail": f"stock wording '{g}' in {k} of {len(llm)} LLM personas"})
    pairs = near_duplicates(llm)
    metrics["near_duplicate_sentences"] = {"llm_personas": len(llm), "pairs": len(pairs), "examples": pairs[:5]}
    if len(pairs) > THRESHOLDS["max_near_duplicate_pairs"]:
        v.append({"check": "diversity.near_duplicate_text", "detail": f"{len(pairs)} near-duplicate sentence pairs"})
    ages = defaultdict(list)
    sexes = defaultdict(Counter)
    for p in personas:
        ages[p["archetype"]].append(p["age"])
        sexes[p["archetype"]][p["sex"]] += 1
        sexes[f"locale:{p['locale']}"][p["sex"]] += 1
    metrics["age_by_archetype"] = {a: sorted(x) for a, x in sorted(ages.items())}
    metrics["sex_balance"] = {k: dict(c) for k, c in sorted(sexes.items())}
    status = defaultdict(Counter)
    for p in personas:
        status[p["archetype"]][p["relationship_status"]] += 1
    metrics["relationship_status_by_archetype"] = {a: dict(c) for a, c in sorted(status.items())}
    for name, key in (("tenure_by_archetype", lambda p: (p.get("tenure") or [None])[0]),
                      ("children_by_archetype", lambda p: len(p["children_birth_years"])),
                      ("nationality_by_archetype", lambda p: p.get("nationality"))):
        d = defaultdict(Counter)
        for p in personas:
            d[p["archetype"]][key(p)] += 1
        metrics[name] = {a: dict(c) for a, c in sorted(d.items())}
    min_n, max_share = THRESHOLDS["min_group_for_attribute_checks"], THRESHOLDS["max_single_value_share"]
    groups = [("sex", f"archetype {k}", c) for k, c in sexes.items() if not k.startswith("locale:")]
    groups += [("sex", k, c) for k, c in sexes.items() if k.startswith("locale:")]
    groups += [("relationship_status", f"archetype {a}", c) for a, c in status.items()]
    for attr, label, c in groups:
        total = sum(c.values())
        value, top = c.most_common(1)[0]
        if total >= min_n and top / total > max_share:
            v.append({"check": f"diversity.{attr}",
                      "detail": f"{label}: all {total} personas have {attr} {value}"})
    return metrics, v


# ── driver ────────────────────────────────────────────────────────────────────

def audit(collection: Path, jobs: int = 4) -> dict:
    dirs = [d for _, _, d in persona_dirs(collection)]
    with ProcessPoolExecutor(max_workers=max(1, jobs)) as pool:
        personas = list(pool.map(extract, dirs))
    cities, metros = _cities(), _metros()
    violations = [x for p in personas for x in check_persona(p, cities, metros)]
    metrics, div = diversity(personas)
    violations += div
    counts = Counter(x["check"] for x in violations)
    return {"collection": str(collection), "personas": len(personas),
            "llm_written": sum(1 for p in personas if p["llm_story"] is not None),
            "thresholds": THRESHOLDS, "violation_counts": dict(sorted(counts.items())),
            "personas_with_narrative_violations": len({x["persona"] for x in violations
                                                       if x["check"].startswith("narrative.")}),
            "violations": violations, "metrics": metrics}


def summary(r: dict) -> str:
    m = r["metrics"]
    lines = [f"Coherence audit: {r['collection']}",
             f"personas {r['personas']} (LLM-written {r['llm_written']}), violations {len(r['violations'])}"]
    lines += [f"  {k}: {c}" for k, c in r["violation_counts"].items()]
    lines.append(f"names: {m['names']['distinct']} distinct of {m['names']['personas']}")
    lines.append("home cities per locale: " + ", ".join(
        f"{loc} {h['distinct']}/{h['personas']} (top {h['top'][0]} x{h['top'][1]})" for loc, h in m["home_cities"].items()))
    lines.append(f"birth dates: {m['birth_dates']['distinct']} distinct")
    lines.append("employers per locale: " + ", ".join(
        f"{loc} {e['distinct']}/{e['employed']}" for loc, e in m["employers"].items()))
    c = m["contact_names"]
    lines.append(f"contact names: {c['distinct']} distinct, {c['shared_across_personas']} shared ({c['ratio']:.2%})")
    lines.append("sex per archetype: " + ", ".join(
        f"{k} {c.get('female', 0)}F/{c.get('male', 0)}M" for k, c in m["sex_balance"].items()
        if not k.startswith("locale:")))
    lines.append("sex per locale: " + ", ".join(
        f"{k[7:]} {c.get('female', 0)}F/{c.get('male', 0)}M" for k, c in m["sex_balance"].items()
        if k.startswith("locale:")))
    for key, label in (("relationship_status_by_archetype", "relationship status"),
                       ("tenure_by_archetype", "housing tenure"), ("children_by_archetype", "children")):
        lines.append(f"{label} per archetype: " + "; ".join(
            f"{a} " + "/".join(f"{k}:{n}" for k, n in sorted(c.items(), key=lambda kv: str(kv[0])))
            for a, c in m[key].items()))
    lines.append(f"near-duplicate sentence pairs (LLM texts): {m['near_duplicate_sentences']['pairs']}")
    lines.append("violations:")
    lines += [f"  [{x['check']}] {Path(x.get('persona', '')).parent.name}/{Path(x.get('persona', '')).name} "
              f"{x['detail']}" if x.get("persona") else f"  [{x['check']}] {x['detail']}" for x in r["violations"]]
    return "\n".join(lines) + "\n"


def write(r: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "coherence_audit.json").write_text(json.dumps(r, indent=2, ensure_ascii=False, default=str))
    (out / "coherence_audit.txt").write_text(summary(r))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("collection", type=Path)
    ap.add_argument("--out", type=Path, default=None, help="output dir (default: the collection dir)")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    r = audit(a.collection, a.jobs)
    write(r, a.out or a.collection)
    sys.stdout.write(summary(r).split("violations:\n")[0])
    return 1 if r["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
