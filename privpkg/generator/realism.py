"""Shared realism rules: used by the generators and checked by the coherence audit.

The parameters are in ``generation.yaml`` under ``realism`` (and ``utility_providers`` in the
locale files); this module turns them into decisions.
"""
from __future__ import annotations

import datetime
import functools
import random
import re
from pathlib import Path
from typing import Iterable

import yaml


def email_subject_allowed(subject: str, facts: dict, cfg: dict) -> bool:
    """False when ``subject`` matches a rule whose condition the persona does not meet.

    ``facts``: employee (bool), age (int), owner (bool, owns the home), locale (country code).
    """
    checks = {"employee": lambda: facts.get("employee", False),
              "min_age_40": lambda: (facts.get("age") or 0) >= 40,
              "owner": lambda: facts.get("owner", False),
              "locale_us": lambda: facts.get("locale") == "US"}
    for rule in cfg.get("email_subject_rules", []):
        if re.search(rule["pattern"], subject) and not checks[rule["requires"]]():
            return False
    return True


def subject_denied(subject: str, archetype: str, cfg: dict) -> bool:
    return any(re.search(p, subject, re.I) for p in cfg.get("text_denylist", {}).get(archetype, []))


def gig_service(employer: str, cfg: dict) -> str | None:
    """The service of a gig platform (food, parcel, ride) from its name; the longest match wins
    ("Uber Eats" is food, not ride)."""
    best, best_len = None, 0
    for service, names in cfg.get("gig_platforms", {}).items():
        for n in names:
            if n.lower() in (employer or "").lower() and len(n) > best_len:
                best, best_len = service, len(n)
    return best


def gig_title_fits(title: str, employer: str, cfg: dict) -> bool:
    service = gig_service(employer, cfg)
    if service is None:
        return True
    return any(k in (title or "").lower() for k in cfg.get("gig_titles", {}).get(service, []))


def gig_titles_for(employer: str, titles: list[str], cfg: dict) -> list[str]:
    """The job titles that fit the platform (all titles when none fits)."""
    fit = [t for t in titles if gig_title_fits(t, employer, cfg)]
    return fit or list(titles)


def merchant_cap(name: str, category: str, mean_amount: float, recurring: bool,
                 base_amounts: dict, cfg: dict, income_tier: str | None = None) -> int:
    """Purchases per year above which a merchant is implausible."""
    caps = [cfg.get("merchant_caps_per_year", {}).get(category, cfg.get("default_merchant_cap", 40))]
    for rule in cfg.get("merchant_keyword_caps", []):
        if re.search(rule["pattern"], name):
            caps.append(rule["cap"])
    if is_monthly(category, mean_amount, recurring, cfg, name):
        caps.append(cfg.get("recurring_merchant_cap", 13))
    base = (base_amounts.get(category) or {}).get("base")
    if (category in ("dining", "restaurant") and base and income_tier in cfg.get("splurge_tiers", [])
            and mean_amount >= cfg.get("splurge_amount_factor", 3.0) * base):
        caps.append(cfg.get("splurge_cap", 6))
    return min(caps)


def is_monthly(category: str, amount: float, recurring: bool, cfg: dict, name: str = "") -> bool:
    """A merchant charged once a month (subscription, membership, transport pass). A transport merchant
    named like a pass ("Semesterticket", "Transit Pass") at the pass amount is one even when the pool
    does not mark it recurring."""
    is_pass = (category == "transport" and amount >= cfg.get("monthly_pass_min_amount", 20)
               and bool(re.search(cfg.get("pass_pattern", r"(?i)pass|ticket|abo|card"), name)))
    if is_pass:
        return True
    if not recurring:
        return False
    if category in cfg.get("monthly_categories", []):
        return True
    return category == "transport" and amount >= cfg.get("monthly_pass_min_amount", 20)


