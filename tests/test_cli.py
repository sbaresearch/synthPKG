"""CLI integration tests.

Verifies that the `synthpkg` command-line interface works end-to-end
for the `list` and `generate` commands, including new flags.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from rdflib import Graph

from privpkg.namespaces import PRIVPKG, SOSA

PYTHON = sys.executable


def _run(*args) -> subprocess.CompletedProcess:
    """Run `python -m privpkg.cli <args>` and return the completed process."""
    return subprocess.run(
        [PYTHON, "-m", "privpkg.cli", *args],
        capture_output=True, text=True
    )


def test_cli_list_exits_zero():
    """synthpkg list must exit 0 and show persona table."""
    result = _run("list")
    assert result.returncode == 0, f"list failed:\n{result.stderr}"
    assert "academic_researcher" in result.stdout
    assert "remote_employee" in result.stdout


def test_cli_list_shows_all_archetypes():
    """All 7 archetypes must appear in list output."""
    result = _run("list")
    for archetype in ("academic_researcher", "remote_employee", "frequent_traveler",
                      "student", "healthcare_worker", "retiree", "freelancer"):
        assert archetype in result.stdout, f"Archetype {archetype!r} missing from list"


def test_cli_generate_minimal():
    """synthpkg generate --count 1 --no-llm must produce dataset.nq."""
    with tempfile.TemporaryDirectory() as tmp:
        result = _run("generate", "--count", "1", "--no-llm",
                      "--output", tmp, "--sensor-days", "7")
        assert result.returncode == 0, f"generate failed:\n{result.stderr}"
        assert (Path(tmp) / "dataset.nq").exists()
        assert (Path(tmp) / "observed_pkg.ttl").exists()
        assert (Path(tmp) / "private_truth.ttl").exists()
        assert (Path(tmp) / "background_kg.ttl").exists()


def test_cli_generate_with_workers():
    """--workers flag must be accepted and produce correct output."""
    with tempfile.TemporaryDirectory() as tmp:
        result = _run("generate", "--count", "3", "--no-llm",
                      "--workers", "2", "--output", tmp, "--sensor-days", "7")
        assert result.returncode == 0, f"generate --workers failed:\n{result.stderr}"
        assert (Path(tmp) / "dataset.nq").exists()


def test_cli_generate_per_persona_dirs():
    """--per-persona-dirs must create subdirectories alongside combined output."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        result = _run("generate", "--count", "2", "--no-llm",
                      "--per-persona-dirs", "--output", tmp, "--sensor-days", "7")
        assert result.returncode == 0, f"generate --per-persona-dirs failed:\n{result.stderr}"
        # Should have 2 per-persona subdirs
        dirs = [d for d in tmp_path.iterdir()
                if d.is_dir() and not d.name.startswith(".")]
        assert len(dirs) == 2, f"Expected 2 persona dirs, got {len(dirs)}: {[d.name for d in dirs]}"
        for d in dirs:
            assert (d / "persona.nq").exists()


def test_cli_generate_archetype_filter():
    """--archetype must constrain generation to that archetype."""
    with tempfile.TemporaryDirectory() as tmp:
        result = _run("generate", "--count", "2", "--no-llm",
                      "--archetype", "retiree", "--output", tmp, "--sensor-days", "7")
        assert result.returncode == 0, f"generate --archetype failed:\n{result.stderr}"
        # Output should mention retiree
        assert "retiree" in result.stdout


def test_cli_years_extends_sensor_days():
    """--years should pass the expanded sensor window into generation."""
    with tempfile.TemporaryDirectory() as tmp:
        result = _run("generate", "--count", "1", "--no-llm",
                      "--years", "0.05", "--output", tmp)
        assert result.returncode == 0, f"generate --years failed:\n{result.stderr}"
        assert "Sensor days: 18" in result.stdout

        graph = Graph()
        graph.parse(Path(tmp) / "observed_pkg.ttl", format="turtle")
        step_obs = list(graph.subjects(SOSA["observedProperty"], PRIVPKG["steps"]))
        assert len(step_obs) >= 18


def test_cli_generate_unknown_archetype_fails():
    """Unknown archetype must exit non-zero with informative message."""
    with tempfile.TemporaryDirectory() as tmp:
        result = _run("generate", "--count", "1", "--no-llm",
                      "--archetype", "not_a_real_archetype", "--output", tmp)
        assert result.returncode != 0
        assert "not_a_real_archetype" in result.stdout or "unknown" in result.stdout.lower()


def test_cli_no_command_exits_nonzero():
    """synthpkg with no command must exit non-zero."""
    result = _run()
    assert result.returncode != 0


# --- help text and `list` catalog ------------------------------------------

