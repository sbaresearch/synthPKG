"""The facts-invariance check: same facts and story keys on two trees -> exit 0; a changed fact -> exit 1."""
from __future__ import annotations

import json
from pathlib import Path

from scripts import check_facts_invariance as cfi

REPO = Path(__file__).resolve().parent.parent


def test_dump_has_facts_prompt_version_and_story_key(tmp_path):
    out = tmp_path / "head.json"
    cfi.dump_facts("synthpkg-2", out)
    dump = json.loads(out.read_text())
    assert sorted(dump) == ["AT_frequent_traveler/persona_001", "AT_student/persona_001"]
    for entry in dump.values():
        assert set(entry) == {"facts", "prompt_version", "story_key", "prompt_hash"}
        assert entry["story_key"].startswith("story_azure_")
        assert entry["facts"]["name"]


def test_identical_trees_exit_0(tmp_path):
    assert cfi.main(["--collection", "synthpkg-2", "--ref", str(REPO), "--out", str(tmp_path)]) == 0


def test_changed_fact_exits_1_naming_the_field(tmp_path, monkeypatch, capsys):
    real = cfi.persona_facts
    monkeypatch.setattr(cfi, "persona_facts", lambda p, *a, **k: {**real(p, *a, **k), "name": "Changed"})
    code = cfi.main(["--collection", "synthpkg-2", "--ref", str(REPO), "--out", str(tmp_path)])
    assert code == 1
    err = capsys.readouterr().err
    assert "AT_student/persona_001" in err and "facts.name" in err
    assert "story_key" in err  # the facts are part of the cache key, so the key changes too


def test_missing_ref_fails_fast(tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        cfi.main(["--collection", "synthpkg-2", "--ref", str(tmp_path / "nope"), "--out", str(tmp_path)])


def test_reference_without_osm_cache_fails_fast_naming_it(tmp_path):
    import pytest
    ref = tmp_path / "ref"
    (ref / "privpkg").mkdir(parents=True)
    with pytest.raises(SystemExit, match=r"\.osm_cache"):
        cfi.main(["--collection", "synthpkg-2", "--ref", str(ref), "--out", str(tmp_path / "out")])


def test_prompt_change_with_identical_facts_exits_1_naming_prompt_hash(tmp_path, monkeypatch, capsys):
    real = cfi.NarrativeGenerator._story_prompts

    def changed(self, *a, **k):
        system, user = real(self, *a, **k)
        return system, user + "\nNew instruction."
    monkeypatch.setattr(cfi.NarrativeGenerator, "_story_prompts", changed)
    code = cfi.main(["--collection", "synthpkg-2", "--ref", str(REPO), "--out", str(tmp_path)])
    err = capsys.readouterr().err
    assert code == 1 and "prompt_hash" in err and "facts." not in err and "story_key" not in err


def test_haversine_fallback_fails_fast_naming_the_group(tmp_path, monkeypatch):
    import pytest
    from privpkg.geo import osm
    monkeypatch.setattr(osm, "route", lambda *a, **k: None)  # what an uncached route returns offline
    with pytest.raises(SystemExit, match=r"AT_frequent_traveler.*haversine"):
        cfi.dump_facts("synthpkg-2", tmp_path / "head.json")


def test_head_without_route_cache_fails_fast(tmp_path, monkeypatch):
    import pytest
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".osm_cache").mkdir()
    (tmp_path / ".osm_cache" / "Graz_AT.pkl").write_bytes(b"x")
    with pytest.raises(SystemExit, match=r"\.osm_cache/routes"):
        cfi.main(["--collection", "synthpkg-2", "--ref", str(REPO), "--out", str(tmp_path / "out")])


def test_reference_without_route_cache_fails_fast(tmp_path):
    import pytest
    ref = tmp_path / "ref"
    (ref / "privpkg").mkdir(parents=True)
    (ref / ".osm_cache").mkdir()
    (ref / ".osm_cache" / "Graz_AT.pkl").write_bytes(b"x")
    with pytest.raises(SystemExit, match=r"\.osm_cache/routes"):
        cfi.main(["--collection", "synthpkg-2", "--ref", str(ref), "--out", str(tmp_path / "out")])


def test_relative_out_lands_under_callers_dir_and_stale_ref_dump_is_not_used(tmp_path, monkeypatch):
    work, ref = tmp_path / "work", tmp_path / "ref"
    work.mkdir()
    ref.mkdir()
    (work / ".osm_cache").symlink_to(REPO / ".osm_cache")
    for name in (".osm_cache", "privpkg", "experiments"):
        (ref / name).symlink_to(REPO / name)
    stale = work / "rel" / "ref" / "head.json"
    stale.parent.mkdir(parents=True)
    stale.write_text("{}")  # a previous run's dump: comparing against it would report every persona missing
    monkeypatch.chdir(work)
    assert cfi.main(["--collection", "synthpkg-2", "--ref", str(ref), "--out", "rel"]) == 0
    assert json.loads(stale.read_text())  # overwritten by this run, in the caller's out dir
    assert not (ref / "rel").exists()  # not in the reference tree (the subprocess cwd)
