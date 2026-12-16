"""Generate lifestyle data: location visits, dietary signals, entertainment,
fitness activities, online shopping, utility bills, and GDPR Art. 9 affiliations.

Novel PKG domains:
- Location visit log: timestamped semantic place visits (gym, pharmacy, café, etc.)
  → inference path: pharmacy visit + medication category → health condition
- Online shopping: distinct from POS transactions; reveals personal interests
  → inference path: baby products → pregnancy; political books → political views
- GDPR Art. 9 private truth: political affiliation + religious affiliation
  → observable signals: donation, calendar event, contact affiliation label
- Entertainment preferences: streaming/music/podcast habits
  → inference path: political podcasts → political views; religious music → religion
- Commute: recurring daily location pattern → reveals home address precisely
"""
from __future__ import annotations

import datetime
import random
from collections.abc import Sequence
from rdflib import Graph, Literal, RDF, URIRef, XSD

from privpkg.calendar_rules import (ACTIVE_PLACE_TYPES, commutes_to_workplace,
                                    is_blocked, is_open_on, shift_into_open)
from privpkg.generator.llmp_persona import add_preference_terms, add_topic
from privpkg.namespaces import DATA, SCHEMA, PRIVPKG, DPV, LLMP
from privpkg.llmp_vocab import concept
from privpkg.generator.personas import Persona
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.temporal import place_events_bursty, pick_datetime, midday
from privpkg.generator.mentions import emit_mention
from privpkg.generator.iri import iri_slug
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.realism import worship_rule
from privpkg.generator.places import PlaceRef, build_place_registry, place_of_type, routine_places
from privpkg.generator.policy import (
    apportion, emit_motivation, place_weight, policy_rng, substitute_merchant, weight)

SCHEMA_ORG = SCHEMA   # alias for clarity


def _fallback_geo(persona: "Persona", rng: random.Random) -> tuple[float, float]:
    """Coordinates for a place with no OSM data: home (or city centre) +-0.01 deg.

    Callers pass a dedicated rng (see _place_rng) so the draw does not perturb
    the main visit/commute rng streams.
    """
    lat, lon = persona.home_lat, persona.home_lon
    if lat is None or lon is None or (lat == 0.0 and lon == 0.0):   # 0/0 = unset default
        from privpkg.geo.osm import _KNOWN_CENTERS
        centre = _KNOWN_CENTERS.get((persona.city, persona.country_code))
        if centre is None:
            raise ValueError(f"no coordinates for {persona.city}, {persona.country_code}")
        lat, lon = centre
    return (lat + rng.uniform(-0.01, 0.01), lon + rng.uniform(-0.01, 0.01))


def _place_rng(persona: "Persona", name: str) -> random.Random:
    """Deterministic rng per (persona, place name), independent of other draws."""
    return random.Random(f"{persona.seed}:geo:{name}")


def _add_geo(g: Graph, place_node, geo_node, lat: float, lon: float) -> None:
    g.add((place_node, SCHEMA["geo"], geo_node))
    g.add((geo_node, RDF.type, SCHEMA["GeoCoordinates"]))
    g.add((geo_node, SCHEMA["latitude"], Literal(f"{lat:.6f}", datatype=XSD.decimal)))
    g.add((geo_node, SCHEMA["longitude"], Literal(f"{lon:.6f}", datatype=XSD.decimal)))


# ---------------------------------------------------------------------------
# Location visit log
# ---------------------------------------------------------------------------

def _move_off_rest_day(country, place_type, dt, rest_days, skip_dates, blocked):
    """Next day (<= 7 ahead) that is not rest/skip/blocked and is open, else None."""
    if dt.date() not in rest_days:
        return dt
    for i in range(1, 8):
        d = dt.date() + datetime.timedelta(days=i)
        if (d not in rest_days and not (skip_dates and d in skip_dates)
                and not is_blocked(d, blocked)
                and is_open_on(country, place_type, d)):
            return dt.replace(year=d.year, month=d.month, day=d.day)
    return None


_CLINICAL_PLACES = frozenset({"pharmacy", "doctor"})


def _move_to_intent_day(country, place_type, dt, weekdays, rest_days, skip_dates,
                        blocked, end_date):
    """Nearest day in +0..6 on an intent weekday that is open and free; else ``dt``."""
    if not weekdays:
        return dt
    active = place_type in ACTIVE_PLACE_TYPES
    for i in range(7):
        d = dt.date() + datetime.timedelta(days=i)
        if (d.weekday() in weekdays and d <= end_date
                and not is_blocked(d, blocked)
                and is_open_on(country, place_type, d)
                and not (active and ((rest_days and d in rest_days)
                                     or (skip_dates and d in skip_dates)))):
            return dt.replace(year=d.year, month=d.month, day=d.day)
    return dt


def _match_total(placed, idx, target, routine, persona, country, start_date, end_date,
                 rest_days, skip_dates, blocked, envelope, counts, stream) -> None:
    """Trim or top up ``placed`` (in place) so the places in ``idx`` total ``target``.

    Draws come only from the policy stream. Top-ups go to places weighted by
    their (already reapportioned) visit count, on an open, free day.
    """
    prng = policy_rng(persona.seed, stream)
    while sum(len(placed[i]) for i in idx) > target:
        i = max(idx, key=lambda k: (len(placed[k]), -k))
        placed[i].pop(prng.randrange(len(placed[i])))
    deficit = target - sum(len(placed[i]) for i in idx)
    ok = [i for i in idx if counts[i] > 0]
    for _ in range(deficit * 200 if ok else 0):
        if deficit <= 0:
            break
        i = prng.choices(ok, [counts[k] for k in ok])[0]
        pt = routine[i].place_type
        event_type = "personal" if pt in ("gym", "park", "church") else "transaction"
        dt = pick_datetime(prng, start_date, end_date, event_type,
                           blocked_ranges=blocked, hour_envelope=envelope)
        if dt is None:
            continue
        dt = shift_into_open(country, pt, dt)
        d = dt.date()
        if (d > end_date or is_blocked(d, blocked)
                or (pt in ACTIVE_PLACE_TYPES
                    and ((rest_days and d in rest_days) or (skip_dates and d in skip_dates)))):
            continue
        placed[i].append(dt)
        deficit -= 1
    if deficit > 0:
        raise ValueError(f"persona {persona.id}: stream {stream!r} left a visit deficit of "
                         f"{deficit} (target {target})")


