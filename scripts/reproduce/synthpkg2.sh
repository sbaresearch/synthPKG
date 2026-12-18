#!/usr/bin/env bash
# Rebuild SynthPKG-2 offline and compare every file hash and the deterministic metrics.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
NAME="SynthPKG-2 offline rebuild"; PAPER="identical hashes"
usage() { cat <<'U'
Usage: bash scripts/reproduce/synthpkg2.sh

Regenerates the two personas of SynthPKG-2 with --strict-offline from the shipped caches, compares the
SHA-256 of every file with collections/synthpkg-2/manifest.json and re-checks the deterministic metrics.
Expected last line from the tool: "REPRODUCTION OK: all hashes and metrics match".

Offline. Time: 5-10 min. Cost: none, no API key, no SynthPKG-60 download.
Requires: Python 3.10+ with the repository installed (pip install -e ".[dev]"); run on the host, not in Docker.
U
}
case "${1:-}" in --help|-h) usage; exit 0;; "") ;; *) usage >&2; exit 2;; esac
_TOTAL=2
hdr "SynthPKG-2 reproduction (paper Section 7, Availability)" "make reproduce == python scripts/reproduce.py"
step 1 "Rebuild offline and compare hashes (5-10 min)"
rc=0; "$PY" scripts/reproduce.py >"$LOG" 2>&1 || rc=$?
tail -15 "$LOG" | sed 's/^/    /'
step 2 "Compare with the paper"
[ $rc = 0 ] && grep -qF "REPRODUCTION OK: all hashes and metrics match" "$LOG" && finish "$NAME" "$PAPER" "REPRODUCTION OK" PASS
finish "$NAME" "$PAPER" "REPRODUCTION FAILED (exit $rc)" FAIL
