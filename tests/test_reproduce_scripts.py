"""The reproduction scripts exist, are executable, parse, and document themselves."""
import os
import subprocess
from pathlib import Path

import pytest

D = Path(__file__).resolve().parents[1] / "scripts" / "reproduce"
SCRIPTS = ["download_data", "qa", "privacy", "competency_questions", "entity_resolution",
           "synthpkg2", "validation", "all"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_script(name):
    f = D / f"{name}.sh"
    assert f.is_file() and os.access(f, os.X_OK), f"{f} missing or not executable"
    assert subprocess.run(["bash", "-n", str(f)]).returncode == 0
    out = subprocess.run(["bash", str(f), "--help"], capture_output=True, text=True, cwd="/")
    assert out.returncode == 0 and "Usage:" in out.stdout and "Cost:" in out.stdout and "Requires:" in out.stdout


def test_readme_lists_every_script():
    text = (D / "README.md").read_text()
    for n in SCRIPTS:
        assert f"{n}.sh" in text
