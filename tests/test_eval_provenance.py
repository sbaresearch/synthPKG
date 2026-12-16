import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "eval_drivers"))
import provenance as P  # noqa: E402


def _repo(tmp_path):
    for a in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(tmp_path), *a], check=True)
    (tmp_path / "f.txt").write_text("a")
    subprocess.run(["git", "-C", str(tmp_path), "add", "f.txt"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "x"], check=True)
    return tmp_path


def test_stamp_clean_tree(tmp_path, monkeypatch):
    monkeypatch.delenv("SYNTHPKG_DATA", raising=False)
    r = P.stamp({}, repo=_repo(tmp_path))
    assert len(r["git_commit"]) == 40 and r["git_dirty"] is False and r["data_sha256"] is None


def test_dirty_tracked_tree_exits(tmp_path):
    repo = _repo(tmp_path)
    (repo / "f.txt").write_text("b")
    with pytest.raises(SystemExit):
        P.stamp({}, repo=repo)


def test_untracked_file_is_not_dirty(tmp_path, monkeypatch):
    monkeypatch.delenv("SYNTHPKG_DATA", raising=False)
    repo = _repo(tmp_path)
    (repo / "new.txt").write_text("x")
    assert P.stamp({}, repo=repo)["git_dirty"] is False


def test_data_sha256_of_the_archive_tarball(tmp_path, monkeypatch):
    d = tmp_path / "synthpkg-60-v9"
    (d / "dataset").mkdir(parents=True)
    (d / "benchmark").mkdir()
    monkeypatch.delenv("SYNTHPKG_DATA_TARBALL", raising=False)
    with pytest.raises(SystemExit):
        P.data_sha256(str(d))
    (tmp_path / "synthpkg-60-v9.tar.gz").write_bytes(b"abc")
    assert P.data_sha256(str(d)) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