def utility_provider(locale_config, home_city: str, category: str, tenure: str | None = None) -> str | None:
    """Payee of a utility (electricity, water, internet) or of the rent for ``tenure`` in ``home_city``.

    City overrides come first, then the commuter town's metro city (for the categories listed in
    ``satellite_inherits``), then the locale default; ``{city}`` in a name is the home city.
    """
    providers = locale_config.utility_providers or {}
    if category == "rent":
        payees = providers.get("rent_payees", {})
        name = payees.get(tenure or "rental") or payees.get("rental") or providers.get("rent")
        return name.format(city=home_city) if name else None
    by_city = providers.get("by_city", {})
    entry = by_city.get(home_city)
    if entry is None:
        for metro, towns in (locale_config.satellite_towns or {}).items():
            if any(t["name"] == home_city for pool in towns.values() for t in pool):
                inherited = providers.get("satellite_inherits", [])
                entry = {k: v for k, v in by_city.get(metro, {}).items() if k in inherited}
                break
    name = (entry or {}).get(category) or providers.get(category)
    return name.format(city=home_city) if name else None


_FEMININE = ((re.compile(r"(\w*?)teur/rice\b"), r"\1trice"), (re.compile(r"(\w*?)eur/se\b"), r"\1euse"), (re.compile(r"(\w*?)ier/ère\b"), r"\1ière"),
             (re.compile(r"(\w*?)e/in\b"), r"\1in"), (re.compile(r"(\w+)/in\b"), r"\1in"),
             (re.compile(r"(\w+)\(e\)"), r"\1e"))
_MASCULINE = ((re.compile(r"/(se|ère|in|rice)\b"), ""), (re.compile(r"\(e\)"), ""))


def gendered_title(title: str, sex: str) -> str:
    """Resolve gender-neutral spellings of a job title for ``sex``: an explicit pair
    ("Électricien|Électricienne", masculine first) or a short form ("Rentner/in", "Étudiant(e)")."""
    if "|" in title:
        masc, fem = title.split("|", 1)
        return fem if sex == "female" else masc
    rules = _FEMININE if sex == "female" else _MASCULINE
    for pat, rep in rules:
        title = pat.sub(rep, title)
    return title


def business_name(locale_config, archetype: str, name: str, occupation: str, rng) -> str:
    """The trading name of a self-employed persona's own business (locale
    ``self_employed_business_names``: templates per archetype with {first}, {last}, {occupation}, {trade})."""
    cfg = getattr(locale_config, "self_employed_business_names", None) or {}
    templates = cfg.get(archetype) or cfg.get("default") or ["{first} {last} – {occupation}"]
    parts = name.split()
    trade = next((v for k, v in (cfg.get("trades") or {}).items() if k.lower() in occupation.lower()),
                 cfg.get("trade_default", "Services"))
    return rng.choice(templates).format(first=parts[0], last=parts[-1], occupation=occupation, trade=trade)


#: Locales that write the house number before the street name ("13 Beaufront Gardens", "10 rue Rebatel").
_NUMBER_FIRST = frozenset({"GB", "US", "FR"})


def street_line(country_code: str, street: str, number: str) -> str:
    """Street and house number in the locale's order."""
    return f"{number} {street}" if country_code in _NUMBER_FIRST else f"{street} {number}"


def carrier_fits(carrier: str, mode: str, home_cc: str, dest_cc: str, other_continent: bool, cfg: dict,
                 origin: "Iterable[str] | None" = None, dest_city: str | None = None,
                 distance_km: float | None = None) -> bool:
    """Whether ``carrier`` serves a trip of ``mode`` from ``home_cc`` to ``dest_cc``.

    ``origin`` (the cities the trip can start from: the home city and its metro city), ``dest_city``
    and ``distance_km`` also check the carrier's network; a check whose input is missing is skipped.
    """
    routes = cfg.get("carrier_routes", {})
    abroad = home_cc != dest_cc
    if mode == "train":
        if carrier in routes.get("channel_rail", []):
            if not ("GB" in (home_cc, dest_cc) and abroad):
                return False
        elif carrier in routes.get("cross_border_rail", []):
            if not abroad:
                return False
        elif carrier in routes.get("domestic_rail", []):
            if abroad:
                return False
    if mode == "flight":
        if carrier in routes.get("short_haul_air", []) and other_continent:
            return False
        if carrier in routes.get("long_haul_air", []) and not other_continent:
            return False
    net = cfg.get("carrier_networks", {}).get(carrier)
    if not net:
        return True
    if net.get("cities") and origin is not None and dest_city is not None:
        cities = set(net["cities"])
        if dest_city not in cities or not cities & set(origin):
            return False
    if net.get("max_km") and distance_km is not None and distance_km > net["max_km"]:
        return False
    if not abroad and home_cc in net.get("no_domestic_in", []):
        return False
    if net.get("dest_countries") and dest_cc not in net["dest_countries"]:
        return False
    return True


