"""Shared place registry: every semantic place of a persona, minted once.

The Backbone carries the registry so projections that mention a place (visits,
commute, spending, ...) agree on its IRI and attributes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from rdflib import URIRef

from privpkg.generator.iri import iri_slug
from privpkg.generator.locations import clinic_places
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.personas import Persona
from privpkg.namespaces import DATA


@dataclass(frozen=True)
class PlaceRef:
    key: str
    iri: URIRef
    name: str
    place_type: str
    lat: float | None = None
    lon: float | None = None
    street: str | None = None
    housenumber: str | None = None
    postcode: str | None = None
    distance_m: float | None = None
    visit_frequency: str = "regular"


# Map OSM amenity tag → the place_type label used by visit_freq config.
_AMENITY_TO_PLACE_TYPE: dict[str, str] = {
    "cafe": "cafe",
    "pharmacy": "pharmacy",
    "supermarket": "supermarket",
    "fitness_centre": "gym",
    "gym": "gym",
    "restaurant": "restaurant",
    "bakery": "bakery",
    "doctors": "doctor",
    "park": "park",
    "bank": "bank",
    "post_office": "post_office",
}


_CARE_KEYS = frozenset({"care", "doctors"})   # doctors: the GP practice is a care setting


def _routine_locations_from_persona(persona: Persona,
                                    narrative: PersonaNarrative) -> list[dict]:
    """Build routine-location list, preferring OSM picks over narrative strings.

    Each OSM POI carries (lat, lon, street, postcode). The first POI of each
    amenity is the persona's "regular" — full visit count. Additional POIs are
    "occasional" — ~30 % of the regular count. This keeps total triple counts
    realistic while expressing that people have favourites plus alternatives.
    """
    out: list[dict] = []
    nearby = getattr(persona, "nearby_pois", {}) or {}
    for amenity, pois in nearby.items():
        if amenity in _CARE_KEYS:
            continue     # hospitals and clinics are care settings, not routine places
        ptype = _AMENITY_TO_PLACE_TYPE.get(amenity, amenity)
        for i, p in enumerate(pois):
            out.append({
                "name": p["name"],
                "type": ptype,
                "lat": p["lat"], "lon": p["lon"],
                "street": p.get("street"), "housenumber": p.get("housenumber"),
                "postcode": p.get("postcode"),
                "distance_m": p.get("distance_m"),
                "visit_frequency": "regular" if i == 0 else "occasional",
            })

    if not out:
        # No OSM data — fall back to narrative-supplied string locations.
        out = list(narrative.routine_locations or [])
    return out


def _fitness_place_type(activity: str) -> str:
    """Map fitness activity name to semantic place type."""
    a = activity.lower()
    if "run" in a or "jog" in a or "walk" in a:
        return "park"
    if "swim" in a:
        return "pool"
    if "yoga" in a or "pilates" in a or "dance" in a:
        return "studio"
    return "gym"


def _routine_location_dicts(persona: Persona,
                            narrative: PersonaNarrative) -> list[dict]:
    # Start with OSM-grounded picks (real coordinates + street addresses).
    locations = _routine_locations_from_persona(persona, narrative)

    # Realism: wire up fitness_activities — add their locations only if OSM
    # did not already provide a gym / fitness_centre near home.
    existing_types = {l.get("type") for l in locations}
    for fa in getattr(narrative, "fitness_activities", []):
        fa_loc = fa.get("location", "")
        fa_type = _fitness_place_type(fa.get("activity", "gym"))
        if fa_loc and fa_type not in existing_types and \
           not any(l.get("name") == fa_loc for l in locations):
            locations.append({
                "name": fa_loc,
                "type": fa_type,
                "visit_frequency": f"{fa.get('frequency_per_week', 2)}x per week",
            })
    if persona.religious_affiliation:
        church_name = worship_place_name(persona)
        locations.append({"name": church_name, "type": "church",
                          "visit_frequency": "weekly"})
    return locations


_DENOMINATIONS = ("catholic", "protestant", "orthodox", "evangelical", "methodist", "latter-day", "other christian")


def worship_key(religion: str | None, cfg: dict) -> str:
    """The place key of a religion: its denomination for a church ("catholic", "other christian", ...),
    else the place type ("mosque", "church", ...); keys of ``realism.worship_place_names``."""
    from privpkg.generator.realism import worship_rule
    place_type = (worship_rule(religion, cfg) or {"place_type": "church"})["place_type"]
    r = (religion or "").lower()
    return next((k for k in _DENOMINATIONS if k in r), place_type) if place_type == "church" else place_type


def worship_place_name(persona: Persona) -> str:
    """The name of the persona's place of worship: the locale's label for the religion's place type
    (``realism.worship_place_names``), with the city."""
    from privpkg.generator.realism import worship_rule
    cfg = persona.generation_config.realism
    rule = worship_rule(persona.religious_affiliation, cfg) or {"place_type": "church"}
    names = cfg.get("worship_place_names", {}).get(persona.country_code, {})
    label = names.get(worship_key(persona.religious_affiliation, cfg)) or names.get(rule["place_type"])
    if not label:
        return (persona.locale_config.religious_place_name if persona.locale_config else "Local Church")
    return f"{label} {persona.home_city or persona.city}"


def build_place_registry(persona: Persona,
                         narrative: PersonaNarrative) -> tuple[PlaceRef, ...]:
    """Home, workplace, clinic, then routine places (OSM, fitness, church)."""
    pid = persona.id
    places = [PlaceRef("home_city", DATA[f"{pid}_location_home_city"],
                       persona.home_city or persona.city, "home")]
    if persona.employer:
        places.append(PlaceRef(
            "workplace", DATA[f"{pid}_location_workplace"], persona.employer,
            "workplace", lat=persona.work_lat or None, lon=persona.work_lon or None,
            street=persona.work_street, postcode=persona.work_postcode))
    for c in clinic_places(persona):
        places.append(PlaceRef(c["key"], c["iri"], c["name"], "clinic", lat=c["lat"], lon=c["lon"],
                               street=c["street"], postcode=c["postcode"]))
    for i, loc in enumerate(_routine_location_dicts(persona, narrative)):
        ptype = loc.get("type", "other")
        places.append(PlaceRef(
            f"routine_{i}", DATA[f"{pid}_place_{iri_slug(ptype)}_{i}"],
            loc["name"], ptype, lat=loc.get("lat"), lon=loc.get("lon"),
            street=loc.get("street"), housenumber=loc.get("housenumber"),
            postcode=loc.get("postcode"), distance_m=loc.get("distance_m"),
            visit_frequency=loc.get("visit_frequency", "regular")))
    return tuple(places)


def routine_places(places: Sequence[PlaceRef]) -> tuple[PlaceRef, ...]:
    return tuple(p for p in places if p.key.startswith("routine_"))


def clinic_for(places: Sequence[PlaceRef], specialty: str | None) -> PlaceRef | None:
    """The clinic of a specialty (schema.org key, "Neurologic"), else the GP practice."""
    if specialty:
        hit = next((p for p in places if p.key == f"clinic_{specialty}"), None)
        if hit is not None:
            return hit
    return next((p for p in places if p.key == "clinic"), None)


def clinic_iris(places: Sequence[PlaceRef]) -> dict:
    """Specialty (schema.org key) -> IRI of its clinic."""
    return {p.key[len("clinic_"):]: p.iri for p in places if p.key.startswith("clinic_")}


def place_of_type(places: Sequence[PlaceRef], place_type: str) -> PlaceRef | None:
    """First place of the type: the "regular" one."""
    return next((p for p in places if p.place_type == place_type), None)
