"""Memory guard: `generate -n 2` must stay lean (measured ~0.3 GB peak RSS; ~90 MB per persona held in the merged graph).
The CLI runs in its own subprocess under `/usr/bin/time -v`, so only that process's peak RSS is measured (not the
long-lived pytest worker's accumulated memory)."""
import os
import re
import shutil
import subprocess
import sys

import pytest

LIMIT_MB = 1024
TIME_BIN = shutil.which("time") or "/usr/bin/time"


@pytest.mark.slow
@pytest.mark.skipif(not os.path.exists(TIME_BIN), reason="/usr/bin/time not available")
def test_generate_two_personas_peak_rss_is_bounded(tmp_path):
    cmd = [TIME_BIN, "-v", sys.executable, "-c", "import sys; from privpkg.cli import main; sys.exit(main())",
           "generate", "-n", "2", "-a", "retiree", "-l", "AT", "--seed", "18", "--no-llm",
           "--strict-offline", "-o", str(tmp_path / "out")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    m = re.search(r"Maximum resident set size \(kbytes\): (\d+)", r.stderr)
    assert m, r.stderr[-500:]
    peak_mb = int(m.group(1)) / 1024
    assert peak_mb < LIMIT_MB, f"generate -n 2 peaked at {peak_mb:.0f} MB (limit {LIMIT_MB} MB)"
