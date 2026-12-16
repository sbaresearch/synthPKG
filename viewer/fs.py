"""Path normalisation for the run loader."""
from __future__ import annotations

from pathlib import Path


def normalise(path: str) -> Path:
    try:
        return Path(path.strip()).expanduser().resolve(strict=False)
    except (ValueError, RuntimeError) as exc:   # NUL byte, unknown ~user, symlink loop
        raise ValueError("viewer: invalid path") from exc
