"""OpenStreetMap-backed location grounding.

Each city is fetched once via Overpass and cached to .osm_cache/<city>_<country>.pkl.
Provides real residential addresses, workplaces, and amenity POIs (cafés, pharmacies,
gyms, supermarkets, clinics, restaurants) with real coordinates. Downstream modules
use these instead of free-form strings, so commute distances, walking radii, and
neighbourhood inference paths are geometrically meaningful.

Routing geometry (turn-by-turn paths) is intentionally NOT computed here — the
osmnx street graph download is heavy (~30 MB/city). Distance + commute mode +
nearby POIs are enough for the realism gain we want now.
"""
from __future__ import annotations

import math
import pickle
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


# Amenity tag groups we always fetch per city. Adding a tag here is the only
# change required to make a new POI category usable downstream.
DEFAULT_AMENITY_TAGS: dict[str, list[str]] = {
    "amenity": [
        "cafe", "restaurant", "fast_food", "bar", "pub",
        "pharmacy", "clinic", "doctors", "hospital", "dentist",
        "gym", "place_of_worship", "library", "cinema", "theatre",
        "school", "university", "kindergarten",
        "bank", "post_office", "bus_station",
    ],
    "shop": [
        "supermarket", "convenience", "bakery", "butcher",
        "clothes", "bookshop", "books",
    ],
    "leisure": ["fitness_centre", "park", "sports_centre", "swimming_pool"],
    "office": ["company", "it", "consulting", "research", "lawyer"],
    "tourism": ["hotel"],  # for nearby travel pickups
    "healthcare": ["doctor", "clinic", "centre", "physiotherapist"],
}


# Reasonable radius (metres) around a city centre to fetch POIs. Large cities
# are still covered well; small cities just yield fewer POIs (no error).
FETCH_RADIUS_M = 6000


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class POI:
    name: str
    amenity: str         # canonical tag value, e.g. "cafe", "supermarket"
    lat: float
    lon: float
    street: Optional[str] = None
    housenumber: Optional[str] = None
    postcode: Optional[str] = None

    def as_dict(self) -> dict:
        return {
            "name": self.name, "amenity": self.amenity,
            "lat": self.lat, "lon": self.lon,
            "street": self.street, "housenumber": self.housenumber,
            "postcode": self.postcode,
        }


@dataclass
class CityData:
    name: str
    country: str
    center: tuple[float, float]   # (lat, lon)
    # Residential addresses (buildings tagged residential / with addr:housenumber):
    residential: list[POI] = field(default_factory=list)
    # Workplaces — offices, universities, hospitals, large shops:
    workplaces: list[POI] = field(default_factory=list)
    # Other POIs keyed by amenity:
    pois: dict[str, list[POI]] = field(default_factory=dict)

    def count_summary(self) -> dict[str, int]:
        d = {"residential": len(self.residential),
             "workplaces": len(self.workplaces)}
        d.update({k: len(v) for k, v in self.pois.items()})
        return d


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def haversine_m(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    """Great-circle distance between two (lat, lon) points in metres."""
    lat1, lon1 = map(math.radians, p1)
    lat2, lon2 = map(math.radians, p2)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(a))


def commute_mode_for_distance(dist_m: float) -> str:
    """Heuristic transport mode from home→work distance.

    <2 km: walking. 2–8 km: bicycle / scooter. 8–25 km: public transit.
    >25 km: car (suburban / regional commuters).
    """
    if dist_m < 2000:
        return "walking"
    if dist_m < 8000:
        return "bicycle"
    if dist_m < 25000:
        return "public_transit"
    return "car"


# ---------------------------------------------------------------------------
# Network routing — real road distance via OSRM public API
# ---------------------------------------------------------------------------

_ROUTE_CACHE_DIR = Path(".osm_cache") / "routes"

# Read-only OSM data shipped with the repository (city pickles and OSRM routes); consulted after the working-dir cache.
_BUNDLED_CACHE_DIR = Path(__file__).resolve().parents[2] / "assets" / "osm_cache_mini"

_OSRM_BASE = "https://router.project-osrm.org/route/v1"


def _route_cache_path(p1: tuple[float, float], p2: tuple[float, float],
                       profile: str) -> Path:
    _ROUTE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = f"{profile}_{p1[0]:.5f}_{p1[1]:.5f}_{p2[0]:.5f}_{p2[1]:.5f}"
    return _ROUTE_CACHE_DIR / f"{key}.json"