def metro_cities(lc, city: str) -> set[str]:
    """``city`` and, for a commuter town, the city it belongs to."""
    return {city} | {c for c, towns in lc.satellite_towns.items()
                     for pool in towns.values() for t in pool if t["name"] == city}


def employer_city_problem(lc, employer: str | None, home_city: str, cfg: dict) -> str | None:
    """Why ``employer`` cannot be the workplace of a person living in ``home_city`` (None if it can).

    A pinned employer needs the home city or the city its commuter town belongs to among its cities;
    an employer of a city-bound type (university, hospital, ...) must be pinned at all.
    """
    if not employer:
        return None
    pins = lc.employer_cities.get(employer)
    if pins is not None:
        if not metro_cities(lc, home_city) & set(pins):
            return f"{employer} is in {sorted(pins)}, home {home_city}"
        return None
    bound = set(cfg.get("city_bound_employer_types", []))
    kinds = {k for k, pool in lc.employer_pools.items() if employer in pool}
    if kinds & bound and employer not in cfg.get("nationwide_employers", []):
        return f"{employer} ({sorted(kinds & bound)[0]}) has no city"
    return None


# ── car ────────────────────────────────────────────────────────────────────────

def drives(persona) -> bool:
    """Whether the persona has a car to drive (``realism.car_owner_share`` and the rules next to it)."""
    cfg = persona.generation_config.realism
    if persona.commute_mode == "car" or persona.archetype in cfg.get("driver_archetypes", []):
        return True
    if persona.archetype in cfg.get("no_commute_archetypes", []):
        return bool(re.search(cfg["driving_title_pattern"], persona.job_title or ""))
    if persona.commute_mode not in (None, "", "none"):
        return False        # a transit, bicycle or walking commuter has no car
    share = cfg.get("car_owner_share", {}).get(persona.country_code, 0.8)
    return random.Random(f"car:{persona.seed}").random() < share


def is_car_expense(category: str, merchant: str, cfg: dict) -> bool:
    """A purchase only a car owner makes: fuel, a car wash, a fuel station paid as transport."""
    if category in cfg.get("car_categories", []):
        return True
    fuel = cfg.get("payment_visits", {}).get("in_person_merchants", {}).get("transport")
    return category == "transport" and bool(fuel and re.search(fuel, merchant or ""))


# ── writer meetings ────────────────────────────────────────────────────────────

def meeting_cap(title: str, cfg: dict) -> int | None:
    """Occurrences per year of one ad-hoc meeting title (``realism.meeting_caps``); None = no cap."""
    mc = cfg["meeting_caps"]
    if re.search(mc["medical"], title) and not re.search(mc["medical_work_context"], title):
        return 0
    if re.search(mc["recurring"], title):
        return None
    cap = next((k["cap"] for k in mc["kinds"] if re.search(k["pattern"], title)), mc["default_cap"])
    if re.search(mc["named_pattern"], title):
        cap = min(cap, mc["named_cap"])
    return cap


def meeting_slots(pool: list[dict], n: int, cfg: dict, years: float) -> list[dict | None]:
    """The pool meeting of each of ``n`` slots: round robin over the pool, a title skipped once its
    yearly cap (scaled to ``years``) is used; a slot no title can take stays empty (None)."""
    caps = []
    for m in pool:
        c = meeting_cap(m["title"], cfg)
        caps.append(None if c is None else (0 if c == 0 else max(1, round(c * years))))
    used = [0] * len(pool)
    out: list[dict | None] = []
    k = 0
    for _ in range(n):
        pick = None
        for j in range(len(pool)):
            idx = (k + j) % len(pool)
            if caps[idx] is None or used[idx] < caps[idx]:
                pick = idx
                break
        if pick is None:
            out.append(None)
            continue
        used[pick] += 1
        out.append(pool[pick])
        k = pick + 1
    return out


