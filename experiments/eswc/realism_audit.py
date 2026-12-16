"""Realism checks of one persona's graph (part of the coherence audit gate).

The rules live in ``generation.yaml`` (``realism``) and ``privpkg/geo/gazetteer.py``; the generator
applies them and these checks verify the result:

  travel.mode          transport mode vs distance and sea or continent crossings (no flight under
                       300 km, no train to an island); booked carrier vs the trip's mode
  travel.local_trip    a trip with lodging to a place within 50 km of home (a medical visit at home)
  travel.purpose       conference or business trips only for archetypes that attend conferences
  narrative.travel     months and cities the text names in a travel context must be trips in the graph
  finance.budget       tracked spending / income outside the archetype's band
  finance.merchants    purchases per merchant above the category cap, recurring merchants more than
                       monthly, garages and fine dining above their caps
  finance.income       income categories the archetype does not have (a salary for a gig worker)
  finance.housing      more than one payee per utility, rent more than once a month, utility or rent
                       payments duplicated as card transactions
  finance.payee_label  a transaction label "<payee> – <what>" whose payee is a category, not a payee:
                       a religion ("Muslim – Mosque donation"), "Loan Repayment", a "Partner" placeholder,
                       an "Other ..." census category (``realism.category_payee_pattern``)
  archetype.templates  email subjects and documents the archetype never has, subjects whose condition
                       the persona does not meet, project entities for archetypes without projects,
                       a work mode for a persona without work, lab reports outside lab fields
  occupation.platform  a gig worker's job title vs the platform's service
  locale.address       house number before the street in GB, US and FR, after it in AT and DE
  health.phases        phase chain of an episodic condition reaches the window end, ends in the
                       condition's status and has no gaps
  health.medication    a chronic condition in remission; monthly refills of an as-needed medication
                       in remission
  health.doctors       more than one general practitioner or doctor contact
  health.appointments  appointment specialty outside the persona's conditions; a GP linked to a
                       specialist appointment
  health.sick_leave    sick leave without employment; overlapping or adjacent leaves; a leave outside
                       the active phases of the episodic conditions
"""
from __future__ import annotations

import datetime
import functools
import re
from collections import Counter, defaultdict

from rdflib import RDF, RDFS, URIRef
from rdflib.namespace import FOAF

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.realism import (
    employer_city_problem, is_generic_merchant, metro_cities, occupation_tier,
    carrier_fits, email_subject_allowed, gig_title_fits, merchant_cap, utility_provider)
from privpkg.geo import gazetteer
from privpkg.fhir_coding import coding_code
from privpkg.namespaces import LLMP, NAMED_GRAPHS, PRIVPKG, SCHEMA

SIOC_THREAD = URIRef("http://rdfs.org/sioc/ns#Thread")
SKIP_SPEND = {"transport_booking", "hotel_booking"}   # costed on the trip, counted once below
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
          "october", "november", "december")
TRAVEL_WORDS = re.compile(r"\b(?:travel\w*|trips?|conferences?|holidays?|vacations?|journeys?|visits?|"
                          r"flies|fly|flights?|trains?|break|getaway|abroad)\b", re.I)
# the persona's own doctor: the generator's doctor contact and any treating-doctor role (a colleague
# who is a physician does not count)
DOCTOR_ROLE = re.compile(r"^doctor$|\b(?:general practitioner|gp|family doctor|primary care|hausarzt|"
                         r"hausärztin|médecin traitant|médecin généraliste)\b", re.I)