def _decode_polyline(s: str, precision: int = 5) -> list[tuple[float, float]]:
    """Decode a Google encoded-polyline string into a list of (lat, lon).

    OSRM defaults to precision 5 (returned as polyline5). This implementation
    is the canonical Google algorithm — small, dependency-free.
    """
    coords: list[tuple[float, float]] = []
    index = lat = lng = 0
    factor = 10 ** precision
    while index < len(s):
        shift = result = 0
        while True:
            b = ord(s[index]) - 63
            index += 1
            result |= (b & 0x1f) << shift
            shift += 5
            if b < 0x20:
                break
        dlat = ~(result >> 1) if result & 1 else (result >> 1)
        lat += dlat

        shift = result = 0
        while True:
            b = ord(s[index]) - 63
            index += 1
            result |= (b & 0x1f) << shift
            shift += 5
            if b < 0x20:
                break
        dlng = ~(result >> 1) if result & 1 else (result >> 1)
        lng += dlng

        coords.append((lat / factor, lng / factor))
    return coords


def _decimate_waypoints(points: list[tuple[float, float]],
                         target: int = 30) -> list[tuple[float, float]]:
    """Reduce a dense waypoint list to ~target points, keeping endpoints."""
    if len(points) <= target:
        return points
    step = (len(points) - 1) / (target - 1)
    out = [points[round(i * step)] for i in range(target - 1)]
    out.append(points[-1])
    return out


def route(p1: tuple[float, float], p2: tuple[float, float],
          profile: str = "driving",
          with_geometry: bool = False) -> Optional[dict]:
    """Return real route distance + duration between two (lat, lon) points.

    Uses the OSRM public demo server (router.project-osrm.org). Each call is
    ~200 ms and the result is cached to disk forever — subsequent calls with
    the same endpoints return instantly. Returns None on network failure;
    callers should fall back to haversine.

    When `with_geometry=True`, the returned dict also includes `waypoints` —
    a decimated list of (lat, lon) tuples (~30 points) representing the
    actual route. Cached separately from the no-geometry call.

    profile: one of "driving", "walking", "cycling". OSRM's public server
    only supports "driving"; for walking/cycling we still call driving and
    return its distance (the underlying road network is the same).
    """
    import json as _json
    import urllib.error
    import urllib.request

    # Geometry queries use a separate cache file — the no-geometry hit doesn't
    # contain waypoints, so we can't satisfy a with_geometry request from it.
    cache_suffix = "_geom" if with_geometry else ""
    path = _route_cache_path(p1, p2, profile + cache_suffix)
    for candidate in (path, _BUNDLED_CACHE_DIR / "routes" / path.name):
        if candidate.exists():
            try:
                return _json.loads(candidate.read_text())
            except Exception:
                pass

    from privpkg import offline
    if offline.is_active():
        return None

    # OSRM uses lon,lat order in URLs.
    osrm_profile = "driving"   # public server only has driving
    overview = "full" if with_geometry else "false"
    url = (f"{_OSRM_BASE}/{osrm_profile}/"
           f"{p1[1]:.6f},{p1[0]:.6f};{p2[1]:.6f},{p2[0]:.6f}"
           f"?overview={overview}&geometries=polyline")
    try:
        with urllib.request.urlopen(url, timeout=15) as resp:
            data = _json.loads(resp.read())
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    if data.get("code") != "Ok" or not data.get("routes"):
        return None
    r = data["routes"][0]
    out: dict = {"distance_m": round(r["distance"], 1),
                 "duration_s": round(r["duration"], 1)}
    if with_geometry and r.get("geometry"):
        pts = _decode_polyline(r["geometry"])
        out["waypoints"] = _decimate_waypoints(pts, target=30)
    _atomic_write(path, _json.dumps(out).encode())
    return out


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

