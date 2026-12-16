"""Refuse to relaunch while a generation listed in RUNNING.md is alive (a resume would rmtree live groups)."""
from __future__ import annotations

import re
import sys
from pathlib import Path


def live_pids(running_md: Path, marker: str = "build_collections") -> list[int]:
    """PIDs recorded in RUNNING.md whose process exists and whose command line contains `marker`."""
    if not Path(running_md).is_file():
        return []
    live = []
    for m in re.finditer(r"^\|[^|]*\|\s*(\d+)\b", Path(running_md).read_text(), re.M):
        pid = int(m.group(1))
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if marker in cmd:
            live.append(pid)
    return live


if __name__ == "__main__":
    pids = live_pids(Path(sys.argv[1]))
    if pids:
        print(f"refusing to launch: generation still running (pids {pids}); see {sys.argv[1]}", file=sys.stderr)
        sys.exit(1)