def _d(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _condition_keys() -> dict[str, str]:
    return {str(c["snomed"]): k for k, c in DEFAULT_GEN_CONFIG.health["conditions"].items()}


def extract_realism(ds, me) -> dict:
    """Facts the realism checks read, from the persona's dataset (union of its graphs)."""
    obs = ds.graph(NAMED_GRAPHS["observed_pkg"])
    priv = ds.graph(NAMED_GRAPHS["private_truth"])
    home_geo, street = None, None
    for h in ds.objects(me, LLMP.hasHomeLocation):
        if ds.value(h, SCHEMA.streetAddress) is not None:
            street = str(ds.value(h, SCHEMA.streetAddress))
        geo = ds.value(h, SCHEMA.geo)
        if geo is not None:
            home_geo = (_f(ds.value(geo, SCHEMA.latitude)), _f(ds.value(geo, SCHEMA.longitude)))
    trips = []
    for t in obs.objects(me, PRIVPKG.hasTrip):
        trip = {"iri": str(t), "dest": str(obs.value(t, PRIVPKG.destination) or ""),
                "start": str(obs.value(t, SCHEMA.startDate) or ""), "end": str(obs.value(t, SCHEMA.endDate) or ""),
                "purpose": str(obs.value(t, PRIVPKG.travelPurpose) or ""), "mode": None, "lodging": False,
                "carrier": None}
        for b in obs.objects(t, PRIVPKG.hasBooking):
            if (b, RDF.type, SCHEMA.LodgingReservation) in obs:
                trip["lodging"] = True
            elif (b, RDF.type, SCHEMA.ReservationPackage) in obs:
                mode = obs.value(b, PRIVPKG.transportMode)
                name = str(obs.value(b, SCHEMA.name) or "")
                trip["mode"] = str(mode) if mode is not None else name.split(" to ")[0].strip().lower()
        trips.append(trip)
    by_iri = {t["iri"]: t for t in trips}
    for tx, t in obs.subject_objects(PRIVPKG.bookingForTrip):
        if str(obs.value(tx, PRIVPKG.transactionCategory)) == "transport_booking" and str(t) in by_iri:
            by_iri[str(t)]["carrier"] = str(obs.value(tx, SCHEMA.name)).split(" – ")[0]
    refills = set(obs.objects(me, PRIVPKG.hasMedicationRefill))
    income, merchants, spend, tx_dates = defaultdict(float), {}, 0.0, []
    income_names, pool_housing = Counter(), 0
    tx_names = sorted({str(n) for tx in obs.subjects(RDF.type, PRIVPKG.Transaction)
                       for n in obs.objects(tx, SCHEMA.name)})
    for tx in obs.subjects(RDF.type, PRIVPKG.Transaction):
        price = _f(obs.value(tx, SCHEMA.price))
        cat = str(obs.value(tx, PRIVPKG.transactionCategory) or "")
        day = _d(obs.value(tx, SCHEMA.orderDate))
        if day:
            tx_dates.append(day)
        if obs.value(tx, PRIVPKG.incomeTransaction) is not None:
            income[cat] += price
            income_names[str(obs.value(tx, SCHEMA.name))] += 1
            continue
        if cat not in SKIP_SPEND:
            spend += price
        purchase = re.search(r"_(?:tx|payday_tx|weekend_tx)_", str(tx))   # merchant-pool purchases
        shop = cat in DEFAULT_GEN_CONFIG.realism.get("payment_visits", {}).get("place_types", {})
        if cat in ("utilities", "rent") or purchase and not shop and re.search(
                DEFAULT_GEN_CONFIG.realism.get("housing_payee_pattern", "$^"), str(obs.value(tx, SCHEMA.name))):
            pool_housing += 1
        if tx in refills or cat in SKIP_SPEND or cat == "loan_repayment":
            continue
        name = str(obs.value(tx, SCHEMA.name))
        m = merchants.setdefault(f"{name}|{cat}", {"n": 0, "sum": 0.0, "cat": cat, "recurring": False})
        m["n"] += 1
        m["sum"] += price
        m["recurring"] |= str(obs.value(tx, PRIVPKG.isRecurring)).lower() == "true"
    for t in trips:   # trip costs: lodging and transport packages (the booking transactions repeat them)
        for b in obs.objects(URIRef(t["iri"]), PRIVPKG.hasBooking):
            spend += _f(obs.value(b, SCHEMA.price))
    utilities = defaultdict(set)
    rent_months = Counter()
    for bill in obs.subjects(RDF.type, PRIVPKG.UtilityBill):
        cat = str(obs.value(bill, PRIVPKG.utilityCategory))
        utilities[cat].add(str(obs.value(bill, SCHEMA.name)))
        spend += _f(obs.value(bill, SCHEMA.price))
        if cat == "rent":
            rent_months[str(obs.value(bill, SCHEMA.dateCreated))[:7]] += 1
    for order in obs.subjects(RDF.type, SCHEMA.Order):
        spend += _f(obs.value(order, SCHEMA.price))
    subjects = [str(obs.value(t, SCHEMA.name)) for t in obs.subjects(RDF.type, SIOC_THREAD)]
    projects = {str(p) for p in obs.subjects(RDF.type, SCHEMA.Project)}
    docs = []
    for doc in obs.subjects(RDF.type, SCHEMA.DigitalDocument):
        abouts = [str(a) for a in obs.objects(doc, SCHEMA.about)]
        docs.append({"name": str(obs.value(doc, SCHEMA.name)),
                     "about": " ".join(a for a in abouts if not a.startswith("http")),
                     "projects": sorted({str(x) for x in obs.objects(doc, PRIVPKG.involvesEntity)} & projects),
                     "sensitivity": str(obs.value(doc, PRIVPKG.documentSensitivity) or "")})
    keys = _condition_keys()
    conditions = []
    for c in priv.objects(me, PRIVPKG.hasCondition):
        phases = sorted(((_d(priv.value(ph, SCHEMA.startDate)), _d(priv.value(ph, SCHEMA.endDate)),
                          str(priv.value(ph, PRIVPKG.conditionStatus)))
                         for ph in priv.objects(c, PRIVPKG.hasConditionPhase)), key=lambda x: x[0])
        conditions.append({"key": keys.get(coding_code(priv, c) or "", ""),
                           "label": str(priv.value(c, RDFS.label)),
                           "status": str(priv.value(c, PRIVPKG.conditionStatus)),
                           "onset": str(priv.value(c, PRIVPKG.onsetDate)), "phases": phases})
    refill_dates = defaultdict(list)
    for r in refills:
        refill_dates[str(obs.value(r, PRIVPKG.medicationLabel))].append(_d(obs.value(r, PRIVPKG.refillDate)))
    doctor = URIRef(str(me) + "_contact_doctor")
    appointments = []
    for a in obs.subjects(RDF.type, SCHEMA.MedicalClinic):
        spec = obs.value(a, SCHEMA.medicalSpecialty)
        if spec is not None:
            appointments.append({"name": str(obs.value(a, SCHEMA.name)),
                                 "specialty": str(spec).rsplit("/", 1)[-1],
                                 "gp": (a, PRIVPKG.involvesEntity, doctor) in obs})
    doctors = sorted({str(ds.value(c, FOAF.name)) for c in ds.objects(me, SCHEMA.knows)
                      if DOCTOR_ROLE.search(str(ds.value(c, PRIVPKG.contactRole) or ""))
                      and ds.value(c, FOAF.name) is not None})
    leaves = sorted((_d(priv.value(s, SCHEMA.startDate)), _d(priv.value(s, SCHEMA.endDate)))
                    for s in priv.objects(me, PRIVPKG.hasSickLeave))
    return {
        "home_geo": home_geo, "street": street, "trips": trips, "income": dict(income), "income_names": dict(income_names),
        "spend": round(spend, 2), "merchants": merchants, "pool_housing": pool_housing, "tx_names": tx_names,
        "utilities": {k: sorted(v) for k, v in utilities.items()}, "rent_months": dict(rent_months),
        "subjects": subjects, "projects": sorted(projects), "docs": docs,
        "work_mode": str(priv.value(me, PRIVPKG.workMode)) if priv.value(me, PRIVPKG.workMode) is not None else None,
        "conditions": conditions, "refills": {k: sorted(d for d in v if d) for k, v in refill_dates.items()},
        "appointments": appointments, "doctors": doctors, "sick_leaves": leaves,
        "last_activity": max(tx_dates).isoformat() if tx_dates else None,
        "first_activity": min(tx_dates).isoformat() if tx_dates else None,
        "tenure": None,
    }


@functools.lru_cache(maxsize=1)
def _religions() -> frozenset[str]:
    return frozenset(r.casefold() for cc in ("AT", "DE", "FR", "GB", "US") for r in get_locale(cc).religions)


def category_payee(name: str) -> str | None:
    """The payee part of a transaction label when it names a category instead of a payee, else None."""
    payee = (name or "").split(" – ")[0].strip()
    pattern = DEFAULT_GEN_CONFIG.realism.get("category_payee_pattern", "$^")
    return payee if payee.casefold() in _religions() or re.search(pattern, payee) else None


def check_payee_labels(names, add) -> None:
    for name in sorted(set(names)):
        if category_payee(name):
            add("finance.payee_label", f"{name!r}: the payee is a category")


def _travel_sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+", text) if TRAVEL_WORDS.search(s)]


def check_realism(p: dict, add) -> None:
    """Add the realism violations of persona ``p`` (the coherence audit's extract) through ``add``."""
    r = p.get("realism")
    if not r:
        return
    cfg = DEFAULT_GEN_CONFIG.realism
    arch, cc = p["archetype"], p["locale"]
    home = gazetteer.lookup(p["home_city"])
    home_geo = r["home_geo"] or ((home.lat, home.lon) if home else None)
    lc = get_locale(cc)
    carriers = {"flight": set(lc.transport.get("flight_carriers", [])),
                "train": set(lc.transport.get("rail_carriers", [])),
                "bus": set(lc.transport.get("bus_carriers", []))}
    window_days = max(1, DEFAULT_GEN_CONFIG.timeline_window)
    years = window_days / 365.0

    # travel
    for t in r["trips"]:
        dest = gazetteer.lookup(t["dest"])
        if dest is None or home_geo is None:
            add("travel.mode", f"{t['dest']}: not in the gazetteer")
            continue
        dist = gazetteer.distance_km(home_geo, (dest.lat, dest.lon))
        if t["mode"]:
            why = gazetteer.mode_violation(t["mode"], dist, cc, dest)
            if why:
                add("travel.mode", f"{t['dest']} ({t['start']}): {why}")
            carrier_mode = next((m for m, names in carriers.items() if t["carrier"] in names), None)
            if t["carrier"] and carrier_mode and carrier_mode != t["mode"]:
                add("travel.mode", f"{t['dest']}: booked {t['carrier']} ({carrier_mode}), trip by {t['mode']}")
            elif t["carrier"] and not carrier_fits(t["carrier"], t["mode"], cc, dest.cc,
                                                    gazetteer.crossing(cc, dest) == "continent", cfg,
                                                    metro_cities(lc, p["home_city"]), dest.name, dist):
                add("travel.mode", f"{t['dest']}: {t['carrier']} does not serve this route")
        if t["lodging"] and dist < gazetteer.MIN_TRIP_KM:
            add("travel.local_trip", f"{t['purpose']} trip with lodging to {t['dest']}, {dist:.0f} km from home")
        if t["purpose"] in ("conference", "business") and arch not in cfg["conference_archetypes"]:
            add("travel.purpose", f"{t['purpose']} trip to {t['dest']} for a {arch}")
    # narrative travel claims (LLM-written texts)
    if p.get("llm_story") is not None:
        texts = [t for t in p["texts"].values() if t] + p["list_texts"]
        months = {int(t["start"][5:7]) for t in r["trips"] if t["start"]} | \
                 {int(t["end"][5:7]) for t in r["trips"] if t["end"]}
        dests = {gazetteer.lookup(t["dest"]).name for t in r["trips"] if gazetteer.lookup(t["dest"])}
        # the home town and, for a commuter town, its city ("Hamburg meeting space" from Pinneberg)
        local = metro_cities(lc, p["home_city"]) | ({home.name} if home else set())
        for text in texts:
            for s in _travel_sentences(text):
                for i, m in enumerate(MONTHS, 1):
                    if re.search(rf"\b{m}\b", s, re.I) and i not in months:
                        add("narrative.travel", f"names {m.title()} for travel, trips in months {sorted(months)}: '{s[:120]}'")
                for word in re.findall(r"\b[A-ZÀ-Ý][\w'\-]+(?: [A-ZÀ-Ý][\w'\-]+)?", s):
                    city = gazetteer.lookup(word)
                    if city and city.name not in dests and city.name not in local and word not in local:
                        add("narrative.travel", f"names {city.name} in a travel context, trips to {sorted(dests)}: '{s[:120]}'")

    # employer in (or commutable from) the home city
    why = employer_city_problem(lc, p.get("employer"), p["home_city"], cfg)
    if why:
        add("employer.city", why)

    # finance
    income = sum(r["income"].values())
    tier = ((occupation_tier(p.get("occupation"), cc, cfg) if arch in cfg["employee_archetypes"] else None)
            or lc.income_tier_map.get(arch))
    lo, hi = cfg["budget_ratio"].get(arch, cfg["budget_ratio"]["default"])
    lo = min(lo, cfg.get("budget_ratio_tier_floor", {}).get(tier, lo))   # high earners save more
    if income <= 0:
        add("finance.budget", f"no income, spending {r['spend']:.0f}")
    elif not lo <= r["spend"] / income <= hi:
        add("finance.budget", f"spending {r['spend']:.0f} / income {income:.0f} = {r['spend'] / income:.2f}, band [{lo}, {hi}]")
    allowed = set(cfg["income_categories"].get(arch, cfg["income_categories"]["default"]))
    for cat in sorted(set(r["income"]) - allowed):
        add("finance.income", f"{arch} has income category {cat} ({sorted(r['income_names'])[:3]})")
    base = DEFAULT_GEN_CONFIG.finance.get("merchant_category_amounts", {})
    for key, m in sorted(r["merchants"].items()):
        name = key.rsplit("|", 1)[0]
        cap = merchant_cap(name, m["cat"], m["sum"] / max(1, m["n"]), m["recurring"], base, cfg,
                           tier)
        if is_generic_merchant(name):
            add("finance.generic_merchant", f"{name} ({m['cat']}) is a placeholder, not a merchant")
        if m["n"] > cap * years + 1:
            add("finance.merchants", f"{name} ({m['cat']}) {m['n']} purchases, cap {cap}/year")
    for cat, names in sorted(r["utilities"].items()):
        if len(names) > 1:
            add("finance.housing", f"{cat}: {len(names)} payees {names}")
        want = utility_provider(lc, p["home_city"], cat, (p.get("tenure") or [None])[0])
        if want and names and names != [want]:
            add("finance.housing", f"{cat}: payee {names}, home city {p['home_city']} has {want}")
    for month, n in sorted(r["rent_months"].items()):
        if n > 1:
            add("finance.housing", f"{n} rent payments in {month}")
    if r["pool_housing"]:
        add("finance.housing", f"{r['pool_housing']} card transactions for rent or utilities")
    check_payee_labels(r.get("tx_names", []), add)

    # archetype templates
    deny = [re.compile(x, re.I) for x in cfg["text_denylist"].get(arch, [])]
    facts = {"archetype": arch, "employee": arch in cfg["employee_archetypes"] and bool(p["employer"]),
             "age": p["age"], "locale": cc, "owner": p.get("tenure") == ["owned"]}
    seen = set()
    for s in r["subjects"]:
        if s in seen:
            continue
        seen.add(s)
        if any(x.search(s) for x in deny):
            add("archetype.templates", f"{arch} email '{s}'")
        elif not email_subject_allowed(s, facts, cfg):
            add("archetype.templates", f"email '{s}' does not fit the persona ({arch}, age {p['age']})")
    for d in r["docs"]:
        text = f"{d['name']} {d['about']}"
        if any(x.search(text) for x in deny):
            add("archetype.templates", f"{arch} document '{d['name']}'")
        if d["projects"] and d["sensitivity"] == "confidential" and re.search(
                r"(?i)health|medic|diagnos|migraine|anxiety|diabet|hypertens|depress|insomnia|therapy", text):
            add("archetype.templates", f"health document '{d['name']}' linked to a project")
    if arch in cfg["no_project_archetypes"] and r["projects"]:
        add("archetype.templates", f"{arch} has a project entity")
    if arch == "retiree" and r["work_mode"]:
        add("archetype.templates", f"{arch} has work mode {r['work_mode']}")
    if arch == "student" and p.get("field") and p["field"] not in cfg["lab_fields"]:
        for d in r["docs"]:
            if re.search(r"(?i)lab(oratory)?[ _]report", d["name"]):
                add("archetype.templates", f"lab report for a {p['field']} student")
    if arch == "gig_worker" and p["occupation"] and p["employer"] and not gig_title_fits(p["occupation"], p["employer"], cfg):
        add("occupation.platform", f"{p['occupation']} at {p['employer']}")

    street = r.get("street")
    number_last = bool(street and re.search(r"[^\d\s]\s+\d+\w?$", street))
    number_first = bool(street and re.match(r"\d", street))
    if street and (number_last if cc in ("GB", "US", "FR") else number_first):
        add("locale.address", f"street address '{street}' not in the {cc} order")

    # health
    last = datetime.date.fromisoformat(r["last_activity"]) if r["last_activity"] else None
    for c in r["conditions"]:
        if c["key"] in cfg["chronic_conditions"] and c["status"] == "remission":
            add("health.medication", f"{c['label']} in remission (a chronic condition stays active)")
        if c["status"] == "remission" and cfg["remission_medication"].get(c["key"]) == "as_needed":
            label = DEFAULT_GEN_CONFIG.health["conditions"][c["key"]]["rx_label"]
            n = len(r["refills"].get(label, []))
            if n > 12 / (cfg["as_needed_refill_days"] / 30) * years + 1:
                add("health.medication", f"{c['label']} in remission with {n} refills of {label}")
        ph = c["phases"]
        if not ph:
            continue
        gaps = [(a[1], b[0]) for a, b in zip(ph, ph[1:]) if a[1] != b[0]]
        if gaps:
            add("health.phases", f"{c['label']}: gaps between phases {gaps[:2]}")
        if last and ph[-1][1] < last - datetime.timedelta(days=3):
            add("health.phases", f"{c['label']}: last phase ends {ph[-1][1]}, activity until {last}")
        if ph[-1][2] != c["status"]:
            add("health.phases", f"{c['label']}: status {c['status']}, last phase {ph[-1][2]}")
    if len(r["doctors"]) > 1:
        add("health.doctors", f"{len(r['doctors'])} doctor contacts {r['doctors']}")
    specs = {DEFAULT_GEN_CONFIG.health["conditions"][c["key"]]["specialty"] for c in r["conditions"]
             if c["key"] in DEFAULT_GEN_CONFIG.health["conditions"]}
    for a in r["appointments"]:
        if a["specialty"] not in specs | {"PrimaryCare", "DietNutrition"}:
            add("health.appointments", f"'{a['name']}' ({a['specialty']}) without a matching condition")
        elif a["gp"] and a["specialty"] != "PrimaryCare":
            add("health.appointments", f"general practitioner linked to '{a['name']}'")
    if arch in cfg["no_sick_leave_archetypes"] and r["sick_leaves"]:
        add("health.sick_leave", f"{arch} with {len(r['sick_leaves'])} sick leaves")
    active = [(a, b) for c in r["conditions"] for a, b, st in c["phases"] if st == "active"]
    if active:
        for s1, e1 in r["sick_leaves"]:
            if not any(a <= s1 and e1 <= b for a, b in active):
                add("health.sick_leave", f"sick leave {s1}..{e1} outside an active phase")
    gap = datetime.timedelta(days=cfg["sick_leave_merge_gap_days"])
    for (s1, e1), (s2, e2) in zip(r["sick_leaves"], r["sick_leaves"][1:]):
        if s2 <= e1 + gap:
            add("health.sick_leave", f"sick leaves {s1}..{e1} and {s2}..{e2} overlap or touch")