# Known city centres so we don't have to geocode (cheap lookup, no extra request).
# Lat/lon to centre the Overpass query around. Anything not listed is geocoded
# via osmnx.geocode_to_gdf on first use.
_KNOWN_CENTERS: dict[tuple[str, str], tuple[float, float]] = {
    ("Vienna",   "AT"): (48.2085, 16.3721),
    ("Graz",     "AT"): (47.0707, 15.4395),
    ("Salzburg", "AT"): (47.8095, 13.0550),
    ("Linz",     "AT"): (48.3069, 14.2858),
    ("Berlin",   "DE"): (52.5200, 13.4050),
    ("Munich",   "DE"): (48.1351, 11.5820),
    ("Hamburg",  "DE"): (53.5511,  9.9937),
    ("London",   "GB"): (51.5074, -0.1278),
    ("Paris",    "FR"): (48.8566,  2.3522),
    ("New York", "US"): (40.7128, -74.0060),
    ("Boston",   "US"): (42.3601, -71.0589),
    ("San Francisco", "US"): (37.7749, -122.4194),
    # AT
    ("Innsbruck", "AT"): (47.2692, 11.4041),
    ("Klagenfurt", "AT"): (46.6247, 14.3050),
    ("Villach", "AT"): (46.6111, 13.8558),
    ("Wels", "AT"): (48.1575, 14.0289),
    ("Sankt Pölten", "AT"): (48.2047, 15.6256),
    ("Dornbirn", "AT"): (47.4125, 9.7417),
    # DE
    ("Frankfurt", "DE"): (50.1109, 8.6821),
    ("Cologne", "DE"): (50.9375, 6.9603),
    ("Stuttgart", "DE"): (48.7758, 9.1829),
    ("Düsseldorf", "DE"): (51.2277, 6.7735),
    ("Leipzig", "DE"): (51.3397, 12.3731),
    ("Dortmund", "DE"): (51.5136, 7.4653),
    ("Essen", "DE"): (51.4556, 7.0116),
    ("Dresden", "DE"): (51.0504, 13.7373),
    ("Bremen", "DE"): (53.0793, 8.8017),
    # FR
    ("Lyon", "FR"): (45.7640, 4.8357),
    ("Marseille", "FR"): (43.2965, 5.3698),
    ("Toulouse", "FR"): (43.6047, 1.4442),
    ("Nice", "FR"): (43.7102, 7.2620),
    ("Nantes", "FR"): (47.2184, -1.5536),
    ("Strasbourg", "FR"): (48.5734, 7.7521),
    ("Montpellier", "FR"): (43.6108, 3.8767),
    ("Bordeaux", "FR"): (44.8378, -0.5792),
    ("Lille", "FR"): (50.6292, 3.0573),
    # GB
    ("Manchester", "GB"): (53.4808, -2.2426),
    ("Birmingham", "GB"): (52.4862, -1.8904),
    ("Leeds", "GB"): (53.8008, -1.5491),
    ("Glasgow", "GB"): (55.8642, -4.2518),
    ("Liverpool", "GB"): (53.4084, -2.9916),
    ("Bristol", "GB"): (51.4545, -2.5879),
    ("Edinburgh", "GB"): (55.9533, -3.1883),
    ("Cardiff", "GB"): (51.4816, -3.1791),
    ("Sheffield", "GB"): (53.3811, -1.4701),
    ("Newcastle", "GB"): (54.9783, -1.6178),
    ("Nottingham", "GB"): (52.9548, -1.1581),
    # Commuter town: Nominatim's top hit is a point, so polygon geocoding fails.
    ("Brighton", "GB"): (50.8215, -0.1401),
    # US
    ("Los Angeles", "US"): (34.0522, -118.2437),
    ("Chicago", "US"): (41.8781, -87.6298),
    ("Houston", "US"): (29.7604, -95.3698),
    ("Phoenix", "US"): (33.4484, -112.0740),
    ("Philadelphia", "US"): (39.9526, -75.1652),
    ("San Antonio", "US"): (29.4241, -98.4936),
    ("San Diego", "US"): (32.7157, -117.1611),
    ("Dallas", "US"): (32.7767, -96.7970),
    ("San Jose", "US"): (37.3382, -121.8863),
    ("Austin", "US"): (30.2672, -97.7431),
    ("Seattle", "US"): (47.6062, -122.3321),
    ("Denver", "US"): (39.7392, -104.9903),
    ("Atlanta", "US"): (33.7490, -84.3880),
}


def _cache_path(city: str, country: str, cache_dir: Path) -> Path:
    safe = f"{city.replace(' ', '_')}_{country}"
    return cache_dir / f"{safe}.pkl"