# ── merchant names ─────────────────────────────────────────────────────────────

_MERCHANT_NAMES = Path(__file__).resolve().parent.parent / "config" / "merchant_names.yaml"


@functools.lru_cache(maxsize=1)
def _merchant_names() -> dict:
    return yaml.safe_load(_MERCHANT_NAMES.read_text(encoding="utf-8"))


def generic_merchant_labels() -> frozenset[str]:
    """The placeholder labels of the spending pools (case-folded): "Restaurant", "Cinema", ...,
    and the names that stand for no merchant."""
    d = _merchant_names()
    labels = {k for names in d["names"].values() for k in names} | set(d["aliases"]) | set(d["placeholders"])
    return frozenset(x.casefold() for x in labels)


def is_generic_merchant(name: str | None) -> bool:
    return (name or "").strip().casefold() in generic_merchant_labels()


def named_merchant(label: str, country_code: str, seed: int) -> str:
    """A named merchant of the country for a generic ``label``; any other label is returned as it is.
    The same persona seed and label give the same name."""
    d = _merchant_names()
    key = d["aliases"].get(label.strip(), label.strip())
    names = d["names"].get(country_code, {}).get(key)
    if not names:
        return label
    return random.Random(f"{seed}:{key}").choice(names)


@functools.lru_cache(maxsize=8)
def chain_names(country_code: str) -> frozenset[str]:
    """Named merchants of a locale (merchant_names.yaml), for the email body checks."""
    return frozenset(n for names in _merchant_names()["names"].get(country_code, {}).values() for n in names)


def occupation_tier(title: str | None, country_code: str, cfg: dict) -> str | None:
    """The locale income tier of a job title (``realism.occupation_pay``), None when no pattern matches."""
    for rule in cfg.get("occupation_pay", []):
        if title and re.search(rule["pattern"], title):
            return rule.get(country_code, rule["tier"])
    return None


def extra_salary_payments(salary_config: dict | None, kind: str, archetype: str) -> list[dict]:
    """Extra salaries of the locale (``salary.extra_payments``: a 13th/14th salary, holiday or Christmas pay)
    for an income ``kind`` ("salary", "pension") and archetype: [{month, name, share, net_ratio?}]."""
    out = []
    for e in ((salary_config or {}).get("extra_payments") or {}).get(kind, []):
        if not e.get("archetypes") or archetype in e["archetypes"]:
            out.append(e)
    return out


def payments_per_year(salary_config: dict | None, kind: str, archetype: str) -> float:
    """Monthly payments plus the extra salaries, in monthly units (Austria: 14)."""
    return 12 + sum(float(e.get("share", 1.0)) for e in extra_salary_payments(salary_config, kind, archetype))


def seniority_factor(age: int, cfg: dict) -> float:
    """Pay factor by age (``realism.seniority_factor``)."""
    for rule in cfg.get("seniority_factor", []):
        if age <= rule["max_age"]:
            return float(rule["factor"])
    return 1.0


def worship_rule(religion: str | None, cfg: dict) -> dict | None:
    """Place type, weekday, hour and service label of a religion (``realism.worship``)."""
    if not religion:
        return None
    return next((r for r in cfg.get("worship", []) if re.search(r["pattern"], religion)), None)


#: "Re: ", "Re: <first name> — " and similar prefixes of a thread subject.
_REPLY_PREFIX = re.compile(r"^(?:Re:\s*)?(?:[A-ZÀ-Ý][\w'\-]+ — )?(?:Re:\s*)?")


def subject_key(subject: str) -> str:
    """The subject without reply prefixes and the "<first name> — " personalisation."""
    return _REPLY_PREFIX.sub("", subject, count=1).strip()


