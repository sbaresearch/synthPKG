"""Regression: `synthpkg generate --strict-offline` must make no network attempt, even with an empty OSM cache.

Persona sampling (OSM grounding) runs before generate(), so the guard must be active from the start of the CLI call.
"""
import socket
import sys

from privpkg import offline


def test_strict_offline_generate_makes_no_network_attempts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # empty cwd: no .osm_cache, so a city load would go to Overpass
    attempts = []

    def spy_connect(self, address):
        attempts.append(("connect", address))
        raise OSError("network disabled by test")

    def spy_getaddrinfo(host, *args, **kwargs):
        attempts.append(("getaddrinfo", host))
        raise OSError("network disabled by test")

    # offline.activate() replaces these with the guard; the spies model what runs if the guard is not yet active
    monkeypatch.setattr(socket.socket, "connect", spy_connect)
    monkeypatch.setattr(socket, "getaddrinfo", spy_getaddrinfo)
    monkeypatch.setattr(sys, "argv", ["synthpkg", "generate", "-n", "1", "-a", "retiree", "-l", "AT", "--seed", "18",
                                      "--no-llm", "--strict-offline", "-o", str(tmp_path / "demo")])
    monkeypatch.setattr(offline, "_original_connect", spy_connect)
    monkeypatch.setattr(offline, "_original_getaddrinfo", spy_getaddrinfo)
    from privpkg.cli import main
    try:
        main()
    finally:
        offline.deactivate()
    assert attempts == []
    assert (tmp_path / "demo" / "observed_pkg.ttl").exists()
