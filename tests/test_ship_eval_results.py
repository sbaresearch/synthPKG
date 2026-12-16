import gzip

import pytest

from scripts.ship_eval_results import REPO, TOP, ship


def _tree(tmp_path, big=False):
    ev = tmp_path / "ev"
    (ev / "results").mkdir(parents=True)
    for n in TOP:
        (ev / n).write_text("{}")
    (ev / "results" / "stats.json").write_text("x" * (30 if big else 3))
    (ev / "results" / "privacy.pre-qa.json").write_text("{}")
    (ev / "results" / "table.csv").write_text("a,b")
    (tmp_path / "qa-audit.md").write_text("# audit")
    return ev


def test_ship_copies_and_skips_superseded(tmp_path):
    ev, out = _tree(tmp_path), tmp_path / "out"
    names = ship(ev, tmp_path / "qa-audit.md", out)
    assert "er_results.json" in names and "results/stats.json" in names and "results/table.csv" in names
    assert "qa-audit-2026-12.md" in names and not (out / "results" / "privacy.pre-qa.json").exists()


def test_ship_gzips_files_over_the_limit(tmp_path):
    ev, out = _tree(tmp_path, big=True), tmp_path / "out"
    names = ship(ev, tmp_path / "qa-audit.md", out, limit=10)
    assert "results/stats.json.gz" in names and not (out / "results" / "stats.json").exists()
    assert gzip.open(out / "results" / "stats.json.gz").read() == b"x" * 30


def test_ship_makes_local_paths_relative(tmp_path):
    ev, out = _tree(tmp_path), tmp_path / "out"
    (ev / "er_results.json").write_text('{"persona": "%s/data/synthpkg-60-v1.0/p1", "file": "%s/x.json"}'
                                        % (ev.resolve(), REPO))
    ship(ev, tmp_path / "qa-audit.md", out)
    assert (out / "er_results.json").read_text() == '{"persona": "synthpkg-60-v1.0/p1", "file": "x.json"}'


def test_ship_refuses_a_leftover_home_path(tmp_path):
    ev = _tree(tmp_path)
    (ev / "qa_extra.json").write_text('{"p": "/home/someone/else"}')
    with pytest.raises(SystemExit):
        ship(ev, tmp_path / "qa-audit.md", tmp_path / "out")


def test_shipped_results_and_scripts_have_no_home_paths():
    """Shipped files must not carry the author's local paths."""
    bad = [str(f.relative_to(REPO)) for d in ("results", "scripts") for f in (REPO / d).rglob("*")
           if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".gz" and f.name != "ship_eval_results.py" and b"/home/" in f.read_bytes()]
    assert not bad, bad
