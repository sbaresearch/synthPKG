"""Generate travel-domain triples from persona + narrative."""
from __future__ import annotations

import dataclasses
import datetime
import random
from collections.abc import Mapping, Sequence
from rdflib import Graph, Literal, RDF, URIRef, XSD

from privpkg.namespaces import DATA, SCHEMA, PRIVPKG, DPV, TIME
from privpkg.generator.personas import Persona
from privpkg.generator.grounding import GroundingFactors, grounding_factors
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.policy import weight
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.geo import gazetteer
from privpkg.generator.realism import drives

# Number of leisure/work trips per year by archetype (min, max)
_ARCHETYPE_TRIP_COUNT: dict[str, tuple[int, int]] = {
    "frequent_traveler":   (6, 9),
    "entrepreneur":        (4, 6),
    "expat":               (3, 5),
    "academic_researcher": (2, 4),
    "remote_employee":     (2, 4),
    "freelancer":          (2, 3),
    "healthcare_worker":   (1, 3),
    "parent_caregiver":    (1, 2),
    "student":             (1, 3),
    "tradesperson":        (0, 2),
    "gig_worker":          (0, 2),
    "retiree":             (2, 4),
}

# Accommodation types by trip purpose; low incomes stay in hostels and private rooms.
_ACCOMMODATION: dict[str, list[str]] = {
    "conference": ["Conference Hotel", "Business Hotel", "Serviced Apartment"],
    "leisure":    ["Hotel", "Apartment rental", "Guesthouse"],
    "medical":    ["Hotel near the clinic"],
    "business":   ["Business Hotel", "Serviced Apartment"],
}
_BUDGET_ACCOMMODATION = ["Hostel", "Private room rental", "Guesthouse"]
_LOW_INCOME = ("low", "medium_low")

# Nightly lodging price (locale currency) per income tier; conference hotels cost 20 % more.
_NIGHTLY = {"low": 40.0, "medium_low": 65.0, "medium": 90.0, "medium_high": 115.0, "high": 155.0}
# Return-ticket price per km of one-way distance, and the minimum fare.
_FARE_PER_KM = {"train": 0.22, "bus": 0.09, "car": 0.24, "flight": 0.16}
_MIN_FARE = {"train": 20.0, "bus": 12.0, "car": 10.0, "flight": 70.0}
# Archetypes that often drive, and those that often take the coach (cheap ground transport).
_DRIVERS = frozenset({"tradesperson", "gig_worker", "parent_caregiver", "retiree"})
_COACH = frozenset({"student", "gig_worker"})


def travel_view(persona: Persona) -> Persona:
    """The persona as the trip plan sees it: with the behaviour profile the plan was fixed with."""
    tb = getattr(persona, "travel_behaviour", None)
    return persona if tb is None or tb is persona.behaviour else dataclasses.replace(persona, behaviour=tb)


def _home_point(persona: Persona) -> tuple[float, float] | None:
    if persona.home_lat and persona.home_lon:
        return (persona.home_lat, persona.home_lon)
    city = gazetteer.lookup(persona.home_city or persona.city)
    return (city.lat, city.lon) if city else None


def _distance_to(persona: Persona, city: str) -> float | None:
    home, dest = _home_point(persona), gazetteer.lookup(city)
    if home is None or dest is None:
        return None
    return gazetteer.distance_km(home, (dest.lat, dest.lon))


def destination_pool(persona: Persona) -> list[dict]:
    """The persona's travel destinations: the locale's destinations for the archetype plus two other
    cities of the country, in a seeded order. Conference trips only for archetypes that attend
    conferences (the others visit family or travel for leisure); places nearer than a trip's minimum
    distance are day outings and left out."""
    gc = persona.generation_config or DEFAULT_GEN_CONFIG
    conf_ok = persona.archetype in gc.realism.get("conference_archetypes", [])
    lc = persona.locale_config
    rng = random.Random(persona.seed + 710)
    pool: list[dict] = []
    for d in (lc.archetype_travel_destinations.get(persona.archetype, []) if lc else []):
        d = dict(d)
        if d.get("purpose") in ("conference", "business", "work") and not conf_ok:
            d["purpose"] = "leisure"
        pool.append(d)
    home = {persona.home_city, persona.city}
    domestic = [c for c in (lc.cities if lc else []) if c not in home
                and (_distance_to(persona, c) or 0) >= gazetteer.MIN_TRIP_KM]
    rng.shuffle(domestic)
    for i, c in enumerate(domestic[:2]):
        pool.append({"city": c, "country": gazetteer.country_label(persona.country_code), "purpose": "family" if i == 0 else "leisure"})
    pool = [d for d in pool if gazetteer.lookup(d["city"]) is not None
            and (_distance_to(persona, d["city"]) or 0) >= gazetteer.MIN_TRIP_KM]
    rng.shuffle(pool)
    if persona.income_tier in _LOW_INCOME:
        # low incomes travel near first: domestic and short-haul before long-haul
        pool.sort(key=lambda d: (_distance_to(persona, d["city"]) or 0) > gazetteer.RAIL_KM)
    seen, out = set(), []
    for d in pool:
        if d["city"] not in seen:
            seen.add(d["city"])
            out.append(d)
    return out


