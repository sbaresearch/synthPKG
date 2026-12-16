"""City coordinates and the transport-mode rules for trips.

One source for the generator (travel.py picks the mode) and the coherence audit (checks it):
distance from the home to the destination, whether the trip crosses a sea or a continent, and
which modes are plausible for that distance.
"""
from __future__ import annotations

import dataclasses
import functools
import math
from pathlib import Path

import yaml

_PATH = Path(__file__).resolve().parent.parent / "config" / "gazetteer.yaml"

#: Thresholds of the mode rules (km).
MIN_TRIP_KM = 50          # nearer places are day outings, not trips with lodging
MIN_FLIGHT_KM = 300       # no flight below this unless the trip crosses a sea or a continent
RAIL_KM = 700             # Europe: ground transport up to here
FLIGHT_KM = 1100          # Europe: flight from here; train or flight in between
MAX_GROUND_KM = 1500      # no train, bus or car above this
US_DRIVE_KM = 500         # North America: drive (or bus) up to here, fly above
OVERNIGHT_KM = 150        # a visit nearer than this is a day trip (no lodging)

GROUND_MODES = ("train", "bus", "car")


@dataclasses.dataclass(frozen=True)
class City:
    name: str
    lat: float
    lon: float
    cc: str
    island: bool = False


@functools.lru_cache(maxsize=1)
def _data() -> dict:
    return yaml.safe_load(_PATH.read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def _index() -> dict[str, City]:
    out = {}
    for name, d in _data()["cities"].items():
        city = City(name, float(d["lat"]), float(d["lon"]), d["cc"], bool(d.get("island", False)))
        for key in [name, *d.get("aliases", [])]:
            out[key.casefold()] = city
    return out


def lookup(name: str | None) -> City | None:
    """The gazetteer city of a name ("Linz", "Lisbonne", "Lisbon, Portugal"), or None."""
    if not name:
        return None
    key = str(name).split(",")[0].strip().casefold()
    if key in _index():
        return _index()[key]
    # "Graz Neurology Centre": the longest city name the label starts with
    hits = [k for k in _index() if key.startswith(k + " ")]
    return _index()[max(hits, key=len)] if hits else None


def country_code(name: str) -> str | None:
    return _data()["country_names"].get(name)


def country_label(cc: str) -> str:
    """The country name the destination lists use for an ISO code ("UK" for GB)."""
    return next((n for n, c in _data()["country_names"].items() if c == cc), cc)


def continent(cc: str) -> str | None:
    return _data()["countries"].get(cc)


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def crossing(home_cc: str, dest: City) -> str:
    """'continent' (another continent), 'sea' (island, or GB <-> mainland without a Channel rail
    link) or 'none'."""
    if continent(home_cc) != continent(dest.cc):
        return "continent"
    if dest.island:
        return "sea"
    if (home_cc == "GB") != (dest.cc == "GB"):
        rail = {c.casefold() for c in _data()["channel_rail"]}
        return "none" if dest.name.casefold() in rail else "sea"
    return "none"


def plausible_modes(distance: float, home_cc: str, dest: City) -> tuple[str, ...]:
    """Transport modes that are plausible for a trip of ``distance`` km to ``dest``."""
    cross = crossing(home_cc, dest)
    if cross != "none":
        return ("flight",)
    if continent(home_cc) == "north_america":
        return GROUND_MODES if distance <= US_DRIVE_KM else ("flight",)
    if distance <= RAIL_KM:
        return GROUND_MODES
    if distance < FLIGHT_KM:
        return ("train", "flight")
    return ("flight",)


def mode_violation(mode: str, distance: float, home_cc: str, dest: City) -> str | None:
    """Why ``mode`` is implausible for this trip (None when it is plausible). Looser than
    ``plausible_modes``: it flags only clear errors (a short flight, a train to an island)."""
    cross = crossing(home_cc, dest)
    if mode == "flight" and cross == "none" and distance < MIN_FLIGHT_KM:
        return f"flight over {distance:.0f} km"
    if mode in GROUND_MODES and cross != "none":
        return f"{mode} across a {cross} to {dest.name}"
    if mode in GROUND_MODES and distance > MAX_GROUND_KM:
        return f"{mode} over {distance:.0f} km"
    return None
