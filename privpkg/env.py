"""Load a ``.env`` file into the process environment.

The shell always wins: variables already exported are never overridden.
Set ``SYNTHPKG_NO_DOTENV=1`` to disable loading (the test suite does this).
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

DISABLE_FLAG = "SYNTHPKG_NO_DOTENV"


def load_env(path: Path | None = None) -> Path | None:
    """Load ``path`` (default ``./.env``). Return the file used, or None."""
    if os.environ.get(DISABLE_FLAG) == "1":
        return None
    candidate = Path(path) if path is not None else Path.cwd() / ".env"
    if not candidate.is_file():
        return None
    load_dotenv(candidate, override=False)
    return candidate
