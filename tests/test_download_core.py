"""scripts/download_core.py against a local tarball (no network)."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

from experiments.eswc.release import make_archive

SPEC = importlib.util.spec_from_file_location(
    "download_core", Path(__file__).resolve().parents[1] / "scripts" / "download_core.py")
dc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dc)


@pytest.fixture
def tarball(tmp_path):
    src = tmp_path / "src"
    (src / "dataset" / "AT_expat" / "persona_001").mkdir(parents=True)
    (src / "dataset" / "AT_expat" / "persona_001" / "observed_pkg.ttl").write_text("# x\n")
    tar = tmp_path / "rel" / "synthpkg-60-v1.0.tar.gz"
    tar.parent.mkdir()
    make_archive(src, tar)
    return tar


def test_download_verifies_and_extracts(tarball, tmp_path):
    out = dc.download_core(str(tarball), tmp_path / "out")      # digest from <tar>.sha256
    assert (out / "dataset" / "AT_expat" / "persona_001" / "observed_pkg.ttl").is_file()


def test_explicit_digest_and_file_url(tarball, tmp_path):
    digest = hashlib.sha256(tarball.read_bytes()).hexdigest()
    out = dc.download_core(tarball.as_uri(), tmp_path / "out", digest)
    assert out.name == "synthpkg-60-v1.0"


def test_bad_digest_extracts_nothing(tarball, tmp_path):
    with pytest.raises(SystemExit, match="mismatch"):
        dc.download_core(str(tarball), tmp_path / "out", "0" * 64)
    assert not (tmp_path / "out" / "synthpkg-60-v1.0").exists()
    assert not (tmp_path / "out" / tarball.name).exists()


def test_default_url_and_cli(tarball, tmp_path):
    assert dc.DEFAULT_URL == ("https://zenodo.org/records/25186126/files/"
                              "synthpkg-60-v1.0.tar.gz?download=1")
    assert dc.expected_sha256(dc.DEFAULT_URL, None) == dc.PINNED_SHA256["synthpkg-60-v1.0.tar.gz"]  # no network
    assert dc.main(["--url", str(tarball), "--out", str(tmp_path / "o")]) == 0
    with pytest.raises(SystemExit):
        dc.main(["--package", "observed"])  # the two-package option is gone
