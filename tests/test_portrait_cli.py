"""CLI-level tests for --portrait."""
from __future__ import annotations

import subprocess
import sys

import pytest


def _run(out, *extra, per_persona=True):
    cmd = [sys.executable, "-m", "privpkg.cli", "generate", "--no-llm", "-n", "1",
           "-l", "AT", "--years", "0.1", "--seed", "42"]
    if per_persona:
        cmd.append("--per-persona-dirs")
    cmd += list(extra) + ["-o", str(out)]
    return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=600)


def test_cli_portrait_illustrated_writes_svg(tmp_path):
    pytest.importorskip("python_avatars")
    proc = _run(tmp_path, "--portrait", "illustrated")
    assert proc.returncode == 0, proc.stderr
    svg = tmp_path / "persona_001" / "persona_portrait.svg"
    assert svg.exists()
    assert svg.read_text(encoding="utf-8").lstrip().startswith(("<svg", "<?xml"))
    assert "xmlns.com/foaf/0.1/img" in (tmp_path / "persona_001" / "persona.nq").read_text()


def test_cli_portrait_none_is_default_and_identical(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    assert _run(a, "--portrait", "none").returncode == 0
    assert _run(b).returncode == 0
    assert (a / "persona_001" / "persona.nq").read_bytes() == (b / "persona_001" / "persona.nq").read_bytes()


def test_cli_portrait_photo_without_config_fails_fast(tmp_path):
    proc = _run(tmp_path, "--portrait", "photo")
    assert proc.returncode != 0
    assert "image" in proc.stderr
    assert not list(tmp_path.glob("persona_*"))


def test_combined_mode_graph_links_without_file(tmp_path):
    pytest.importorskip("python_avatars")
    proc = _run(tmp_path, "--portrait", "illustrated", per_persona=False)
    assert proc.returncode == 0, proc.stderr
    ttl = (tmp_path / "private_truth.ttl").read_text()
    assert "foaf:img" in ttl or "foaf/0.1/img" in ttl
    assert not list(tmp_path.rglob("persona_portrait.svg"))


def _llm_cfg():
    spec = {"provider": "openai", "model": "m"}
    return {"writer_refiner": spec, "critic": spec, "max_tokens": {"story": 100},
            "image": {"provider": "openai", "model": "img", "api_key_env": "P3_IMG_KEY_UNSET"}}


def test_generate_photo_without_credential_fails_before_any_persona(tmp_path, monkeypatch):
    from privpkg.generator.main import generate
    from privpkg.portrait import PortraitConfigError
    monkeypatch.delenv("P3_IMG_KEY_UNSET", raising=False)
    with pytest.raises(PortraitConfigError, match="P3_IMG_KEY_UNSET"):
        generate(output_dir=tmp_path, count=1, use_llm_narrative=False,
                 portrait="photo", llm_config=_llm_cfg(), per_persona_dirs=True)
    assert not list(tmp_path.glob("persona_*"))


def test_generate_illustrated_without_library_fails_before_any_persona(tmp_path, monkeypatch):
    from privpkg import portrait
    from privpkg.generator.main import generate

    def missing():
        raise portrait.PortraitConfigError("install the 'portrait' extra")

    monkeypatch.setattr(portrait, "_import_avatars", missing)
    with pytest.raises(portrait.PortraitConfigError, match="portrait"):
        generate(output_dir=tmp_path, count=1, use_llm_narrative=False,
                 portrait="illustrated", per_persona_dirs=True)
    assert not list(tmp_path.glob("persona_*"))


def test_cli_illustrated_writes_provenance_sidecar(tmp_path):
    import json
    pytest.importorskip("python_avatars")
    proc = _run(tmp_path, "--portrait", "illustrated")
    assert proc.returncode == 0, proc.stderr
    side = json.loads((tmp_path / "persona_001" / "persona_portrait.json").read_text())
    assert side["backend"] == "illustrated" and side["model"] == "python_avatars"
    assert "prompt_version" in side
