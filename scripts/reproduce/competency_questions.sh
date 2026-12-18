#!/usr/bin/env bash
# Competency questions CQ1-CQ8: executed on SynthPKG-60; CQ1 applies to 55 personas, 475/475 non-empty.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
NAME="Competency questions"; PAPER="CQ1 55 personas; 475/475"
usage() { cat <<'U'
Usage: bash scripts/reproduce/competency_questions.sh

Runs the eight SPARQL competency questions (queries/competency-v2/) on the 60 personas of SynthPKG-60
and counts the persona-question pairs that apply and return a non-empty answer.
Expected: CQ1 applicable to 55 personas; 475 applicable pairs, all 475 non-empty.

Offline. Time: about 2 min. Cost: none, no API key.
Requires: SynthPKG-60 in data/ (bash scripts/reproduce/download_data.sh).
U
}
case "${1:-}" in --help|-h) usage; exit 0;; "") ;; *) usage >&2; exit 2;; esac
_TOTAL=3
hdr "Competency questions (paper Section 6)" "queries/competency-v2/ on SynthPKG-60"
step 1 "Check that SynthPKG-60 is present"; need_data
step 2 "Run CQ1-CQ8 on every persona (scripts/cq_applicability.py)"
mkdir -p "$OUT"
run_quiet() { "$PY" scripts/cq_applicability.py "$DATA/dataset/synthpkg-60" --out "$OUT/cq_v2.json" >"$LOG" 2>&1; }
run_quiet || { tail -5 "$LOG" | sed 's/^/    /'; die "cq_applicability failed"; }
step 3 "Compare with the paper"
OBS="$("$PY" - "$OUT/cq_v2.json" <<'P'
import json, sys
d = json.load(open(sys.argv[1]))
print(f'CQ1 {d["per_cq"]["cq1"]["applicable"]} personas; {d["total"]["nonempty"]}/{d["total"]["applicable"]}')
P
)"
echo "    observed: $OBS"
[ "$OBS" = "CQ1 55 personas; 475/475" ] && finish "$NAME" "$PAPER" "$OBS" PASS
finish "$NAME" "$PAPER" "$OBS" FAIL
