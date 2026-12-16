"""Provenance check of evaluation result files: freeze ancestry, clean tree, data digest, missing fields fail."""
from __future__ import annotations

import json
import subprocess

import pytest

from scripts.check_eval_provenance import check_file, stamp_of

SHA = "a" * 64


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    for a in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        _git(r, *a)
    commits = []
    for i in range(3):
        (r / "f.txt").write_text(str(i))
        _git(r, "add", "f.txt")
        _git(r, "commit", "-qm", f"c{i}")
        commits.append(_git(r, "rev-parse", "HEAD"))
    _git(r, "tag", "freeze", commits[1])
    return r, commits


def _write(tmp_path, obj, name="r.json"):
    p = tmp_path / name
    p.write_text(json.dumps(obj))
    return p


def test_ok_after_freeze_in_meta(tmp_path, repo):
    r, c = repo
    p = _write(tmp_path, {"meta": {"git_commit": c[2], "git_dirty": False, "data_sha256": SHA}})
    assert check_file(p, r, "freeze", SHA) == []


def test_equal_to_freeze_ok_top_level(tmp_path, repo):
    r, c = repo
    p = _write(tmp_path, {"git_commit": c[1], "git_dirty": False, "data_sha256": SHA})
    assert check_file(p, r, "freeze", SHA) == []


def test_provenance_key(tmp_path, repo):
    r, c = repo
    p = _write(tmp_path, {"provenance": {"git_commit": c[2], "git_dirty": False, "data_sha256": SHA}})
    assert stamp_of(json.loads(p.read_text()))["git_commit"] == c[2]


def test_before_freeze_fails(tmp_path, repo):
    r, c = repo
    p = _write(tmp_path, {"git_commit": c[0], "git_dirty": False, "data_sha256": SHA})
    assert any("ancestor" in e for e in check_file(p, r, "freeze", SHA))


def test_dirty_and_sha_mismatch_fail(tmp_path, repo):
    r, c = repo
    p = _write(tmp_path, {"git_commit": c[2], "git_dirty": True, "data_sha256": "b" * 64})
    errs = check_file(p, r, "freeze", SHA)
    assert any("dirty" in e for e in errs) and any("data_sha256" in e for e in errs)


def test_missing_fields_fail(tmp_path, repo):
    r, _ = repo
    errs = check_file(_write(tmp_path, {"rows": []}), r, "freeze", SHA)
    assert len(errs) == 3 and all("missing" in e for e in errs)


def test_list_json_fails_missing(tmp_path, repo):
    r, _ = repo
    assert check_file(_write(tmp_path, [1]), r, "freeze", SHA)


def test_sidecar_fallback(tmp_path, repo):
    r, c = repo
    (tmp_path / "provenance.json").write_text(json.dumps({"git_commit": c[2], "git_dirty": False, "data_sha256": SHA}))
    p = _write(tmp_path, {"rows": []}, "summary.json")
    assert check_file(p, r, "freeze", SHA)                      # strict: no stamp of its own
    assert check_file(p, r, "freeze", SHA, sidecar=True) == []  # covered by the directory's provenance.json


def test_sidecar_does_not_cover_itself_or_override_own_stamp(tmp_path, repo):
    r, c = repo
    bad = {"git_commit": c[0], "git_dirty": False, "data_sha256": SHA}      # before the freeze
    (tmp_path / "provenance.json").write_text(json.dumps({"git_commit": c[2], "git_dirty": False, "data_sha256": SHA}))
    own = _write(tmp_path, bad, "own.json")
    assert any("ancestor" in e for e in check_file(own, r, "freeze", SHA, sidecar=True))
    (tmp_path / "provenance.json").write_text(json.dumps({"rows": []}))     # a sidecar without a stamp covers nothing
    assert check_file(_write(tmp_path, {"rows": []}, "s.json"), r, "freeze", SHA, sidecar=True)


def test_prior_digest_accepted_only_when_given(tmp_path, repo):
    r, c = repo
    p = _write(tmp_path, {"git_commit": c[2], "git_dirty": False, "data_sha256": "c" * 64})
    assert check_file(p, r, "freeze", SHA)
    assert check_file(p, r, "freeze", SHA, also=("c" * 64,)) == []
