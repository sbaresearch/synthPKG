#!/usr/bin/env bash
# Download SynthPKG-60 from Zenodo into data/ and verify its SHA-256.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
NAME="SynthPKG-60 download"; PAPER="sha256 6897c8a8..."
usage() { cat <<'U'
Usage: bash scripts/reproduce/download_data.sh [--from FILE]

Downloads SynthPKG-60 (synthpkg-60-v1.0.tar.gz) from Zenodo (DOI 10.5281/zenodo.25186126),
checks its SHA-256 against the digest pinned in the repository and unpacks it to
data/synthpkg-60-v1.0/. The other reproduction scripts read it from there.

  --from FILE   use a local copy of the archive instead of downloading it
  --help        show this text

Time: a few minutes (archive size depends on your connection). Cost: none, no API key.
Requires: Python 3.10+ and internet access (not needed with --from).
U
}
FROM=
while [ $# -gt 0 ]; do case "$1" in
  --help|-h) usage; exit 0;; --from) FROM="${2:?--from needs a file}"; shift 2;;
  *) echo "unknown option: $1" >&2; usage >&2; exit 2;; esac; done
_TOTAL=2
hdr "Get SynthPKG-60" "Zenodo DOI 10.5281/zenodo.25186126 -> data/synthpkg-60-v1.0/"
step 1 "Download, verify the SHA-256 and unpack (python scripts/download_core.py)"
if [ -n "$FROM" ]; then ARGS=(--url "$(cd "$(dirname "$FROM")" && pwd)/$(basename "$FROM")" --sha256 6897c8a807a1bcf77663fbf2cf735474d5804b9fe0e3a21312d395238bb5fdb7); else ARGS=(); fi
run "$PY" scripts/download_core.py --out data "${ARGS[@]}" || die "download or checksum failed"
step 2 "Check the unpacked folder"
[ -d "$DATA/dataset/synthpkg-60" ] && finish "$NAME" "$PAPER" "verified, unpacked to data/" PASS
finish "$NAME" "$PAPER" "folder missing" FAIL