def _resolve_center(city: str, country: str) -> tuple[float, float]:
    """Look up or geocode a city centre. Falls back to osmnx.geocode_to_gdf."""
    key = (city, country)
    if key in _KNOWN_CENTERS:
        return _KNOWN_CENTERS[key]
    import osmnx as ox
    query = f"{city}, {country}"
    try:
        gdf = ox.geocode_to_gdf(query)
    except TypeError:
        # Towns whose top Nominatim hit is a point, not a polygon (e.g. Brighton).
        return ox.geocode(query)
    if len(gdf) == 0:
        raise ValueError(f"Could not geocode {city}, {country}")
    geom = gdf.iloc[0].geometry.centroid
    return (geom.y, geom.x)


def _classify_workplace(row) -> Optional[str]:
    """Return a workplace category for an OSM feature, or None if not a workplace.

    Guards against pandas NaN values masquerading as truthy tags — only string
    values are treated as real OSM tag content.
    """
    office = row.get("office")
    if isinstance(office, str) and office:
        return f"office_{office}"
    amenity = row.get("amenity")
    if isinstance(amenity, str) and amenity in {"university", "hospital", "school"}:
        return amenity
    return None


def _atomic_write(path: Path, data: bytes) -> None:
    """Write a cache file so that a concurrent reader (another process, e.g. a pytest-xdist worker) sees either
    no file or the complete file, never a partial one: write a unique temp file, then rename it into place."""
    import os
    import tempfile
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_city(city: str, country: str,
              cache_dir: Path | str = ".osm_cache",
              force_refresh: bool = False) -> CityData:
    """Load (or fetch and cache) all OSM data needed for a city.

    First call hits Overpass and takes ~10–30 s for a mid-size city. Subsequent
    calls in the same process or future runs are instant (pickle load).
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _cache_path(city, country, cache_dir)
    if not force_refresh:
        for candidate in (path, _cache_path(city, country, _BUNDLED_CACHE_DIR)):
            if candidate.exists():
                with open(candidate, "rb") as f:
                    return pickle.load(f)

    from privpkg import offline
    if offline.is_active():  # fail fast: callers fall back to Faker addresses
        raise offline.OfflineViolation(f"strict-offline mode: no cached OSM data for {city}, {country}")

    import osmnx as ox

    center = _resolve_center(city, country)
    data = CityData(name=city, country=country, center=center)

    # Single Overpass query covering all amenity groups — much faster than
    # one query per tag.
    combined_tags = {k: v for k, v in DEFAULT_AMENITY_TAGS.items()}
    gdf = ox.features.features_from_point(center, tags=combined_tags,
                                          dist=FETCH_RADIUS_M)

    # Also fetch residential buildings with addr:housenumber. We restrict to
    # building=apartments / building=residential to get realistic home candidates.
    res_gdf = ox.features.features_from_point(
        center,
        tags={"building": ["apartments", "residential", "house", "detached", "semidetached_house"]},
        dist=FETCH_RADIUS_M,
    )

    # --- POI extraction ---
    def _point_of(geom):
        # OSM ways/relations come back as polygons → centroid; nodes as Points.
        try:
            if geom.geom_type == "Point":
                return geom.y, geom.x
            c = geom.centroid
            return c.y, c.x
        except Exception:
            return None

    def _row_to_poi(row, amenity_value: str) -> Optional[POI]:
        latlon = _point_of(row.geometry)
        if latlon is None:
            return None
        name = row.get("name")
        if not name or not isinstance(name, str):
            return None
        return POI(
            name=name.strip(),
            amenity=amenity_value,
            lat=latlon[0],
            lon=latlon[1],
            street=row.get("addr:street") if isinstance(row.get("addr:street"), str) else None,
            housenumber=row.get("addr:housenumber") if isinstance(row.get("addr:housenumber"), str) else None,
            postcode=row.get("addr:postcode") if isinstance(row.get("addr:postcode"), str) else None,
        )

    for _, row in gdf.iterrows():
        # Determine which amenity bucket this row falls into. Each row may have
        # multiple tag columns; we check in priority order.
        for tag_col in ("amenity", "shop", "leisure", "office", "tourism", "healthcare"):
            v = row.get(tag_col)
            if isinstance(v, str) and v in DEFAULT_AMENITY_TAGS.get(tag_col, []):
                poi = _row_to_poi(row, v)
                if poi is None:
                    continue
                data.pois.setdefault(v, []).append(poi)
                # If it's office-ish or institutional, also add to workplaces.
                wp = _classify_workplace(row)
                if wp:
                    poi_wp = POI(**{**poi.as_dict(), "amenity": wp})
                    data.workplaces.append(poi_wp)
                break  # one bucket per feature is enough

    # --- Residential extraction ---
    for _, row in res_gdf.iterrows():
        hn = row.get("addr:housenumber")
        st = row.get("addr:street")
        if not (isinstance(hn, str) and isinstance(st, str)):
            continue
        latlon = _point_of(row.geometry)
        if latlon is None:
            continue
        poi = POI(
            name=f"{st} {hn}",
            amenity="residential",
            lat=latlon[0],
            lon=latlon[1],
            street=st,
            housenumber=hn,
            postcode=row.get("addr:postcode") if isinstance(row.get("addr:postcode"), str) else None,
        )
        data.residential.append(poi)

    _atomic_write(path, pickle.dumps(data))

    return data


# ---------------------------------------------------------------------------
# Pickers — deterministic given a seeded RNG
# ---------------------------------------------------------------------------

def pick_home(city: CityData, rng: random.Random) -> POI:
    """Pick a residential address. Falls back to a synthetic centre point if the
    city has no addressed buildings (tiny/rural locations)."""
    if city.residential:
        return rng.choice(city.residential)
    # Fallback: centre point with no street info.
    return POI(name=f"{city.name} centre", amenity="residential",
               lat=city.center[0], lon=city.center[1])


def pick_workplace(city: CityData, rng: random.Random,
                   employer_name: Optional[str] = None,
                   employer_type: Optional[str] = None) -> POI:
    """Pick a workplace.

    If `employer_name` is given, look for a substring match (case-insensitive)
    in the full workplace pool — this works for famous employers that exist
    verbatim in OSM (e.g. "TU Wien", "Deloitte").

    Otherwise, pick from a pool filtered by `employer_type`:
      - "university" / "hospital" / "school": only matching institutions
      - everything else (company / consulting / startup / ...): only office_*
        features, so we don't accidentally route a software engineer into a
        kindergarten.
    """
    if employer_name:
        needle = employer_name.lower()
        if len(needle) >= 4:  # avoid spurious 2-letter substring hits
            for poi in city.workplaces:
                if poi.name and needle in poi.name.lower():
                    return poi
            for amenity in ("university", "hospital", "school"):
                for poi in city.pois.get(amenity, []):
                    if poi.name and needle in poi.name.lower():
                        return poi

    if employer_type == "university":
        pool = city.pois.get("university", [])
    elif employer_type == "hospital":
        # a hospital employer works at a hospital (a clinic only when the city has no hospital)
        pool = city.pois.get("hospital", []) or city.pois.get("clinic", [])
    elif employer_type == "school":
        pool = city.pois.get("school", [])
    else:
        # company / consulting / startup / freelance / self_employed: offices only
        pool = [p for p in city.workplaces if p.amenity.startswith("office_")]

    if pool:
        return rng.choice(pool)
    if city.workplaces:
        return rng.choice(city.workplaces)
    return POI(name="Office", amenity="office",
               lat=city.center[0] + 0.005, lon=city.center[1] + 0.005)


def find_nearby(city: CityData, home: POI, amenity: str,
                max_m: float = 1500.0, k: int = 3,
                rng: Optional[random.Random] = None) -> list[POI]:
    """Return up to k POIs of the given amenity within max_m metres of home.

    Picks are deterministic when rng is given. If fewer than k POIs fall within
    max_m, the radius is doubled once more before giving up (so small towns still
    get something).
    """
    candidates = city.pois.get(amenity, [])
    home_p = (home.lat, home.lon)
    in_range = [(haversine_m(home_p, (p.lat, p.lon)), p) for p in candidates]
    in_range = [(d, p) for d, p in in_range if d <= max_m]
    if len(in_range) < k:
        # widen
        in_range = [(haversine_m(home_p, (p.lat, p.lon)), p) for p in candidates]
        in_range = [(d, p) for d, p in in_range if d <= max_m * 2]
    in_range.sort(key=lambda x: x[0])
    top = in_range[: max(k * 3, 10)]
    if rng and len(top) > k:
        return [p for _, p in rng.sample(top, k)]
    return [p for _, p in top[:k]]
