"""sq.py driver keeps going past a failing persona; make_paper_numbers refuses data without measurements."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def fake_one(cid, key):
    if key == "bad":
        raise TimeoutError("OWL RL closure exceeded 900s")
    return cid, key


def test_sq_driver_continues_after_failure_and_exits_nonzero(tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    sq = _load(REPO / "scripts" / "eval_drivers" / "sq.py", "sq_driver")
    failed = sq.run_all([("C", "a"), ("C", "bad"), ("C", "b")], 2, runner=fake_one)
    assert len(failed) == 1 and "C bad" in failed[0] and "TimeoutError" in failed[0]
    # as a script: exit non-zero naming the persona, after the others ran
    (tmp_path / "keys.txt").write_text("a bad b")
    code = ("import sys; sys.argv=['sq.py','2','9','C']; import runpy, importlib; "
            "m=importlib.machinery.SourceFileLoader('sqm', %r).load_module(); "
            "m.one=__import__('tests.eswc.test_eval_drivers', fromlist=['x']).fake_one; "
            "r=m.run_all([('C',k) for k in ['a','bad','b']], 2, runner=m.one); "
            "sys.exit('failed personas:\\n'+'\\n'.join(r) if r else 0)") % str(REPO / "scripts/eval_drivers/sq.py")
    p = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True,
                       env={**os.environ, "EVAL_DIR": str(tmp_path), "PYTHONPATH": str(REPO)})
    assert p.returncode != 0 and "C bad" in p.stderr and "('C', 'a')" in p.stdout and "('C', 'b')" in p.stdout


def test_sq_rows_without_measurements_exits_clearly():
    mpn = _load(REPO / "scripts" / "make_paper_numbers.py", "mpn")
    with pytest.raises(SystemExit, match="lacks 'measurements'"):
        mpn.sq_rows({"synthpkg-60": {"personas": {}, "checks": {}}}, {})