import json

from privpkg import cli
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG


def test_top_level_help_has_examples():
    r = _run("--help")
    assert r.returncode == 0
    assert "examples:" in r.stdout and "synthpkg list all" in r.stdout


def test_generate_help_groups_and_examples():
    r = _run("generate", "--help")
    assert r.returncode == 0, r.stderr
    for group in ("persona selection", "time span", "LLM and narrative", "output",
                  "reproducibility and offline use", "portraits"):
        assert group + ":" in r.stdout, group
    assert "examples:" in r.stdout
    assert "--no-llm" in r.stdout and "--strict-offline" in r.stdout
    assert "default: a random seed" in " ".join(r.stdout.split())


def test_list_archetypes_matches_config():
    r = _run("list", "archetypes", "--format", "json")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert [a["id"] for a in got] == list(DEFAULT_GEN_CONFIG.archetypes)
    assert len(got) == 12 and all(a["description"] for a in got)


def test_list_locales_json():
    r = _run("list", "locales", "--format", "json")
    got = json.loads(r.stdout)
    assert set(got) == {"AT", "DE", "FR", "GB", "US"}
    assert got["GB"]["currency"] == "GBP" and got["AT"]["country"] == "Austria"
    assert "Vienna" in got["AT"]["cities"]


def test_list_domains_sections_exist_in_config():
    for d in cli.domain_catalog():
        if d["config_section"]:
            assert hasattr(DEFAULT_GEN_CONFIG, d["config_section"]), d


def test_list_params_covers_every_generate_option():
    gen = cli._subparser(cli.build_parser(), "generate")
    expected = {a.dest for a in gen._actions if a.option_strings and a.dest != "help"}
    got = {p["dest"] for p in cli.params_catalog()}
    assert got == expected
    assert all(p["help"] for p in cli.params_catalog())


def test_list_all_json_parses_and_text_runs():
    r = _run("list", "all", "--format", "json")
    assert set(json.loads(r.stdout)) == {"archetypes", "locales", "domains", "params"}
    r = _run("list", "all")
    assert r.returncode == 0 and "Parameters of 'synthpkg generate'" in r.stdout


# Emitted projection name -> `synthpkg list domains` entry that documents it.
_PROJECTION_TO_DOMAIN = {
    "core": "locations", "health": "health", "contacts": "contacts", "calendar": "calendar",
    "work": "calendar", "finance": "finance", "sensors": "sensors", "travel": "travel",
    "commute": "locations", "communication": "communication", "lifestyle": "lifestyle",
}


def test_list_domains_match_emitted_projections():
    """Every projection tag in a generated persona maps to a listed domain, and every
    listed domain (except behaviour and background) is the target of an emitted one."""
    import re

    with tempfile.TemporaryDirectory() as tmp:
        result = _run("generate", "--count", "1", "--no-llm", "--output", tmp,
                      "--per-persona-dirs")
        assert result.returncode == 0, result.stderr
        text = next(Path(tmp).rglob("source_projection.ttl")).read_text(encoding="utf-8")
    emitted = set(re.findall(r'(?:sourceProjection|emittedBy) "([a-z_]+)"', text))
    listed = {d["id"] for d in cli.domain_catalog()}
    assert emitted <= set(_PROJECTION_TO_DOMAIN), emitted - set(_PROJECTION_TO_DOMAIN)
    assert {_PROJECTION_TO_DOMAIN[p] for p in emitted} <= listed
    assert listed - {"behaviour", "background"} <= {_PROJECTION_TO_DOMAIN[p] for p in emitted}


def _gen_args(*argv):
    from privpkg import cli
    return cli.build_parser().parse_args(["generate", *argv])


def test_seed_defaults_to_none_and_explicit_seed_is_kept(monkeypatch, capsys):
    from privpkg import cli
    assert _gen_args("--no-llm").seed is None
    monkeypatch.setattr(cli.secrets, "randbelow", lambda n: pytest.fail("must not draw"))
    args = _gen_args("--seed", "7")
    cli._resolve_seed(args)
    assert args.seed == 7 and "random" not in capsys.readouterr().out


def test_missing_seed_is_drawn_and_printed(monkeypatch, capsys):
    from privpkg import cli
    draws = iter([1838274, 99])
    monkeypatch.setattr(cli.secrets, "randbelow", lambda n: (n == 2**31) and next(draws))
    a, b = _gen_args("--no-llm"), _gen_args("--no-llm")
    cli._resolve_seed(a)
    out = capsys.readouterr().out
    cli._resolve_seed(b)
    assert (a.seed, b.seed) == (1838274, 99)
    assert "seed 1838274 (random; pass --seed 1838274 to reproduce)" in out
