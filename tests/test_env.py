"""`.env` loading: opt-in file, never overrides the shell, can be disabled for tests."""
import os

from privpkg.env import load_env


def test_load_env_reads_file(tmp_path, monkeypatch):
    monkeypatch.delenv("SYNTHPKG_NO_DOTENV", raising=False)
    monkeypatch.delenv("SYNTHPKG_TEST_VALUE", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("SYNTHPKG_TEST_VALUE=from_file\n")
    assert load_env(env_file) == env_file
    assert os.environ["SYNTHPKG_TEST_VALUE"] == "from_file"


def test_load_env_does_not_override_existing(tmp_path, monkeypatch):
    monkeypatch.delenv("SYNTHPKG_NO_DOTENV", raising=False)
    monkeypatch.setenv("SYNTHPKG_TEST_VALUE", "from_shell")
    env_file = tmp_path / ".env"
    env_file.write_text("SYNTHPKG_TEST_VALUE=from_file\n")
    load_env(env_file)
    assert os.environ["SYNTHPKG_TEST_VALUE"] == "from_shell"


def test_load_env_missing_file_returns_none(tmp_path, monkeypatch):
    monkeypatch.delenv("SYNTHPKG_NO_DOTENV", raising=False)
    assert load_env(tmp_path / "nope.env") is None


def test_load_env_disabled_by_flag(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNTHPKG_NO_DOTENV", "1")
    monkeypatch.delenv("SYNTHPKG_TEST_VALUE", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("SYNTHPKG_TEST_VALUE=from_file\n")
    assert load_env(env_file) is None
    assert "SYNTHPKG_TEST_VALUE" not in os.environ