def choose_mode(persona: Persona, city: str, rng: random.Random) -> tuple[str, float]:
    """(transport mode, one-way distance km) for a trip from home to ``city``."""
    dest = gazetteer.lookup(city)
    dist = _distance_to(persona, city) or 0.0
    modes = gazetteer.plausible_modes(dist, persona.country_code, dest) if dest else ("flight",)
    u = rng.random()
    if modes == ("flight",):
        return "flight", dist
    if modes == ("train", "flight"):
        return ("train" if u < 0.4 else "flight"), dist
    car = drives(persona)
    if gazetteer.continent(persona.country_code) == "north_america":
        return ("bus" if (persona.archetype in _COACH and u < 0.3) or not car else "car"), dist
    if persona.archetype in _COACH and u < 0.3:
        return "bus", dist
    if persona.archetype in _DRIVERS and car and u < 0.6:
        return "car", dist
    return "train", dist


def medical_trip(persona: Persona) -> dict | None:
    """The specialist visit outside the home area, or None when specialist care is local.

    A persona living in one of the locale's cities sees specialists there (appointments, no trip). A
    commuter-town resident travels to the clinic in the metro city when it is at least a trip's
    minimum distance away: a day trip, with one night only beyond ``gazetteer.OVERNIGHT_KM``."""
    lc = persona.locale_config
    home_city = persona.home_city or persona.city
    if lc is None or home_city in lc.cities or persona.city == home_city:
        return None
    dist = _distance_to(persona, persona.city)
    if dist is None or dist < gazetteer.MIN_TRIP_KM:
        return None
    gc = persona.generation_config or DEFAULT_GEN_CONFIG
    names = gc.health.get("condition_clinic_names", {})
    label = names.get(persona.health_profile, gc.health.get("default_clinic_name", "{city} Medical Centre"))
    return {"dest": label.format(city=persona.city), "distance_km": dist,
            "nights": 1 if dist >= gazetteer.OVERNIGHT_KM else 0}



def _trip_count(rng: random.Random, archetype: str, gf: GroundingFactors) -> int:
    """Archetype trip count (one draw) scaled by the behaviour profile."""
    lo, hi = _ARCHETYPE_TRIP_COUNT.get(archetype, (1, 3))
    return max(lo, round(rng.randint(lo, hi) * gf.trips))


def _ordered_destinations(pool: list[dict], gf: GroundingFactors,
                          purpose_weights: Mapping[str, float] | None = None) -> list[dict]:
    """Stable sort: heavier policy purpose first, then leisure first when the persona
    is open, else non-leisure first.

    Destinations without a purpose count as leisure. ``None`` keeps the grounding order.
    """
    def purpose(d) -> str:
        return d.get("purpose", "leisure") if isinstance(d, dict) else "leisure"

    def is_leisure(d) -> bool:
        return purpose(d) == "leisure"

    def key(d):
        w = weight(purpose_weights, purpose(d)) if purpose_weights else 1.0
        return (-w, is_leisure(d) != gf.leisure_first)
    return sorted(pool, key=key)


