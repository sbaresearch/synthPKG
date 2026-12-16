"""The OSM-missing skip hook must not mask real failures when the city's geodata is present."""
from __future__ import annotations

from tests.conftest import osm_geodata_missing

MSG = ("persona_001: onsite commuter has no workplace coordinates; OSM grounding failed "
       "[osm cache: Brighton_GB.pkl, London_GB.pkl] (set X=1)")


def test_missing_cache_is_skippable(tmp_path):
    assert osm_geodata_missing(MSG, tmp_path)


def test_partially_missing_cache_is_skippable(tmp_path):
    (tmp_path / "London_GB.pkl").write_bytes(b"")
    assert osm_geodata_missing(MSG, tmp_path)


def test_present_cache_is_a_real_failure(tmp_path):
    for n in ("Brighton_GB.pkl", "London_GB.pkl"):
        (tmp_path / n).write_bytes(b"")
    assert not osm_geodata_missing(MSG, tmp_path)


def test_untagged_or_unrelated_message_is_never_skipped(tmp_path):
    assert not osm_geodata_missing("OSM grounding failed", tmp_path)
    assert not osm_geodata_missing("something else [osm cache: A_GB.pkl]", tmp_path)

