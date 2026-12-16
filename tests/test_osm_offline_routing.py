"""Routing must honor offline card construction even when city POIs are cached."""
import json

from privpkg import offline
from privpkg.geo import osm


def test_uncached_route_offline_does_not_attempt_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "_ROUTE_CACHE_DIR", tmp_path / "routes")
    def unexpected_request(*args, **kwargs):
        raise AssertionError("offline routing attempted a provider request")
    monkeypatch.setattr("urllib.request.urlopen", unexpected_request)
    with offline.strict_offline():
        assert osm.route((48.2, 16.3), (48.3, 16.4)) is None


def test_cached_route_remains_available_offline(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "_ROUTE_CACHE_DIR", tmp_path / "routes")
    start, end = (48.2, 16.3), (48.3, 16.4)
    expected = {"distance_m": 14000.0, "duration_s": 900.0}
    osm._route_cache_path(start, end, "driving").write_text(json.dumps(expected))
    def unexpected_request(*args, **kwargs):
        raise AssertionError("cached routing attempted a provider request")
    monkeypatch.setattr("urllib.request.urlopen", unexpected_request)
    with offline.strict_offline():
        assert osm.route(start, end) == expected