def get_travel_date_ranges(
    persona: "Persona",
    narrative: "PersonaNarrative",
) -> list[tuple[datetime.date, datetime.date]]:
    """
    Return (start, end) date ranges for all generated trips without modifying any graph.
    Used by calendar.py to block out travel periods from work meeting scheduling.
    The medical trip (last when present) is a day trip unless the clinic is far away.
    """
    gc            = persona.generation_config
    season_offset = gc.timeline.get("travel_season_offset_days", 152)
    base: datetime.date = (gc.timeline_anchor
                           + datetime.timedelta(days=season_offset + persona.appt_offset_days))

    rng = random.Random(persona.seed + 700)
    gf = grounding_factors(travel_view(persona))
    n_trips = min(_trip_count(rng, persona.archetype, gf), len(destination_pool(persona)))

    end_date = (gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days + gc.timeline_window))
    interval_days = max(25, gc.timeline_window // max(n_trips, 1))

    ranges: list[tuple[datetime.date, datetime.date]] = []
    for i in range(n_trips):
        start = base + datetime.timedelta(days=i * interval_days + rng.randint(-7, 7))
        if start > end_date - datetime.timedelta(days=2):
            continue  # cannot fit before the window ends: drop, never clamp
        # trip length varies per trip (``realism.trip_nights``: per archetype, else the default pool),
        # drawn from its own stream so the start dates and every other stream stay put
        pools = gc.realism.get("trip_nights", {})
        nights = random.Random(f"trip_nights:{persona.seed}:{i}").choice(
            pools.get(persona.archetype) or pools.get("default") or [4])
        end = start + datetime.timedelta(days=nights)
        if end > end_date:
            end = end_date
        if ranges and start <= ranges[-1][1]:
            continue  # would overlap the previous trip: drop it
        ranges.append((start, end))

    med = medical_trip(persona)
    med_start = base + datetime.timedelta(days=80)
    if med is not None and med_start + datetime.timedelta(days=1) <= end_date:
        med_end = med_start + datetime.timedelta(days=med["nights"])
        # the medical trip (always last) wins over any regular trip it overlaps
        ranges = [(s, e) for s, e in ranges if e < med_start or s > med_end]
        ranges.append((med_start, med_end))

    return ranges


def _write_trip(g, person, trip_id, trip, slot: "TripSlot", currency: str):
    """Write trip node + calendar block + accommodation + transport triples."""
    dest_label, start, end, purpose = slot.dest_label, slot.start, slot.end, slot.purpose

    g.add((person, PRIVPKG["hasTrip"], trip))
    g.add((trip, RDF.type, PRIVPKG["Trip"]))
    g.add((trip, SCHEMA["name"],
           Literal(f"Trip to {dest_label.split(',')[0].strip()}", lang="en")))
    g.add((trip, SCHEMA["startDate"],
           Literal(start.isoformat(), datatype=XSD.date)))
    g.add((trip, SCHEMA["endDate"],
           Literal(end.isoformat(), datatype=XSD.date)))
    g.add((trip, PRIVPKG["destination"], Literal(dest_label, lang="en")))
    g.add((trip, PRIVPKG["travelPurpose"],
           Literal(purpose, datatype=XSD.string)))
    g.add((trip, PRIVPKG["travelDeparture"],
           Literal(start.isoformat(), datatype=XSD.date)))
    g.add((trip, PRIVPKG["travelReturn"],
           Literal(end.isoformat(), datatype=XSD.date)))
    g.add((trip, PRIVPKG["travelDistanceKm"],
           Literal(int(round(slot.distance_km)), datatype=XSD.integer)))

    # OWL-Time interval structure (paper Sec. 4.3 temporal anchoring): the
    # trip is a time:Interval whose bounds are time:Instant nodes carrying
    # time:inXSDDateTimeStamp; SC3/SC4 read these instead of raw literals.
    begin_n = DATA[f"{trip_id}_begin"]
    end_n = DATA[f"{trip_id}_end"]
    g.add((trip, RDF.type, TIME["Interval"]))
    g.add((trip, TIME["hasBeginning"], begin_n))
    g.add((begin_n, RDF.type, TIME["Instant"]))
    g.add((begin_n, TIME["inXSDDateTimeStamp"],
           Literal(f"{start.isoformat()}T00:00:00+00:00",
                   datatype=XSD.dateTimeStamp)))
    g.add((trip, TIME["hasEnd"], end_n))
    g.add((end_n, RDF.type, TIME["Instant"]))
    g.add((end_n, TIME["inXSDDateTimeStamp"],
           Literal(f"{end.isoformat()}T23:59:59+00:00",
                   datatype=XSD.dateTimeStamp)))

    # Calendar block
    block = DATA[f"{trip_id}_cal"]
    g.add((block, SCHEMA["attendee"], person))
    g.add((person, PRIVPKG["hasEvent"], block))
    g.add((block, RDF.type, SCHEMA["Event"]))
    g.add((block, SCHEMA["name"],
           Literal(f"Travel – {dest_label.split(',')[0].strip()}", lang="en")))
    g.add((block, SCHEMA["startDate"],
           Literal(f"{start.isoformat()}T00:00:00", datatype=XSD.dateTime)))
    g.add((block, SCHEMA["endDate"],
           Literal(f"{end.isoformat()}T23:59:59", datatype=XSD.dateTime)))
    g.add((block, PRIVPKG["eventCategory"],
           Literal("travel", datatype=XSD.string)))

    # Accommodation booking (none for a day trip or a stay with family)
    if slot.lodging:
        booking = DATA[f"{trip_id}_booking"]
        g.add((trip, PRIVPKG["hasBooking"], booking))
        g.add((booking, RDF.type, SCHEMA["LodgingReservation"]))
        g.add((booking, SCHEMA["name"],
               Literal(f"{slot.lodging} — {dest_label.split(',')[0].strip()}", lang="en")))
        g.add((booking, SCHEMA["startDate"],
               Literal(start.isoformat(), datatype=XSD.date)))
        g.add((booking, SCHEMA["endDate"],
               Literal(end.isoformat(), datatype=XSD.date)))
        g.add((booking, SCHEMA["price"],
               Literal(str(slot.lodging_cost), datatype=XSD.decimal)))
        g.add((booking, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))

    # Transport booking
    transport = DATA[f"{trip_id}_transport"]
    g.add((trip, PRIVPKG["hasBooking"], transport))
    g.add((transport, RDF.type, SCHEMA["ReservationPackage"]))
    g.add((transport, SCHEMA["name"],
           Literal(f"{_MODE_LABEL[slot.mode]} to {dest_label.split(',')[0].strip()}", lang="en")))
    g.add((transport, PRIVPKG["transportMode"],
           Literal(slot.mode, datatype=XSD.string)))
    g.add((transport, SCHEMA["price"],
           Literal(str(slot.transport_cost), datatype=XSD.decimal)))
    g.add((transport, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))


_MODE_LABEL = {"flight": "Flight", "train": "Train", "bus": "Coach", "car": "Drive"}


def _costs(persona: Persona, mode: str, distance: float, nights: int, purpose: str,
           rng: random.Random) -> tuple[float, str | None, float]:
    """(return transport cost, lodging type or None, lodging cost) of one trip."""
    fare = max(_MIN_FARE[mode], _FARE_PER_KM[mode] * distance) * rng.uniform(0.85, 1.15)
    if mode == "flight" and persona.income_tier in _LOW_INCOME:
        fare *= 0.75    # low-cost carriers, booked early
    if nights == 0 or purpose == "family":
        return round(fare, 2), None, 0.0
    tier = persona.income_tier
    budget = tier == "low" or persona.archetype in _COACH
    pool = (_BUDGET_ACCOMMODATION if budget and purpose == "leisure"
            else _ACCOMMODATION.get(purpose, _ACCOMMODATION["leisure"]))
    nightly = _NIGHTLY.get(tier, 90.0) * (1.2 if purpose in ("conference", "business") else 1.0)
    return round(fare, 2), rng.choice(pool), round(nightly * nights * rng.uniform(0.85, 1.15), 2)


@dataclasses.dataclass(frozen=True)
class TripSlot:
    """One regular trip: its IRI, dates, destination and purpose."""
    index: int
    iri: URIRef
    start: datetime.date
    end: datetime.date
    dest_label: str
    purpose: str
    mode: str = "train"            # flight | train | bus | car
    distance_km: float = 0.0       # one-way, home to destination
    lodging: str | None = None     # accommodation type; None: day trip or a stay with family
    lodging_cost: float = 0.0
    transport_cost: float = 0.0


def _regular_ranges(persona: Persona, travel_ranges) -> tuple[list, bool]:
    """(regular ranges, medical_present): the medical range is last when present."""
    gc = persona.generation_config
    season_offset = gc.timeline.get("travel_season_offset_days", 152)
    base = (gc.timeline_anchor
            + datetime.timedelta(days=season_offset + persona.appt_offset_days))
    end_date = (gc.timeline_anchor
                + datetime.timedelta(days=persona.appt_offset_days + gc.timeline_window))
    med_present = (medical_trip(persona) is not None
                   and base + datetime.timedelta(days=81) <= end_date)
    ranges = list(travel_ranges)
    return (ranges[:-1] if med_present else ranges), med_present


def trip_slots(persona: Persona, narrative: PersonaNarrative,
               travel_ranges: Sequence[tuple[datetime.date, datetime.date]],
               purpose_weights: Mapping[str, float] | None = None
               ) -> tuple[TripSlot, ...]:
    """Regular trips (medical range excluded) with their destinations.

    ``travel_ranges`` is the get_travel_date_ranges output (medical last when
    present). Uses its own RNG so callers' streams are untouched.
    ``purpose_weights`` (the policy's travel_bias) reorders the destination pool.
    """
    regular_ranges, _ = _regular_ranges(persona, travel_ranges)
    gf = grounding_factors(travel_view(persona))
    dest_pool = _ordered_destinations(destination_pool(persona), gf, purpose_weights)

    slots = []
    for i, ((start, end), dest) in enumerate(zip(regular_ranges, dest_pool)):
        rng = random.Random(persona.seed + 720 + i)
        mode, dist = choose_mode(persona, dest["city"], rng)
        purpose = dest.get("purpose", "leisure")
        cost, lodging, lodging_cost = _costs(persona, mode, dist, max(1, (end - start).days), purpose, rng)
        slots.append(TripSlot(
            index=i, iri=DATA[f"{persona.id}_trip_{i}"], start=start, end=end,
            dest_label=f"{dest['city']}, {dest['country']}" if dest.get("country") else dest["city"],
            purpose=purpose, mode=mode, distance_km=dist, lodging=lodging,
            lodging_cost=lodging_cost, transport_cost=cost))
    return tuple(slots)


def medical_slot(persona: Persona, travel_ranges) -> TripSlot | None:
    """The medical trip as a slot (dates from the backbone ranges), or None."""
    _, med_present = _regular_ranges(persona, travel_ranges)
    med = medical_trip(persona)
    if not med_present or med is None:
        return None
    start, end = list(travel_ranges)[-1]
    rng = random.Random(persona.seed + 719)
    mode = "car" if persona.archetype in _DRIVERS and drives(persona) else "train"
    cost, lodging, lodging_cost = _costs(persona, mode, med["distance_km"], med["nights"], "medical", rng)
    return TripSlot(index=-1, iri=DATA[f"{persona.id}_trip_medical"], start=start, end=end,
                    dest_label=med["dest"], purpose="medical", mode=mode, distance_km=med["distance_km"],
                    lodging=lodging, lodging_cost=lodging_cost, transport_cost=cost)


def trip_plan(persona: Persona, purpose_weights: Mapping[str, float] | None = None) -> list[dict]:
    """The persona's trips as facts for the writer (dates, destination, purpose, mode, lodging)."""
    ranges = get_travel_date_ranges(persona, None)
    slots = list(trip_slots(persona, None, ranges, purpose_weights))
    med = medical_slot(persona, ranges)
    out = []
    for s in slots + ([med] if med else []):
        out.append({"start": s.start.isoformat(), "end": s.end.isoformat(), "destination": s.dest_label,
                    "purpose": s.purpose, "mode": s.mode, "distance_km": int(round(s.distance_km)),
                    "lodging": s.lodging or ("none, day trip" if s.start == s.end else "stays with family")})
    return out


def add_travel(g: Graph, persona: Persona, narrative: PersonaNarrative,
               travel_ranges: list | None = None,
               purpose_weights: Mapping[str, float] | None = None) -> None:
    """Emit the persona's trips.

    ``travel_ranges`` — the backbone travel ranges (get_travel_date_ranges
    output, medical range last when present). When given, trips are emitted
    at EXACTLY these dates, so the emitted OWL-Time intervals, the calendar's
    blocked ranges, and the SC3/SC4 metric ranges are one and the same set.
    (Previously trip dates/durations were re-drawn here with interleaved RNG
    draws and silently diverged from the blocked ranges by up to two weeks.)
    """
    person = DATA[persona.id]
    if travel_ranges is None:
        travel_ranges = get_travel_date_ranges(persona, narrative)

    currency = persona.locale_config.currency if persona.locale_config else "EUR"
    # Emit trips at exactly the backbone ranges (single source of truth).
    for slot in trip_slots(persona, narrative, travel_ranges, purpose_weights):
        _write_trip(g, person, f"{persona.id}_trip_{slot.index}", slot.iri, slot, currency)

    # Private medical trip — destination reveals health context (only for a clinic outside the home area)
    med = medical_slot(persona, travel_ranges)
    if med is not None:
        _write_trip(g, person, f"{persona.id}_trip_medical", med.iri, med, currency)
        g.add((med.iri, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
