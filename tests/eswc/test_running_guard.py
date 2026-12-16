import os
from pathlib import Path

from experiments.eswc.running_guard import live_pids


def _md(tmp_path, pid):
    p = tmp_path / "RUNNING.md"
    p.write_text(f"| run | pid | log |\n|---|---|---|\n| C1 | {pid} | x.log |\n")
    return p


def test_live_pid_detected(tmp_path):
    # under pytest-xdist the worker's command line has no "pytest": match on this process's own executable
    marker = Path("/proc/self/cmdline").read_bytes().split(b"\0")[0].decode()
    assert live_pids(_md(tmp_path, os.getpid()), marker=marker) == [os.getpid()]


def test_dead_or_foreign_pid_ignored(tmp_path):
    assert live_pids(_md(tmp_path, os.getpid())) == []  # alive but not a build_collections process
    assert live_pids(_md(tmp_path, 2**22 + 123), marker="") == []  # no such pid
    assert live_pids(tmp_path / "missing.md") == []