def subject_cap(subject: str, partnered: bool, cfg: dict, category: str | None = None) -> int:
    """Threads per year a subject may have (``realism.email_subject_caps``, else the category's
    default; 0 for an anniversary without a partner)."""
    for rule in cfg.get("email_subject_caps", []):
        if re.search(rule["pattern"], subject):
            if rule.get("requires") == "partner" and not partnered:
                return 0
            return rule["per_year"]
    return cfg.get("email_default_subject_cap_by_category", {}).get(
        category, cfg.get("email_default_subject_cap", 12))


def health_text(text: str, cfg: dict) -> bool:
    """True when a text is about the person's health (never in work mail)."""
    return bool(re.search(cfg.get("health_text_pattern", "$^"), text or ""))


#: What an email subject or body is about (a pharmacy subject needs a pharmacy body, not an appointment).
TEXT_TOPICS = {
    "pharmacy": re.compile(r"(?i)pharmac|prescription|ready for collection|refill|medication delivery"),
    "appointment": re.compile(r"(?i)appointment|follow-up|check-up|referral|assessment|session|reminder|"
                              r"inspection|service booking"),
    "lab": re.compile(r"(?i)lab results|test results"),
    "shipping": re.compile(r"(?i)shipped|dispatched|delivery|package|arriving|on its way|in stock"),
    "return": re.compile(r"(?i)\breturn|refund|exchange|damaged"),
    "payment": re.compile(r"(?i)payment|payout|invoice|receipt|statement|direct debit|e-bill|balance|renewal|"
                          r"salary|payslip|pension|tax|charged|security alert|earnings"),
}


def text_topics(text: str) -> set[str]:
    return {k for k, rx in TEXT_TOPICS.items() if rx.search(text or "")}


_PERSON_PREFIX = re.compile(r"^[A-ZÀ-Ý][\w'’-]+(?: (?:(?:de la|de|du|le|la|van|von|der|di) )?[A-ZÀ-Ý][\w'’-]+){0,3} [–—-] ")
_PERSON_NAMED = re.compile(r"(?:[–—-]|\bwith|\bfrom)\s+(?:Dr\.?\s+)?[A-ZÀ-Ý][\w'’-]+(?:\s+(?:de la|de|du|le|la|van|von|der|di)?\s*[A-ZÀ-Ý][\w'’-]+)+")
_NOTICE = re.compile(r"(?i)^(?!re:)(?:.*\b(?:update|reminder|confirm(?:ed|ation)|summary|newsletter|notice|"
                     r"published|booked|due|statement|survey|policy|briefing|slots|rating|earnings|bonus|"
                     r"opening|results|registration|moved|ready for collection|received|downtime|order|"
                     r"renewal|enrolment|agenda|schedule|rota)\b)")
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


def work_notice(subject: str) -> bool:
    """A system or organisation notice (a rota, a platform update, a grade published): no person sends it."""
    key = subject_key(subject)
    # "Anna – update", "Valve delivery confirmation — Louis Le Launay", "Renewal terms with Laura Blank":
    # a subject naming a person is a person's message
    raw = re.sub(r"(?i)^(?:re|fwd?):\s*", "", subject)
    named = _PERSON_PREFIX.match(key) or _PERSON_PREFIX.match(raw) or _PERSON_NAMED.search(raw)
    return not named and bool(_NOTICE.match(key))


def _topic_phrase(subject: str) -> str:
    t = subject_key(subject).rstrip(".!?")
    return re.sub(r"^[A-ZÀ-Ý][\w'’-]+ [–—] ", "", t)          # "Anna — topic": the personalisation


def grounded_sentence(records: dict | None, rng: random.Random, parts: dict) -> str | None:
    """One sentence naming a record of the persona (``work_body_parts.grounded``): a work meeting of
    the last four weeks or the next two with its date, a work document, or the project; None without
    records."""
    if not records:
        return None
    day = records.get("date")
    options = []
    if day is not None:
        skip = re.compile(parts.get("grounded_meeting_exclude", "(?!x)x"))
        for kind, lo, hi in (("meeting_past", -28, -1), ("meeting_next", 1, 14)):
            near = [(n, d) for n, d in records.get("meetings", []) if lo <= (d - day).days <= hi
                    and not skip.search(n)]
            if near:
                name, d = rng.choice(near)
                options.append((kind, {"meeting": name, "date": f"{d.day} {d:%B}"}))
    if records.get("documents"):
        options.append(("document", {"doc": rng.choice(records["documents"])}))
    if records.get("project"):
        options.append(("project", {"project": records["project"]}))
    if not options:
        return None
    kind, values = rng.choice(options)
    return rng.choice(parts["grounded"][kind]).format(**values)


