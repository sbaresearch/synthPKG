#!/usr/bin/env bash
# Data and ontology validation: SHACL shapes (24 / 40, 0 violations) and HermiT consistency.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
NAME="SHACL + HermiT validation"; PAPER="0 violations; consistent"
usage() { cat <<'U'
Usage: bash scripts/reproduce/validation.sh

1. SHACL: validates SynthPKG-60 and SynthPKG-2 against the shapes (24 shapes on the observed and background
   graphs, 40 on all four graphs); expected 0 violations.
2. HermiT: ROBOT + HermiT consistency check of the ontology, in Docker; expected "no unsatisfiable classes".
   Skipped with a message if Docker is not installed (the script then reports SKIP and still exits 0
   only if the SHACL part passed).

Offline. Time: SHACL several min, HermiT a few min. Cost: none, no API key.
Requires: SynthPKG-60 in data/ (bash scripts/reproduce/download_data.sh); Docker for the HermiT part.
U
}
case "${1:-}" in --help|-h) usage; exit 0;; "") ;; *) usage >&2; exit 2;; esac
_TOTAL=3
hdr "SHACL and HermiT (paper Section 6, data quality)" "Shapes on SynthPKG-60 and SynthPKG-2; HermiT on the ontology"
step 1 "Check that SynthPKG-60 is present"; need_data
step 2 "SHACL on both collections (experiments.eswc.shacl_input_view)"
mkdir -p "$OUT"
run "$PY" -m experiments.eswc.shacl_input_view synthpkg-60 --root "$DATA" --out "$OUT/shacl_input_view.json" || die "SHACL run failed (SynthPKG-60)"
run "$PY" -m experiments.eswc.shacl_input_view synthpkg-2 --root collections --out "$OUT/shacl_input_view.json" || die "SHACL run failed (SynthPKG-2)"
SH="$("$PY" - "$OUT/shacl_input_view.json" <<'P'
import json, sys
d = json.load(open(sys.argv[1])); v = 0; n = []
for c in ("synthpkg-60", "synthpkg-2"):
    for k in ("input_view", "full_dataset"):
        x = d[c][k]; v += x["violations"]; n.append(x["shapes_applied"])
print(f"{n[0]}/{n[1]} shapes (60), {v} violations")
P
)"
echo "    observed: $SH"
case "$SH" in "24/40 shapes (60), 0 violations") ;; *) finish "$NAME" "$PAPER" "$SH" FAIL;; esac
step 3 "HermiT consistency (make ontology-checks, Docker)"
if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  echo "${Y}    SKIPPED: Docker is not available. Install Docker to run the HermiT check (make ontology-checks).${N}"
  finish "$NAME" "$PAPER" "SHACL ok; HermiT skipped (no Docker)" PASS
fi
run bash scripts/run_ontology_checks_docker.sh || die "ontology checks failed"
finish "$NAME" "$PAPER" "$SH; HermiT ok" PASS
