"""User-facing progress lines for ``synthpkg generate``: stderr only, off unless enabled."""
from __future__ import annotations

import sys

_enabled = False


def enable(on: bool = True) -> None:
    global _enabled
    _enabled = on


def say(message: str) -> None:
    if _enabled:
        print(message, file=sys.stderr, flush=True)


def stage(number: int, label: str) -> None:
    say(f"[{number}/6] {label}")
