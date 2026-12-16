import shutil

import pytest

from viewer.graph import UnknownPersona
from viewer.run import NotARun, load_persona, open_run, parse_persona_id, persona_dir, run_summary


def test_run_fixture_layout(viewer_run):
    p = viewer_run / "out" / "persona_001"
    for name in ("persona_card.ttl", "persona_portrait.png", "persona_portrait.json",
                 "observed_pkg.ttl", "private_truth.ttl", "source_projection.ttl", "persona.nq"):
        assert (p / name).is_file(), name
    assert (viewer_run / "out" / "background_kg.ttl").is_file()
    assert (viewer_run / "llm-config.json").is_file()


def test_open_run_lists_personas_and_config(viewer_run):
    run = open_run(viewer_run)
    assert run.personas == ("persona_001",)
    assert run.config["writer_refiner"]["model"] == "gpt-5-mini"
    assert run.background and run.background.name == "background_kg.ttl"
    assert run_summary(run)["warnings"] == []


def test_open_run_rejects_folder_without_personas(tmp_path):
    (tmp_path / "out").mkdir()
    with pytest.raises(NotARun, match="no out/persona_\\* found here"):
        open_run(tmp_path)


def test_open_run_missing_path_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        open_run(tmp_path / "nope")


def test_open_run_without_config_or_background_warns(viewer_run, tmp_path):
    shutil.copytree(viewer_run, tmp_path / "r")
    (tmp_path / "r" / "llm-config.json").unlink()
    (tmp_path / "r" / "out" / "background_kg.ttl").unlink()
    s = run_summary(open_run(tmp_path / "r"))
    assert s["config"] is None and s["background"] is False
    assert set(s["warnings"]) == {"no llm-config.json", "no background graph"}


def test_load_persona_builds_store(viewer_run):
    store = load_persona(open_run(viewer_run), "persona_001")
    assert store.out_dir == viewer_run / "out"
    assert store.annotations is not None
    assert store.warnings == []


def test_load_persona_missing_observed_raises(viewer_run, tmp_path):
    shutil.copytree(viewer_run, tmp_path / "r")
    (tmp_path / "r" / "out" / "persona_001" / "observed_pkg.ttl").unlink()
    with pytest.raises(FileNotFoundError, match="observed_pkg.ttl"):
        load_persona(open_run(tmp_path / "r"), "persona_001")


def test_persona_dir_unknown_id(viewer_run):
    with pytest.raises(KeyError):
        persona_dir(open_run(viewer_run), "persona_999")


def test_load_persona_folder_without_matching_persona(viewer_run, tmp_path):
    shutil.copytree(viewer_run, tmp_path / "r")
    out = tmp_path / "r" / "out"
    (out / "persona_001").rename(out / "persona_099")
    with pytest.raises(UnknownPersona):
        load_persona(open_run(tmp_path / "r"), "persona_099")


def test_parse_persona_id():
    assert parse_persona_id("AT_frequent_traveler") == ("AT", "frequent traveler")
    assert parse_persona_id("AT_student_persona_002") == ("AT", "student")
    assert parse_persona_id("persona_001") == (None, None)
    assert parse_persona_id("weird") == (None, None)


def test_summary_persona_info_run_layout(viewer_run):
    info = run_summary(open_run(viewer_run))["persona_info"]
    assert len(info) == 1 and info[0]["name"]
    assert (info[0]["id"], info[0]["country"], info[0]["archetype"]) == ("persona_001", "AT", None)


def test_persona_info_groups_plain_folder_from_card_and_truth(tmp_path):
    p = tmp_path / "out" / "persona_001"
    p.mkdir(parents=True)
    (p / "persona_card.ttl").write_text(
        '@prefix schema: <https://schema.org/> . @prefix llmp: <https://w3id.org/llm-persona#> .\n'
        '@prefix data: <https://w3id.org/synthpkg/data/AT_entrepreneur/> .\n'
        '<urn:p> llmp:hasFullName "Ana Test" ; llmp:hasNationality data:country_AT ; schema:addressCountry "AT" .\n',
        encoding="utf-8")
    (p / "private_truth.ttl").write_text(
        '@prefix synthpkg: <https://w3id.org/synthpkg/> .\n<urn:p> synthpkg:archetype "entrepreneur" .\n',
        encoding="utf-8")
    (info,) = run_summary(open_run(tmp_path))["persona_info"]
    assert (info["country"], info["archetype"], info["name"]) == ("AT", "entrepreneur", "Ana Test")


def test_persona_info_country_falls_back_to_nationality(tmp_path):
    p = tmp_path / "out" / "persona_001"
    p.mkdir(parents=True)
    (p / "persona_card.ttl").write_text(
        '@prefix llmp: <https://w3id.org/llm-persona#> . @prefix data: <https://w3id.org/synthpkg/data/US_student/> .\n'
        '<urn:p> llmp:hasNationality data:country_US .\n', encoding="utf-8")
    (info,) = run_summary(open_run(tmp_path))["persona_info"]
    assert (info["country"], info["archetype"]) == ("US", None)