def work_body(subject: str, sender_first: str | None, rng: random.Random, cfg: dict,
              records: dict | None = None) -> str:
    """A body about the subject itself: a notice states it, a reply from a colleague discusses it
    (``communication.work_body_parts``); the topic phrase is the subject's, so subject and body agree.
    A reply names one of the persona's ``records`` (a meeting with its date, a document, the project;
    ``grounded_sentence``)."""
    parts = cfg
    topic = _topic_phrase(subject)
    day = rng.choice(_WEEKDAYS)
    if sender_first is None or work_notice(subject):
        return f"{rng.choice(parts['notice_open']).format(topic=topic)} {rng.choice(parts['notice_detail'])}"
    greet = rng.choice(parts["greeting"])
    body = f"{greet}, {rng.choice(parts['reply_open']).format(topic=topic)}"
    grounded = grounded_sentence(records, rng, parts) if parts.get("grounded") else None
    ask = rng.choice(parts["reply_ask"]).format(day=day)
    if grounded:
        body += f" {grounded}"
        ask = ask[0].upper() + ask[1:]           # a new sentence after the grounded one
    body += f" {ask}"
    return f"{body} {rng.choice(parts['sign_off'])} {sender_first}"


def matching_body(subject: str, bodies: list[str], rng: random.Random) -> str:
    """A body about the subject's topic: one that shares a topic, else one without a topic."""
    st = text_topics(subject)
    same = [b for b in bodies if st and text_topics(b) & st]
    neutral = [b for b in bodies if not text_topics(b)]
    pool = same or neutral or ["Please see the details below."]
    return rng.choice(pool)


# ── documents: topic and the date a file name states ─────────────────────────

_MONTHS = {m: i + 1 for i, m in enumerate(
    "january february march april may june july august september october november december".split())}
_MONTHS.update({m[:3]: i for m, i in list(_MONTHS.items())})
_SEASONS = {"spring": 3, "summer": 6, "autumn": 9, "fall": 9, "winter": 12}
_DOC_NOISE = re.compile(r"^(?:v\d+|q[1-4]|h[12]|\d+|final|draft|copy|new|updated|rev\d*)$")


@functools.lru_cache(maxsize=1)
def _doc_words() -> tuple[frozenset, dict]:
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    cfg = DEFAULT_GEN_CONFIG.realism
    return frozenset(cfg.get("doc_generic_words", [])), dict(cfg.get("doc_word_synonyms", {}))


def _doc_word(w: str, synonyms: dict) -> str:
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is", "ys")):
        w = w[:-1]                                       # "contacts" is "contact"
    return synonyms.get(w, w)


def doc_topic(filename: str) -> frozenset[str]:
    """The topic words of a document file name: no extension, dates, versions or quarters, no words
    that do not tell the kind of document ("notes", "register", ``realism.doc_generic_words``), plurals
    folded and synonyms merged (``doc_word_synonyms``: a "certificate" is a "certification")."""
    generic, synonyms = _doc_words()
    stem = re.sub(r"\.[a-z0-9]{2,5}$", "", filename.lower())
    words = [w for w in re.split(r"[^a-z0-9äöüßéèàç]+", stem) if w]
    words = [_doc_word(w, synonyms) for w in words if not _DOC_NOISE.match(w) and w not in _MONTHS
             and w not in _SEASONS and len(w) > 1]
    return frozenset(w for w in words if w not in generic)


