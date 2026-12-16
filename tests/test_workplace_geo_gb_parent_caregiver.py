"""Regression: a GB parent_caregiver satellite-town commuter must have workplace coordinates.

The original case was seed 2026 (Brighton -> London) under the old base*1000+index persona seed; under
the hashed seed (task 28a) seed 2030 gives the same situation (Stockport -> Manchester).

Root cause: persona_001 is a regional commuter living in Brighton (satellite town of
London). osmnx.geocode_to_gdf("Brighton, GB") only accepts polygon hits and Nominatim's
top result is a point, so load_city raised TypeError, the whole OSM grounding was
dropped silently and the Ocado Technology workplace had no schema:geo / route.
Everything runs offline (osmnx is stubbed).
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.strict_osm

gpd = pytest.importorskip("geopandas")
ox = pytest.importorskip("osmnx")
from shapely.geometry import Point

from privpkg.generator import personas as personas_mod
from privpkg.generator.personas import PersonaFactory
from privpkg.geo import osm


def _features(center, tags, dist):
    lat, lon = center
    if "building" in tags:
        rows = [{"building": "house", "addr:street": "High Street", "addr:housenumber": str(i),
                 "addr:postcode": "BN1 1AA", "geometry": Point(lon + i * 1e-4, lat + i * 1e-4)}
                for i in range(1, 6)]
    else:
        rows = [{"office": "company", "name": f"Office {i}",
                 "geometry": Point(lon + i * 1e-3, lat + i * 1e-3)} for i in range(1, 6)]
        rows += [{"amenity": "cafe", "name": f"Cafe {i}",
                  "geometry": Point(lon + i * 1e-4, lat)} for i in range(1, 4)]
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


@pytest.fixture
def offline_osm(monkeypatch, tmp_path):
    """Nominatim polygon geocoding fails for towns (as for Brighton); point geocoding works."""
    def geocode_to_gdf(q, *a, **k):
        raise TypeError(f"Nominatim did not geocode query {q!r} to a geometry of type (Multi)Polygon.")
    monkeypatch.setattr(ox, "geocode_to_gdf", geocode_to_gdf)
    monkeypatch.setattr(ox, "geocode", lambda q, *a, **k: (50.8214626, -0.1400561))
    monkeypatch.setattr(ox.features, "features_from_point", _features)
    monkeypatch.setattr(personas_mod, "_CITY_CACHE", {})
    monkeypatch.delenv("SYNTHPKG_ALLOW_NO_OSM", raising=False)
    monkeypatch.chdir(tmp_path)          # private .osm_cache, no shared pickles


def _persona_001():
    return PersonaFactory(seed=2030, locale="GB").generate(archetype="parent_caregiver")


def test_town_center_falls_back_to_point_geocode(offline_osm):
    assert osm._resolve_center("Aldershot", "GB") == (50.8214626, -0.1400561)


def test_gb_parent_caregiver_workplace_has_geo(offline_osm):
    p = _persona_001()
    assert (p.city, p.home_city, p.employer, p.work_mode) == ("Manchester", "Stockport", "Capgemini UK", "hybrid")
    assert p.work_lat and p.work_lon
    assert p.commute_distance_m > 0
    from privpkg.generator.places import build_place_registry
    from types import SimpleNamespace
    wp = next(pl for pl in build_place_registry(p, SimpleNamespace(routine_locations=[], fitness_activities=[])) if pl.place_type == "workplace")
    assert wp.lat and wp.lon


def test_commuter_without_workplace_coordinates_fails_fast(offline_osm, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("overpass down")
    monkeypatch.setattr(osm, "load_city", boom)
    with pytest.raises(RuntimeError, match=r"persona_001.*workplace"):
        _persona_001()