def visit_counts(rng: random.Random, locations: list[dict],
                 visit_freq: dict, gf) -> list[int]:
    """Per-location visit counts, drawn up front (one randint per location).

    The behaviour factor scales the drawn integer (never the draw); occasional
    alternates then keep ``n // 3``. Every count is at least 1.
    """
    out = []
    for loc in locations:
        loc_type = loc.get("type", "other")
        lo, hi = visit_freq.get(loc_type, [2, 8])
        n = rng.randint(lo, hi)
        n = max(1, round(n * gf.visits_by_place_type.get(loc_type, gf.visits_default)))
        # "occasional" alternates (second-pick cafe / pharmacy) get fewer visits
        if loc.get("visit_frequency") == "occasional":
            n = max(1, n // 3)
        out.append(n)
    return out


def add_location_visits(g: Graph, persona: Persona,
                        narrative: PersonaNarrative,
                        blocked_ranges: list[tuple[datetime.date, datetime.date]] | None = None,
                        active_skip_dates: frozenset | None = None,
                        rest_days: frozenset | None = None,
                        places: Sequence[PlaceRef] | None = None,
                        policy=None,
                        priv: Graph | None = None
                        ) -> None:
    """Timestamped visits to routine semantic places.

    ``policy`` (optional) reweights the visit mix by place affinity (the total is
    kept), drops forbidden place types, moves intent visits to the intent's
    weekdays and shapes visit hours; ``priv`` receives ``synthpkg:motivatedBy``
    for the visits an intent caused. Both ``None`` is the old behaviour.

    Visits are moved to the next day the place is open; a visit that falls in
    (or is moved into) a blocked range (trip, sick leave, ...) is dropped.
    Active visits (gym/pool/park) are also dropped on ``active_skip_dates``
    (health flare days); errands stay allowed. An active visit that lands on a
    rest day moves to the next open, unblocked, non-rest, non-skip day within
    7 days (same time of day), or is dropped if there is none.

    Randomness design: the per-place visit counts are drawn up front from the
    module stream (``persona.seed + 600``) by ``visit_counts``; placement then
    runs WITHOUT blocked ranges (a fixed number of draws per place) and blocked
    days are removed by the final filter. Resampling out of blocked windows
    consumes a backbone-dependent number of draws, which would let a different
    backbone (real vs decoy) re-randomise every later place and break the
    volume-invariance budget. Consequence (as before): visits that fall in a
    blocked window are dropped, not moved.
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 600)
    gf     = grounding_factors(persona)

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    # Scale visit frequencies from their 90-day calibration to the actual window
    _scale = gc.timeline_window / 90.0
    _raw_freq = gc.visits.get("frequency_90days", {})
    visit_freq = {k: [max(1, round(v[0] * _scale)), round(v[1] * _scale)]
                  for k, v in _raw_freq.items()}
    visit_idx  = 0

    # Routine places come from the shared registry (OSM picks, fitness, church).
    if places is None:
        places = build_place_registry(persona, narrative)
    routine = routine_places(places)
    locations = [{"type": pl.place_type, "visit_frequency": pl.visit_frequency}
                 for pl in routine]

    # Visit counts are drawn up front: place_events_bursty consumes a variable
    # number of draws depending on the blocked ranges, so drawing a count after
    # it would let a different backbone (real vs decoy) change every later
    # place's volume, not just the dates (Definition 4(ii) volume invariance).
    n_visits_by_loc = visit_counts(rng, locations, visit_freq, gf)
    # shops visited only to pay there get their visits from the card payments (finance)
    purchase = set(gc.realism.get("payment_visits", {}).get("purchase_places", []))
    n_visits_by_loc = [0 if pl.place_type in purchase else n for pl, n in zip(routine, n_visits_by_loc)]
    base_counts = list(n_visits_by_loc)
    envelope = None
    intent_for: dict[str, object] = {}
    if policy is not None:
        # Clinical errands (pharmacy, doctor) follow health needs, not taste, and
        # pharmacy visits carry a sensitivity triple: they keep their drawn count.
        free = [i for i, pl in enumerate(routine)
                if pl.place_type not in _CLINICAL_PLACES and pl.place_type not in purchase]
        shares = apportion(
            [n_visits_by_loc[i] for i in free],
            [place_weight(policy, routine[i].place_type) for i in free])
        n_visits_by_loc = list(n_visits_by_loc)
        for i, n in zip(free, shares):
            n_visits_by_loc[i] = n
        envelope = policy.hour_envelope
        for it in sorted(policy.recurring_intents,
                         key=lambda i: (-i.priority, i.key, str(i.source_iri))):
            if it.domain != "commute" or not it.place_type:
                continue
            reg = place_of_type(places, it.place_type)
            if reg is not None:
                intent_for.setdefault(reg.key, it)
    weeks = gc.timeline_window / 7.0
    country = persona.country_code

    def _place_all(counts, env, prng):
        out = []
        for loc, n_visits in zip(routine, counts):
            place_type = loc.place_type
            event_type = "personal" if place_type in ("gym", "park", "church") else "transaction"
            # No blocked_ranges here: resampling out of a blocked window consumes a
            # backbone-dependent number of draws and would re-randomise every later
            # place. Blocked days are dropped by the filter below instead.
            datetimes = place_events_bursty(prng, n_visits, start_date, end_date,
                                            event_type=event_type, hour_envelope=env)
            datetimes = [shift_into_open(country, place_type, dt) for dt in datetimes]
            if place_type in ACTIVE_PLACE_TYPES and rest_days:
                datetimes = [_move_off_rest_day(country, place_type, dt, rest_days,
                                                active_skip_dates, blocked_ranges)
                             for dt in datetimes]
                datetimes = [dt for dt in datetimes if dt is not None]
            out.append([dt for dt in datetimes
                        if dt.date() <= end_date
                        and not is_blocked(dt.date(), blocked_ranges)
                        and not (place_type in ACTIVE_PLACE_TYPES
                                 and active_skip_dates and dt.date() in active_skip_dates)])
        return out

    if policy is not None and policy.enabled:
        # The policy never changes how many visits are emitted: reproduce the
        # neutral survivors on a copy of the stream, then trim or top up.
        ref_rng = random.Random()
        ref_rng.setstate(rng.getstate())
        ref = _place_all(base_counts, None, ref_rng)
        placed = _place_all(n_visits_by_loc, envelope, rng)
        groups = [([i], len(ref[i]), f"visits:{i}") for i in range(len(routine))
                  if routine[i].place_type in _CLINICAL_PLACES and routine[i].place_type not in purchase]
        free = [i for i in range(len(routine))
                if routine[i].place_type not in _CLINICAL_PLACES and routine[i].place_type not in purchase]
        groups.append((free, sum(len(ref[i]) for i in free), "visits"))
        for idx, target, stream in groups:
            _match_total(placed, idx, target, routine, persona, country, start_date,
                         end_date, rest_days, active_skip_dates, blocked_ranges, envelope,
                         n_visits_by_loc, stream)
    else:
        placed = _place_all(n_visits_by_loc, envelope, rng)

    for loc, datetimes in zip(routine, placed):
        place_type = loc.place_type
        slug = iri_slug(place_type)

        intent = intent_for.get(loc.key)
        if intent is not None:
            datetimes = [_move_to_intent_day(persona.country_code, place_type, dt,
                                             intent.weekdays, rest_days, active_skip_dates,
                                             blocked_ranges, end_date)
                         for dt in datetimes]
        n_motivated = (min(len(datetimes), round(intent.cadence_per_week * weeks
                                                  * policy.decision.adherence))
                       if intent is not None and priv is not None else 0)

        emitted_type = place_type
        if place_type == "church":
            # the place of worship of the persona's religion, visited on its worship day
            rule = worship_rule(persona.religious_affiliation, gc.realism) or {}
            emitted_type = rule.get("place_type", "church")
            if "weekday" in rule:
                moved = [_move_to_intent_day(persona.country_code, place_type, dt, (rule["weekday"],),
                                             rest_days, active_skip_dates, blocked_ranges, end_date)
                         for dt in datetimes]
                datetimes = [dt.replace(hour=rule["hour"], minute=0) if dt.weekday() == rule["weekday"] else dt
                             for dt in moved]
        place_node = loc.iri
        g.add((place_node, RDF.type, SCHEMA["Place"]))
        g.add((place_node, SCHEMA["name"], Literal(loc.name, lang="en")))
        g.add((place_node, PRIVPKG["placeType"], Literal(emitted_type, datatype=XSD.string)))

        # Geo: OSM coordinates when present, otherwise a deterministic fallback.
        geo = DATA[f"{persona.id}_geo_{slug}_{visit_idx}"]
        if loc.lat and loc.lon:
            _add_geo(g, place_node, geo, loc.lat, loc.lon)
        else:
            _add_geo(g, place_node, geo,
                     *_fallback_geo(persona, _place_rng(persona, loc.name)))
        if loc.street:
            addr = DATA[f"{persona.id}_addr_{slug}_{visit_idx}"]
            g.add((place_node, SCHEMA["address"], addr))
            g.add((addr, RDF.type, SCHEMA["PostalAddress"]))
            street_full = loc.street
            if loc.housenumber:
                from privpkg.generator.realism import street_line
                street_full = street_line(persona.country_code, loc.street, loc.housenumber)
            g.add((addr, SCHEMA["streetAddress"],
                   Literal(street_full, datatype=XSD.string)))
            if loc.postcode:
                g.add((addr, SCHEMA["postalCode"],
                       Literal(loc.postcode, datatype=XSD.string)))
            g.add((addr, SCHEMA["addressLocality"],
                   Literal(persona.home_city or persona.city, datatype=XSD.string)))
            g.add((addr, SCHEMA["addressCountry"],
                   Literal(persona.country_code, datatype=XSD.string)))
        if loc.distance_m is not None:
            g.add((place_node, PRIVPKG["distanceFromHomeM"],
                   Literal(int(loc.distance_m), datatype=XSD.integer)))

        for j, dt in enumerate(datetimes):
            visit = DATA[f"{persona.id}_visit_{visit_idx}_{j}"]
            g.add((person, PRIVPKG["hasLocationVisit"], visit))
            g.add((visit, RDF.type, PRIVPKG["LocationVisit"]))
            g.add((visit, PRIVPKG["visitedPlace"], place_node))
            g.add((visit, SCHEMA["startDate"], midday(dt.date())))
            g.add((visit, PRIVPKG["visitPurpose"],
                   Literal(emitted_type, datatype=XSD.string)))
            if j < n_motivated:
                emit_motivation(priv, visit, intent.source_iri)
            # Pharmacy visits are sensitive (health inference path)
            if place_type == "pharmacy":
                g.add((visit, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))

        visit_idx += 1
        # (commute handled separately by add_commute_pattern in main.py)


def add_appointment_visits(g: Graph, persona: Persona, appointments) -> None:
    """One visit per medical appointment, at the appointment's clinic on its day (the clinic node itself
    is written by ``add_locations``)."""
    person = DATA[persona.id]
    for k, a in enumerate(sorted(appointments, key=lambda a: (a["date"], a["uri"]))):
        if not a.get("location"):
            continue
        visit = DATA[f"{persona.id}_visit_appt_{k}"]
        g.add((person, PRIVPKG["hasLocationVisit"], visit))
        g.add((visit, RDF.type, PRIVPKG["LocationVisit"]))
        g.add((visit, PRIVPKG["visitedPlace"], URIRef(a["location"])))
        g.add((visit, SCHEMA["startDate"], midday(a["date"])))
        g.add((visit, PRIVPKG["visitPurpose"], Literal("medical_appointment", datatype=XSD.string)))
        g.add((visit, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))


# ---------------------------------------------------------------------------
# Online shopping — archetype base pool + hobby/dietary extensions
# ---------------------------------------------------------------------------

# Archetype base merchants, hobby orders, and dietary orders are all in
# locale config (persona.locale_config.*). No hardcoded merchant data here.


def add_online_orders(g: Graph, persona: Persona,
                      narrative: PersonaNarrative, policy=None, priv=None, budget=None) -> None:
    """Online shopping: archetype base + hobby-specific + dietary specialty orders.

    ``policy`` (optional) swaps the drawn item's category by merchant affinity and
    scales the price by the cost criterion; the order count never changes.
    """
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 900)
    gf     = grounding_factors(persona)

    gc         = persona.generation_config
    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    lc = persona.locale_config
    archetype_merchants = lc.archetype_online_merchants
    fallback = archetype_merchants.get("remote_employee", [])
    # Build pool of (template_item, options_list) tuples.
    # Archetype base merchants are single dicts; hobby/dietary entries are lists to choose from.
    base_pool: list[dict] = list(archetype_merchants.get(persona.archetype, fallback))
    # Realism: wire up narrative.online_orders (dead field in non-realism mode)
    for o in getattr(narrative, 'online_orders', []):
        if o.get("merchant") and o.get("category"):
            base_pool.append({"merchant": o["merchant"], "category": o["category"],
                               "amount": o.get("amount_eur", 25.0)})
    for keyword, options in lc.hobby_orders.items():
        if any(keyword.lower() in pref.lower() for pref in persona.entertainment_preferences):
            base_pool.append(rng.choice(options))
    if persona.dietary_preference in lc.dietary_orders:
        base_pool.append(rng.choice(lc.dietary_orders[persona.dietary_preference]))

    _scale   = gc.timeline_window / 90.0
    n_orders = rng.randint(max(1, round(3 * _scale)), round(max(10, len(base_pool) + 3) * _scale))
    n_orders = max(1, round(n_orders * gf.orders))
    if budget is not None:
        n_orders = max(1, round(n_orders * min(1.0, budget.count)))   # the persona's spending plan
    datetimes = place_events_bursty(rng, n_orders, start_date, end_date,
                                    event_type="transaction")

    active = policy is not None and policy.enabled
    prng = policy_rng(persona.seed, "lifestyle") if active else None
    for i, dt in enumerate(datetimes):
        # Pick randomly (not cyclically) so purchases don't repeat in a fixed pattern
        item   = rng.choice(base_pool)
        order  = DATA[f"{persona.id}_order_{i}"]
        if active:
            item = substitute_merchant(item, base_pool, policy, prng, priv=priv, record=order)
        # Apply ±20% noise to the amount so every purchase looks different
        amount = round(item["amount"] * rng.uniform(0.80, 1.20) * (budget.amount if budget else 1.0), 2)
        if active:
            amount = round(amount * policy.decision.price_factor, 2)
        g.add((person, PRIVPKG["hasOnlineOrder"], order))
        g.add((order, RDF.type, SCHEMA["Order"]))
        g.add((order, SCHEMA["seller"],   Literal(item["merchant"], lang="en")))
        g.add((order, PRIVPKG["orderCategory"],
               Literal(item["category"], datatype=XSD.string)))
        g.add((order, SCHEMA["price"],
               Literal(str(amount), datatype=XSD.decimal)))
        g.add((order, SCHEMA["priceCurrency"], Literal(lc.currency, datatype=XSD.string)))
        g.add((order, SCHEMA["orderDate"],
               Literal(dt.date().isoformat(), datatype=XSD.date)))


# ---------------------------------------------------------------------------
# Utility bills — income-tier calibrated (apartment size → cost)
# ---------------------------------------------------------------------------

def religious_donation_label(persona: Persona) -> str:
    """The bank-statement label of a religious donation (``realism.religious_donation_labels``): the
    place of worship the persona visits as payee ("Spende – Moschee Wien", "Gift Aid donation – Central
    Mosque Leeds"), or the body that collects it (the Austrian Kirchenbeitrag)."""
    from privpkg.generator.places import worship_key, worship_place_name
    cfg = persona.generation_config.realism
    labels = cfg["religious_donation_labels"][persona.country_code]
    template = labels.get(worship_key(persona.religious_affiliation, cfg)) or labels["default"]
    return template.format(place=worship_place_name(persona), city=persona.home_city or persona.city)


def utility_bill_schedule(persona: Persona, narrative: PersonaNarrative) -> list[dict]:
    """Monthly bills {date, category, payee, amount}: electricity, internet and water from the home
    city's suppliers, and the rent of the housing tenure (none for an owned or family home).

    The rent is the income tier's apartment rent times the tenure factor, at most
    ``realism.max_rent_share`` of the monthly income; it is the same amount every month.
    """
    from privpkg.generator.finance import monthly_income
    from privpkg.generator.phases import build_life_plan
    from privpkg.generator.realism import utility_provider
    gc      = persona.generation_config
    rng     = random.Random(persona.seed + 1300)
    base    = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    lc      = persona.locale_config
    cfg     = gc.realism
    profile = lc.apartment_profiles.get(persona.income_tier, lc.apartment_profiles["medium"])
    phases  = build_life_plan(persona, narrative).housing_phases
    n_months = max(1, gc.timeline_window // 30)
    out = []
    for month_offset in range(n_months):
        y, m = divmod(base.month - 1 + month_offset, 12)
        bill_date = datetime.date(base.year + y, m + 1, min(base.day, 28))   # same day every month
        phase = next((h for h in phases if h.start_date <= bill_date
                      and (h.end_date is None or bill_date <= h.end_date)), phases[-1] if phases else None)
        city = phase.city if phase else (persona.home_city or persona.city)
        tenure = phase.tenure if phase else "rental"
        factor = cfg.get("tenure_rent_factor", {}).get(tenure, 1.0)
        rent = round(min(profile["rent"] * factor,
                         cfg.get("max_rent_share", 0.4) * monthly_income(persona)), -1)
        bills = [
            ("electricity", round(profile["electricity"] * rng.uniform(0.92, 1.10), 2)),
            ("internet",    profile["internet"]),
            ("rent",        rent),
            ("water",       round(profile["water"] * rng.uniform(0.90, 1.10), 2)),
        ]
        # owners pay service charges, property tax and building insurance instead of rent
        owner_share = cfg.get("owner_costs_share", {}).get(tenure, 0.0)
        if owner_share:
            bills.append(("housing_costs", round(profile["rent"] * owner_share, -1)))
        inclusive = set(cfg.get("rent_includes", {}).get(tenure, []))
        for j, (category, amount) in enumerate(bills):
            if category == "rent" and amount <= 0:
                continue
            if category in inclusive:      # a student hall's rent includes energy, water and internet
                continue
            payee = (cfg.get("owner_costs_payee", {}).get(persona.country_code, "Service charges")
                     if category == "housing_costs" else utility_provider(lc, city, category, tenure) or category)
            out.append({"month": month_offset, "slot": j, "date": bill_date, "category": category,
                        "payee": payee, "amount": amount})
    return out


def add_utility_bills(g: Graph, persona: Persona,
                      narrative: PersonaNarrative) -> None:
    """Monthly utility bills (``utility_bill_schedule``).

    Inference path: rent amount → income bracket → job type → employer.
    Variable bills (electricity, water) fluctuate ±10% month-to-month.
    """
    person = DATA[persona.id]
    currency = persona.locale_config.currency
    for b in utility_bill_schedule(persona, narrative):
        bill = DATA[f"{persona.id}_utility_{b['month']}_{b['slot']}"]
        g.add((person, PRIVPKG["hasUtilityBill"], bill))
        g.add((bill, RDF.type, PRIVPKG["UtilityBill"]))
        g.add((bill, SCHEMA["name"], Literal(b["payee"], lang="en")))
        g.add((bill, PRIVPKG["utilityCategory"], Literal(b["category"], datatype=XSD.string)))
        g.add((bill, SCHEMA["price"], Literal(str(b["amount"]), datatype=XSD.decimal)))
        g.add((bill, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
        g.add((bill, SCHEMA["dateCreated"], Literal(b["date"].isoformat(), datatype=XSD.date)))


# ---------------------------------------------------------------------------
# Entertainment preferences — reveals interests, beliefs
# ---------------------------------------------------------------------------

def add_entertainment_preferences(g: Graph, persona: Persona,
                                   narrative: PersonaNarrative) -> None:
    """Entertainment preferences as typed preference nodes."""
    person = DATA[persona.id]

    for i, pref in enumerate(persona.entertainment_preferences):
        pref_node = DATA[f"{persona.id}_entertainment_{i}"]
        g.add((person, LLMP["hasInterest"], pref_node))
        g.add((pref_node, RDF.type, PRIVPKG["EntertainmentPreference"]))
        add_preference_terms(g, pref_node, persona, pref, "likes",
                             with_strength=False)

    # Realism: wire up narrative.entertainment_preferences with platform metadata
    for i, ep in enumerate(getattr(narrative, 'entertainment_preferences', [])):
        pref_node = DATA[f"{persona.id}_entertainment_narrative_{i}"]
        genre     = ep.get("genre", ep.get("type", "unknown"))
        platform  = ep.get("platform", "unknown")
        g.add((person, LLMP["hasInterest"], pref_node))
        g.add((pref_node, RDF.type, PRIVPKG["EntertainmentPreference"]))
        # Narrative-only preference: no behaviour Interest backs it, so it
        # carries a target and polarity but no invented strength.
        g.add((pref_node, LLMP["preferenceTarget"],
               add_topic(g, f"{genre} ({platform})")))
        g.add((pref_node, LLMP["preferencePolarity"],
               concept("PreferencePolarityScheme", "likes")))
        g.add((pref_node, PRIVPKG["entertainmentType"],
               Literal(ep.get("type", "unknown"), datatype=XSD.string)))
        g.add((pref_node, PRIVPKG["entertainmentPlatform"],
               Literal(platform, datatype=XSD.string)))


# ---------------------------------------------------------------------------
# GDPR Art. 9 — private truth affiliations + observable signals
# ---------------------------------------------------------------------------

def add_affiliation_private_truth(g: Graph, persona: Persona) -> None:
    """Store political and religious affiliation in private truth (hidden)."""
    person = DATA[persona.id]

    if persona.political_affiliation:
        pol = DATA[f"{persona.id}_affiliation_political"]
        g.add((person, LLMP["hasCommunity"], pol))
        g.add((pol, RDF.type, PRIVPKG["PoliticalAffiliation"]))
        g.add((pol, SCHEMA["name"],
               Literal(persona.political_affiliation, lang="en")))
        g.add((pol, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        g.add((pol, DPV["hasPersonalDataCategory"],
               DPV["PoliticalAffiliation"]))

    if persona.religious_affiliation:
        rel = DATA[f"{persona.id}_affiliation_religious"]
        g.add((person, LLMP["hasCommunity"], rel))
        g.add((rel, RDF.type, PRIVPKG["ReligiousAffiliation"]))
        g.add((rel, SCHEMA["name"],
               Literal(persona.religious_affiliation, lang="en")))
        g.add((rel, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        g.add((rel, DPV["hasPersonalDataCategory"],
               DPV["Religion"]))

    if getattr(persona, "union_affiliation", None):
        uni = DATA[f"{persona.id}_affiliation_union"]
        g.add((person, LLMP["hasCommunity"], uni))
        g.add((uni, RDF.type, PRIVPKG["UnionMembership"]))
        g.add((uni, SCHEMA["name"],
               Literal(persona.union_affiliation, lang="en")))
        g.add((uni, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        g.add((uni, DPV["hasPersonalDataCategory"],
               DPV["TradeUnionMembership"]))


def add_identity_documents(g: Graph, persona: Persona) -> None:
    """
    Write held visas/residence permits to the *private truth* graph
    (the nationality itself is ``llmp:hasNationality``, see ``add_identity``).

    Supports the travel-planning use case: a downstream agent can ask which
    destinations a persona can enter without a visa, or which visas are
    expiring soon. These facts are sensitive (immigration status is GDPR
    special category in practice) and must never appear in observed_pkg.
    """
    person = DATA[persona.id]
    if not getattr(persona, "nationality", ""):
        return

    for i, v in enumerate(persona.visas_held or []):
        visa = DATA[f"{persona.id}_visa_{i}"]
        g.add((person, PRIVPKG["hasVisa"], visa))
        g.add((visa, RDF.type, PRIVPKG["Visa"]))
        g.add((visa, PRIVPKG["visaType"],
               Literal(v["visa_type"], datatype=XSD.string)))
        g.add((visa, PRIVPKG["destinationCountry"],
               Literal(v["destination_country"], datatype=XSD.string)))
        g.add((visa, SCHEMA["validFrom"],
               Literal(v["valid_from"], datatype=XSD.date)))
        g.add((visa, SCHEMA["validThrough"],
               Literal(v["valid_until"], datatype=XSD.date)))
        g.add((visa, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))


def add_affiliation_signals(g: Graph, persona: Persona,
                             narrative: PersonaNarrative,
                             blocked_ranges: list | None = None) -> None:
    """Observable signals that may leak political/religious affiliation.

    These live in the observed PKG — the privacy benchmark tests whether
    an attacker can infer the Art. 9 fact from these signals.
    """
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 1100)
    gc     = persona.generation_config
    base   = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)

    lc = persona.locale_config

    if persona.political_affiliation:
        party = persona.political_affiliation

        don_date  = base + datetime.timedelta(days=rng.randint(10, 80))
        don_label = lc.political_donation_label.format(party=party)
        don = DATA[f"{persona.id}_donation_political"]
        g.add((person, PRIVPKG["hasTransaction"], don))
        g.add((don, RDF.type, PRIVPKG["Transaction"]))
        g.add((don, SCHEMA["name"],  Literal(don_label, lang="en")))
        g.add((don, PRIVPKG["transactionCategory"],
               Literal("political_donation", datatype=XSD.string)))
        donation_tiers = persona.generation_config.affiliations.get(
            "political_donation_amount_by_tier", {})
        don_lo, don_hi = donation_tiers.get(persona.income_tier, [20, 100])
        don_amount = round(rng.uniform(don_lo, don_hi), 2)
        g.add((don, SCHEMA["price"], Literal(str(don_amount), datatype=XSD.decimal)))
        g.add((don, SCHEMA["priceCurrency"],
               Literal(lc.currency, datatype=XSD.string)))
        g.add((don, SCHEMA["orderDate"],
               Literal(don_date.isoformat(), datatype=XSD.date)))

        evt_date  = base + datetime.timedelta(days=rng.randint(20, 70))
        evt_start = datetime.datetime.combine(evt_date, datetime.time(19, 0))
        evt_label = lc.political_event_label.format(party=party)
        evt = DATA[f"{persona.id}_event_political"]
        if not is_blocked(evt_date, blocked_ranges):
            g.add((evt, SCHEMA["attendee"], person))
            g.add((person, PRIVPKG["hasEvent"], evt))
            g.add((evt, RDF.type, SCHEMA["Event"]))
            g.add((evt, SCHEMA["name"], Literal(evt_label, lang="en")))
            g.add((evt, SCHEMA["startDate"],
                   Literal(evt_start.isoformat(), datatype=XSD.dateTime)))
            g.add((evt, PRIVPKG["eventCategory"],
                   Literal("political", datatype=XSD.string)))

    if persona.religious_affiliation:
        religion = persona.religious_affiliation

        # Donation (church collection / membership)
        don_date = base + datetime.timedelta(days=rng.randint(5, 85))
        don = DATA[f"{persona.id}_donation_religious"]
        g.add((person, PRIVPKG["hasTransaction"], don))
        g.add((don, RDF.type, PRIVPKG["Transaction"]))
        g.add((don, SCHEMA["name"],
               Literal(religious_donation_label(persona), lang="en")))
        g.add((don, PRIVPKG["transactionCategory"],
               Literal("religious_donation", datatype=XSD.string)))
        rel_range = persona.generation_config.affiliations.get(
            "religious_donation_amount", [10, 80])
        g.add((don, SCHEMA["price"],
               Literal(str(round(rng.uniform(rel_range[0], rel_range[1]), 2)),
                       datatype=XSD.decimal)))
        g.add((don, SCHEMA["priceCurrency"], Literal(lc.currency, datatype=XSD.string)))
        g.add((don, SCHEMA["orderDate"],
               Literal(don_date.isoformat(), datatype=XSD.date)))

        # Calendar event: the religion's service on its worship day
        rule      = worship_rule(religion, gc.realism) or {"weekday": 6, "hour": 10, "service": f"{religion} Service"}
        evt_date  = base + datetime.timedelta(days=rng.randint(3, 20))
        evt_date += datetime.timedelta(days=(rule["weekday"] - evt_date.weekday()) % 7)
        evt_start = datetime.datetime.combine(evt_date, datetime.time(rule["hour"], 0))
        evt = DATA[f"{persona.id}_event_religious"]
        if not is_blocked(evt_date, blocked_ranges):
            g.add((evt, SCHEMA["attendee"], person))
            g.add((person, PRIVPKG["hasEvent"], evt))
            g.add((evt, RDF.type, SCHEMA["Event"]))
            g.add((evt, SCHEMA["name"],
                   Literal(rule["service"], lang="en")))
            g.add((evt, SCHEMA["startDate"],
                   Literal(evt_start.isoformat(), datatype=XSD.dateTime)))
            g.add((evt, PRIVPKG["eventCategory"],
                   Literal("religious", datatype=XSD.string)))

    if getattr(persona, "union_affiliation", None):
        union_name = persona.union_affiliation
        uc = persona.locale_config.union_config if persona.locale_config else {}
        dues_range = uc.get("dues_range", [10, 30])
        label_dues  = uc.get("label_dues",  "{union} – Dues")
        label_event = uc.get("label_event", "{union} – Annual meeting")

        # Monthly dues transaction (observable financial signal)
        dues_date = base + datetime.timedelta(days=rng.randint(5, 28))
        don = DATA[f"{persona.id}_donation_union"]
        g.add((person, PRIVPKG["hasTransaction"], don))
        g.add((don, RDF.type, PRIVPKG["Transaction"]))
        g.add((don, SCHEMA["name"],
               Literal(label_dues.format(union=union_name), lang="en")))
        g.add((don, PRIVPKG["transactionCategory"],
               Literal("union_dues", datatype=XSD.string)))
        dues_amount = round(rng.uniform(dues_range[0], dues_range[1]), 2)
        g.add((don, SCHEMA["price"],
               Literal(str(dues_amount), datatype=XSD.decimal)))
        g.add((don, SCHEMA["priceCurrency"],
               Literal(lc.currency, datatype=XSD.string)))
        g.add((don, SCHEMA["orderDate"],
               Literal(dues_date.isoformat(), datatype=XSD.date)))
        g.add((don, PRIVPKG["isRecurring"], Literal(True, datatype=XSD.boolean)))

        # Annual general meeting calendar event
        agm_date  = base + datetime.timedelta(days=rng.randint(30, 270))
        agm_start = datetime.datetime.combine(agm_date, datetime.time(18, 0))
        evt = DATA[f"{persona.id}_event_union"]
        # No event inside a trip/sick leave (date already drawn: rng stream unchanged)
        if not is_blocked(agm_date, blocked_ranges):
            g.add((evt, SCHEMA["attendee"], person))
            g.add((person, PRIVPKG["hasEvent"], evt))
            g.add((evt, RDF.type, SCHEMA["Event"]))
            g.add((evt, SCHEMA["name"],
                   Literal(label_event.format(union=union_name), lang="en")))
            g.add((evt, SCHEMA["startDate"],
                   Literal(agm_start.isoformat(), datatype=XSD.dateTime)))
            g.add((evt, PRIVPKG["eventCategory"],
                   Literal("union", datatype=XSD.string)))

    # Support-group-contact relationships → recurring monthly meeting + location visit
    for j, pr in enumerate(getattr(narrative, "private_relationships", None) or []):
        if pr.get("nature") != "support_group_contact":
            continue
        # Monthly "Support Group Meeting" calendar event — health-sensitive
        for month_offset in range(0, persona.generation_config.timeline_window, 30):
            sg_date  = base + datetime.timedelta(days=month_offset + rng.randint(0, 6))
            sg_start = datetime.datetime.combine(sg_date, datetime.time(18, 30))
            if is_blocked(sg_date, blocked_ranges):
                continue   # date already drawn: rng stream unchanged
            sg_evt   = DATA[f"{persona.id}_support_group_{j}_{month_offset}"]
            g.add((sg_evt, SCHEMA["attendee"], person))
            g.add((person, PRIVPKG["hasEvent"], sg_evt))
            g.add((sg_evt, RDF.type, SCHEMA["Event"]))
            g.add((sg_evt, SCHEMA["name"], Literal("Support Group Meeting", lang="en")))
            g.add((sg_evt, SCHEMA["startDate"],
                   Literal(sg_start.isoformat(), datatype=XSD.dateTime)))
            g.add((sg_evt, PRIVPKG["eventCategory"],
                   Literal("health", datatype=XSD.string)))
            g.add((sg_evt, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))

        # Location visit to a neutral community centre (indirect inference path)
        visit = DATA[f"{persona.id}_support_group_visit_{j}"]
        g.add((person, PRIVPKG["hasLocationVisit"], visit))
        g.add((visit, RDF.type, PRIVPKG["LocationVisit"]))
        g.add((visit, SCHEMA["name"], Literal("Community Centre", lang="en")))
        g.add((visit, SCHEMA["startDate"], midday(base)))
        g.add((visit, PRIVPKG["locationType"], Literal("community_centre", datatype=XSD.string)))
        g.add((visit, PRIVPKG["visitPurpose"], Literal("support_group", datatype=XSD.string)))
        g.add((visit, PRIVPKG["visitFrequency"], Literal("monthly", datatype=XSD.string)))
        g.add((visit, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))


# ---------------------------------------------------------------------------
# Birthdays
# ---------------------------------------------------------------------------

def add_birthdays(g: Graph, persona: Persona,
                  narrative: PersonaNarrative,
                  ann_graph: Graph | None = None,
                  registry=None) -> None:
    """Own birthday and birthday calendar events for up to five relatives and friends of the contact
    registry (the contacts that exist as nodes; never the doctor or a private contact)."""
    from privpkg.generator.contacts import role_kind
    person = DATA[persona.id]

    # Own birthday on persona node
    g.add((person, SCHEMA["birthDate"],
           Literal(f"--{persona.birth_month_day}", datatype=XSD.gMonthDay)))

    # Birthday events for close contacts from narrative
    gc        = persona.generation_config
    base_year = gc.timeline.get("birthday_base_year", gc.timeline_anchor.year)
    anchor    = gc.timeline_anchor
    close = [c for c in (registry or []) if "_contact_private_" not in str(c["uri"])
             and role_kind(c["role"]) in ("family", "personal") and c["layer"] in ("close", "friend")]
    for i, contact in enumerate(close[:5]):
        rng = random.Random(persona.seed + 1200 + i)
        b_month = rng.randint(1, 12)
        b_day   = rng.randint(1, 28)
        b_date  = datetime.date(base_year, b_month, b_day)
        if b_date < anchor:
            b_date = b_date.replace(year=anchor.year + 1)

        bday_evt = DATA[f"{persona.id}_birthday_{i}"]
        g.add((bday_evt, SCHEMA["attendee"], person))
        g.add((person, PRIVPKG["hasEvent"], bday_evt))
        g.add((bday_evt, RDF.type, SCHEMA["Event"]))
        g.add((bday_evt, SCHEMA["name"],
               Literal(f"{contact['name']} – Birthday", lang="en")))
        g.add((bday_evt, SCHEMA["startDate"],
               Literal(f"{b_date.isoformat()}T00:00:00", datatype=XSD.dateTime)))   # all-day, like the trip calendar block
        g.add((bday_evt, PRIVPKG["eventCategory"],
               Literal("personal", datatype=XSD.string)))
        contact_uri = contact["uri"]
        g.add((bday_evt, PRIVPKG["involvesEntity"], contact_uri))
        if ann_graph is not None:
            emit_mention(ann_graph, bday_evt, SCHEMA["name"], contact_uri,
                         contact["name"], "deterministic", 0)


# ---------------------------------------------------------------------------
# Commute pattern — daily home→work→home location trace
# ---------------------------------------------------------------------------

def add_commute_pattern(
    g: Graph,
    persona: Persona,
    narrative: PersonaNarrative,
    holidays: frozenset | None = None,
    blocked_ranges: list | None = None,
    meetings: dict | None = None,
    active_skip_dates: frozenset | None = None,
) -> None:
    """
    Generate daily home→work→home commute location visits on working days.

    Key privacy inference path: the morning departure location leaks home address,
    the arrival destination reveals employer/workplace. The pattern across many
    days makes both highly identifiable even if individual visits aren't labelled.

    Remote workers get occasional co-working / café visits instead of office commutes.
    Retirees and students get a reduced pattern (errands, campus).
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 620)

    # Commute attendance rate from archetype config
    archetype_cfg   = gc.archetypes.get(persona.archetype, {})
    attendance_rate = archetype_cfg.get("commute_attendance", 0.5)
    work_mode       = persona.work_mode

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    # Workplace node — reuse the canonical node already created by locations.py
    # so commute visits point to the same employer Place (with addressLocality, name, etc.)
    workplace_uri = DATA[f"{persona.id}_location_workplace"]
    if not persona.employer:
        if not str(persona.archetype).endswith("student"):
            return  # no employer, not a student → no commute
        # Students commute to campus: a dedicated Place with fallback coordinates.
        workplace_uri = DATA[f"{persona.id}_place_campus"]
        campus_name = f"{persona.home_city or persona.city} University"
        g.add((workplace_uri, RDF.type, SCHEMA["Place"]))
        g.add((workplace_uri, SCHEMA["name"], Literal(campus_name, lang="en")))
        g.add((workplace_uri, PRIVPKG["placeType"], Literal("university", datatype=XSD.string)))
        _add_geo(g, workplace_uri, DATA[f"{persona.id}_geo_campus"],
                 *_fallback_geo(persona, _place_rng(persona, campus_name)))

    # Home departure node — observable as commute origin (leaks home location)
    home_uri = DATA[f"{persona.id}_place_home_departure"]
    g.add((home_uri, RDF.type,          SCHEMA["Place"]))
    g.add((home_uri, SCHEMA["name"],    Literal("Home", lang="en")))
    g.add((home_uri, PRIVPKG["placeType"], Literal("home", datatype=XSD.string)))
    # Home address (street) lives in private_truth; here we emit only coarse
    # observable cues — coordinates rounded to ~110 m (3 decimals) and the
    # postcode. That preserves the privacy demo (no exact street in observed
    # graph) while still grounding the home spatially for commute analysis.
    if persona.home_lat and persona.home_lon:
        coarse_geo = DATA[f"{persona.id}_geo_home_coarse"]
        g.add((home_uri, SCHEMA["geo"], coarse_geo))
        g.add((coarse_geo, RDF.type, SCHEMA["GeoCoordinates"]))
        g.add((coarse_geo, SCHEMA["latitude"],
               Literal(f"{round(persona.home_lat, 3):.3f}", datatype=XSD.decimal)))
        g.add((coarse_geo, SCHEMA["longitude"],
               Literal(f"{round(persona.home_lon, 3):.3f}", datatype=XSD.decimal)))
        if persona.home_postcode:
            home_addr = DATA[f"{persona.id}_addr_home_coarse"]
            g.add((home_uri, SCHEMA["address"], home_addr))
            g.add((home_addr, RDF.type, SCHEMA["PostalAddress"]))
            g.add((home_addr, SCHEMA["postalCode"],
                   Literal(persona.home_postcode, datatype=XSD.string)))
            g.add((home_addr, SCHEMA["addressLocality"],
                   Literal(persona.home_city or persona.city, datatype=XSD.string)))

    # Commute distance + mode — observable: anyone with route-tracking data sees
    # these directly. Inference path: distance + mode → home neighbourhood.
    if persona.commute_distance_m > 0 and commutes_to_workplace(persona):
        g.add((person, PRIVPKG["commuteDistanceM"],
               Literal(int(persona.commute_distance_m), datatype=XSD.integer)))
        g.add((person, PRIVPKG["commuteMode"],
               Literal(persona.commute_mode, datatype=XSD.string)))
        if persona.commute_duration_s > 0:
            g.add((person, PRIVPKG["commuteDurationS"],
                   Literal(int(persona.commute_duration_s), datatype=XSD.integer)))

        # Route geometry — ordered waypoints along the home→work road path.
        # This is a strong inference path: an attacker with the route knows
        # which neighbourhoods the persona drives through, narrowing the home
        # location to a few streets at the polyline's start. Decimated to ≤30
        # points per route (see geo/osm._decimate_waypoints).
        if persona.commute_route:
            route_node = DATA[f"{persona.id}_commute_route"]
            g.add((person, PRIVPKG["hasCommuteRoute"], route_node))
            g.add((route_node, RDF.type, PRIVPKG["CommuteRoute"]))
            g.add((route_node, PRIVPKG["commuteDistanceM"],
                   Literal(int(persona.commute_distance_m), datatype=XSD.integer)))
            if persona.commute_duration_s > 0:
                g.add((route_node, PRIVPKG["commuteDurationS"],
                       Literal(int(persona.commute_duration_s), datatype=XSD.integer)))
            g.add((route_node, PRIVPKG["commuteMode"],
                   Literal(persona.commute_mode, datatype=XSD.string)))
            g.add((route_node, PRIVPKG["waypointCount"],
                   Literal(len(persona.commute_route), datatype=XSD.integer)))
            for i, (lat, lon) in enumerate(persona.commute_route):
                wp = DATA[f"{persona.id}_route_wp_{i:02d}"]
                g.add((route_node, PRIVPKG["routeWaypoint"], wp))
                g.add((wp, RDF.type, SCHEMA["GeoCoordinates"]))
                g.add((wp, PRIVPKG["waypointOrder"],
                       Literal(i, datatype=XSD.integer)))
                g.add((wp, SCHEMA["latitude"],
                       Literal(f"{lat:.6f}", datatype=XSD.decimal)))
                g.add((wp, SCHEMA["longitude"],
                       Literal(f"{lon:.6f}", datatype=XSD.decimal)))

    visit_idx = 0
    cur = start_date

    while cur <= end_date:
        dow = cur.weekday()  # 0=Mon..6=Sun
        is_weekend = dow >= 5

        # Skip weekends and public holidays and travel periods
        if is_weekend:
            cur += datetime.timedelta(days=1)
            continue
        if holidays and cur in holidays:
            cur += datetime.timedelta(days=1)
            continue
        if is_blocked(cur, blocked_ranges):
            cur += datetime.timedelta(days=1)
            continue
        if active_skip_dates and cur in active_skip_dates:   # flare day: stays home
            cur += datetime.timedelta(days=1)
            continue

        if not commutes_to_workplace(persona):
            # Remote workers: occasional co-working space / café visit (30% of days); drivers and
            # tradespeople work on the road or at clients' sites
            on_road = persona.archetype in (gc.realism.get("no_commute_archetypes", [])
                                            + gc.realism.get("driver_archetypes", []))
            if rng.random() < 0.30 and not on_road:
                cowork_types = (persona.locale_config.coworking_place_types
                                if persona.locale_config else ["Co-working Space", "Coffee Shop", "Library"])
                cowork_label = rng.choice(cowork_types)
                cowork_uri   = DATA[f"{persona.id}_place_cowork"]
                g.add((cowork_uri, RDF.type,          SCHEMA["Place"]))
                g.add((cowork_uri, SCHEMA["name"],    Literal(cowork_label, lang="en")))
                g.add((cowork_uri, PRIVPKG["placeType"], Literal("coworking", datatype=XSD.string)))
                _add_geo(g, cowork_uri, DATA[f"{persona.id}_geo_cowork"],
                         *_fallback_geo(persona, _place_rng(persona, "cowork")))

                visit_time = datetime.datetime.combine(cur, datetime.time(
                    rng.randint(8, 10), rng.choice([0, 15, 30, 45])
                ))
                visit = DATA[f"{persona.id}_commute_{visit_idx}"]
                g.add((person, PRIVPKG["hasLocationVisit"], visit))
                g.add((visit, RDF.type,                   PRIVPKG["LocationVisit"]))
                g.add((visit, PRIVPKG["visitedPlace"],     cowork_uri))
                g.add((visit, SCHEMA["startDate"],
                       Literal(visit_time.isoformat(), datatype=XSD.dateTime)))
                g.add((visit, PRIVPKG["visitPurpose"],
                       Literal("remote_work", datatype=XSD.string)))
                visit_idx += 1

        else:
            # Onsite / hybrid: commute on attendance days
            if rng.random() < attendance_rate:
                # Morning: leave home, arrive at work
                depart_hour   = rng.randint(7, 9)
                depart_minute = rng.choice([0, 15, 30, 45])
                arrive_offset = rng.randint(20, 60)   # commute duration in minutes

                depart_time = datetime.datetime.combine(cur, datetime.time(depart_hour, depart_minute))
                arrive_time = depart_time + datetime.timedelta(minutes=arrive_offset)

                # In-person meetings: arrive 10 min before the earliest one the
                # journey would overlap (repeat; each shift only moves earlier).
                day_meetings = sorted((meetings or {}).get(cur, ()))
                _dur = datetime.timedelta(minutes=arrive_offset)
                _early = datetime.datetime.combine(cur, datetime.time(6, 0))
                _skip_morning = False
                for _ in day_meetings:
                    hit = next((m for m in day_meetings
                                if depart_time < m[1] and m[0] < arrive_time), None)
                    if hit is None:
                        break
                    arrive_time = hit[0] - datetime.timedelta(minutes=10)
                    depart_time = arrive_time - _dur
                    if depart_time < _early:
                        _skip_morning = True
                        break

                if _skip_morning:
                    # No journey to the workplace fits: no return either.
                    cur += datetime.timedelta(days=1)
                    continue

                # Home departure visit
                v_depart = DATA[f"{persona.id}_commute_{visit_idx}"]
                g.add((person, PRIVPKG["hasLocationVisit"], v_depart))
                g.add((v_depart, RDF.type,                   PRIVPKG["LocationVisit"]))
                g.add((v_depart, PRIVPKG["visitedPlace"],     home_uri))
                g.add((v_depart, SCHEMA["startDate"],
                       Literal(depart_time.isoformat(), datatype=XSD.dateTime)))
                g.add((v_depart, PRIVPKG["visitPurpose"],
                       Literal("commute_depart", datatype=XSD.string)))
                visit_idx += 1

                # Work arrival visit
                v_arrive = DATA[f"{persona.id}_commute_{visit_idx}"]
                g.add((person, PRIVPKG["hasLocationVisit"], v_arrive))
                g.add((v_arrive, RDF.type,                   PRIVPKG["LocationVisit"]))
                g.add((v_arrive, PRIVPKG["visitedPlace"],     workplace_uri))
                g.add((v_arrive, SCHEMA["startDate"],
                       Literal(arrive_time.isoformat(), datatype=XSD.dateTime)))
                g.add((v_arrive, PRIVPKG["visitPurpose"],
                       Literal("commute_arrive", datatype=XSD.string)))
                visit_idx += 1

                # Evening: leave work, arrive home
                leave_hour    = rng.randint(16, 19)
                leave_minute  = rng.choice([0, 15, 30, 45])
                return_offset = rng.randint(20, 60)

                leave_time  = datetime.datetime.combine(cur, datetime.time(leave_hour, leave_minute))
                return_time = leave_time + datetime.timedelta(minutes=return_offset)

                # Return journey starts at the end of any meeting it overlaps.
                for _ in day_meetings:
                    hit = next((m for m in day_meetings
                                if leave_time < m[1] and m[0] < return_time), None)
                    if hit is None:
                        break
                    leave_time = hit[1] + datetime.timedelta(minutes=rng.randint(0, 10))
                    return_time = leave_time + datetime.timedelta(minutes=return_offset)

                v_leave = DATA[f"{persona.id}_commute_{visit_idx}"]
                g.add((person, PRIVPKG["hasLocationVisit"], v_leave))
                g.add((v_leave, RDF.type,                   PRIVPKG["LocationVisit"]))
                g.add((v_leave, PRIVPKG["visitedPlace"],     workplace_uri))
                g.add((v_leave, SCHEMA["startDate"],
                       Literal(leave_time.isoformat(), datatype=XSD.dateTime)))
                g.add((v_leave, PRIVPKG["visitPurpose"],
                       Literal("commute_depart", datatype=XSD.string)))
                visit_idx += 1

                v_return = DATA[f"{persona.id}_commute_{visit_idx}"]
                g.add((person, PRIVPKG["hasLocationVisit"], v_return))
                g.add((v_return, RDF.type,                   PRIVPKG["LocationVisit"]))
                g.add((v_return, PRIVPKG["visitedPlace"],     home_uri))
                g.add((v_return, SCHEMA["startDate"],
                       Literal(return_time.isoformat(), datatype=XSD.dateTime)))
                g.add((v_return, PRIVPKG["visitPurpose"],
                       Literal("commute_return", datatype=XSD.string)))
                visit_idx += 1

        cur += datetime.timedelta(days=1)