def doc_named_date(filename: str) -> datetime.date | None:
    """The first day of the month a file name states ("..._february_2025", "2024_11", "autumn_2024")."""
    low = filename.lower()
    y = re.search(r"(?<!\d)(20\d\d)(?!\d)", low)
    if not y:
        return None
    year = int(y.group(1))
    m = re.search(r"(?<!\d)20\d\d[-_](0[1-9]|1[0-2])(?!\d)", low)
    if m:
        return datetime.date(year, int(m.group(1)), 1)
    words = re.split(r"[^a-z]+", low)
    for w in words:
        if w in _MONTHS:
            return datetime.date(year, _MONTHS[w], 1)
        if w in _SEASONS:
            return datetime.date(year, _SEASONS[w], 1)
    q = re.search(r"(?<![a-z])q([1-4])(?![a-z0-9])", low)
    return datetime.date(year, 3 * int(q.group(1)) - 2, 1) if q else None


def doc_duplicates(topic: frozenset[str], others) -> bool:
    """A document duplicates another when one's topic words are all among the other's (two pension
    statements; ``cap_table.xlsx`` and ``lighthouse_cap_table.xlsx``; ``job_quote.pdf`` and
    ``apartment_rewiring_quote.pdf``)."""
    def same(a, b):
        small, big = (a, b) if len(a) <= len(b) else (b, a)
        return small <= big
    return bool(topic) and any(o and same(topic, o) for o in others)


# ── job title vs employer sector ─────────────────────────────────────────────

def title_fits(title: str, employer_type: str, cfg: dict) -> bool:
    """The job title is held at an employer of this type (``realism.title_sectors``): a nurse works at a
    hospital, a teacher at none of the generator's employer types; a title no rule names fits all."""
    for rule in cfg.get("title_sectors", []):
        if re.search(rule["pattern"], title or ""):
            return employer_type in rule["employer_types"]
    return True


def titles_for_employer(titles: list[str], employer_type: str, cfg: dict) -> list[str]:
    """The pool titles (gender pairs unresolved) that fit the employer type (all titles when none fits)."""
    return [t for t in titles if title_fits(gendered_title(t, "male"), employer_type, cfg)] or list(titles)


def masculine_title_for_woman(title: str, sex: str | None, pool: list[str]) -> bool:
    """A woman holds the masculine form of a pool title that has a distinct feminine form
    ("Directeur de recherche" instead of "Directrice de recherche")."""
    return sex == "female" and any(gendered_title(t, "male") == title != gendered_title(t, "female")
                                   for t in pool)


def work_mail_cap(title: str | None, archetype: str, cfg: dict) -> int:
    """Work mail threads per year a person in this occupation plausibly has (``realism.work_mail_per_year``:
    the first title pattern that matches, else the archetype's cap)."""
    c = cfg.get("work_mail_per_year", {})
    for rule in c.get("titles", []):
        if title and re.search(rule["pattern"], title):
            return rule["cap"]
    return c.get("archetypes", {}).get(archetype, c.get("default", 400))


# ── commute: mode by distance, duration by mode ──────────────────────────────

def commute_mode_for_distance(mode: str, distance_m: float, cfg: dict) -> str:
    """No walk above ``commute.walk_max_m``: a longer walk is a bicycle ride up to ``bike_max_m``, else
    public transport; a bicycle above ``bike_max_m`` is public transport too."""
    c = cfg.get("commute", {})
    if mode == "walking" and distance_m > c.get("walk_max_m", 3000):
        mode = "bicycle"
    if mode == "bicycle" and distance_m > c.get("bike_max_m", 10000):
        mode = "public_transit"
    return mode


def commute_duration_s(mode: str, distance_m: float, drive_s: float | None, cfg: dict) -> float:
    """Door-to-door duration of one commute leg by ``mode`` (``realism.commute``)."""
    c = cfg.get("commute", {})
    km = distance_m / 1000.0
    if mode == "walking":
        return round(km / c.get("walk_kmh", 5.0) * 3600, 1)
    if mode == "bicycle":
        return round(km / c.get("bike_kmh", 15.0) * 3600, 1)
    if mode == "public_transit":
        return round(c.get("transit_access_min", 12) * 60 + km / c.get("transit_kmh", 30.0) * 3600, 1)
    if mode == "car":
        if drive_s:
            return round(drive_s * c.get("car_traffic_factor", 1.25), 1)
        return round(km / c.get("car_fallback_kmh", 30.0) * 3600, 1)
    return 0.0


def commute_problem(mode: str, distance_m: float, duration_s: float, cfg: dict) -> str | None:
    """Why the commute is implausible (a walk above the walking distance, a speed outside the mode's
    band), or None."""
    c = cfg.get("commute", {})
    if mode == "walking" and distance_m > c.get("walk_max_m", 3000):
        return f"walks {distance_m / 1000:.1f} km"
    band = c.get("speed_kmh", {}).get(mode)
    if band and distance_m > 0:
        if not duration_s:
            return f"{mode} commute without a duration"
        kmh = distance_m / 1000.0 / (duration_s / 3600.0)
        if not band[0] <= kmh <= band[1]:
            return f"{mode} {distance_m / 1000:.1f} km in {duration_s / 60:.0f} min ({kmh:.0f} km/h, band {band[0]}-{band[1]})"
    return None


# ── names by origin ──────────────────────────────────────────────────────────

_ORIGIN_NAMES = Path(__file__).resolve().parent.parent / "config" / "origin_names.yaml"


@functools.lru_cache(maxsize=1)
def origin_names() -> dict:
    """Romanised name pools by country of origin (``config/origin_names.yaml``)."""
    return yaml.safe_load(_ORIGIN_NAMES.read_text(encoding="utf-8"))


def origin_name(nationality: str, sex: str, key: str) -> str:
    """A full name from the origin's pool, seeded by ``key`` (fails fast for an origin without a pool)."""
    pool = origin_names().get(nationality)
    if pool is None:
        raise KeyError(f"no origin name pool for nationality {nationality!r} (config/origin_names.yaml)")
    rng = random.Random(f"origin_name:{key}")
    return f"{rng.choice(pool['female' if sex == 'female' else 'male'])} {rng.choice(pool['surnames'])}"


@functools.lru_cache(maxsize=None)
def locale_first_names(faker_locale: str) -> frozenset[str]:
    """Every first name the locale's name generator draws from."""
    from faker import Faker
    out: set[str] = set()
    for p in Faker(faker_locale).get_providers():
        for attr in ("first_names", "first_names_female", "first_names_male"):
            out |= set(getattr(p, attr, None) or ())
    return frozenset(out)


def name_origin_problem(name: str, nationality: str | None, country: str, faker_locale: str,
                        sex: str | None) -> str | None:
    """Why the name does not fit the persona's origin: an expat's name outside the origin pool, a
    local's first name outside the locale's names, or a title on the persona's own name; else None."""
    from privpkg.generator.names import has_title, strip_titles
    if has_title(name):
        return f"'{name}' carries a title"
    plain = strip_titles(name)
    if nationality and nationality != country:
        pool = origin_names().get(nationality)
        if pool is None:
            return f"no name pool for the origin {nationality}"
        firsts = pool["female"] + pool["male"] if sex is None else pool["female" if sex == "female" else "male"]
        if not any(plain.startswith(f + " ") for f in firsts) or not any(plain.endswith(" " + s) for s in pool["surnames"]):
            return f"'{plain}' is not a {nationality} name"
        return None
    first = plain.split()[0] if plain else ""
    names = locale_first_names(faker_locale)
    if first not in names and not all(x in names for x in first.split("-")):
        return f"'{plain}' is not a {faker_locale} name"
    return None


# ── medication: one drug per therapeutic class ───────────────────────────────

def drug_class(rx_label: str, cfg: dict) -> str:
    """The therapeutic class of a drug label ("Sertraline 50mg" is an SSRI); the drug name otherwise."""
    drug = (rx_label or "").split()[0] if rx_label else ""
    return cfg.get("drug_classes", {}).get(drug, drug)


def medication_owner(health_profiles: list[str], conditions: dict, cfg: dict) -> list[int]:
    """For each condition, the index of the condition whose drug treats it: itself, or the first earlier
    condition with a drug of the same class (one SSRI for depression and anxiety)."""
    owner: list[int] = []
    seen: dict[str, int] = {}
    for i, name in enumerate(health_profiles):
        cls = drug_class(conditions.get(name, {}).get("rx_label", name), cfg)
        owner.append(seen.setdefault(cls, i))
    return owner
