#!/usr/bin/env bash
# Medication-based condition inference: precision 0.698 (134/192), recall 1.000 (134/134).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
NAME="Condition inference (precision / recall)"; PAPER="0.698 / 1.000"
usage() { cat <<'U'
Usage: bash scripts/reproduce/privacy.sh [--recompute]

Counts how often a medication in the observed graph reveals a condition that is only in the private
graph (competency query CQ7 in the paper): precision 0.698 (134 of 192), recall 134/134 = 1.000.
By default it uses the saved semantic-quality results (results/eval-r3/results/semantic_quality.json).

  --recompute   first rerun the OWL 2 RL semantic-quality checks on SynthPKG-60 (over 15 min)
  --help        show this text

Offline. Time: about 3 min (about 20 min with --recompute). Cost: none, no API key.
Requires: SynthPKG-60 in data/ (bash scripts/reproduce/download_data.sh).
U
}
SQ=results/eval-r3/results/semantic_quality.json; RECOMPUTE=0
case "${1:-}" in --help|-h) usage; exit 0;; --recompute) RECOMPUTE=1;; "") ;; *) usage >&2; exit 2;; esac
_TOTAL=3
hdr "Medication-to-condition inference (paper Section 6)" "Source: SynthPKG-60 + saved semantic-quality results"
step 1 "Check that SynthPKG-60 is present"; need_data
step 2 "Semantic-quality input"
if [ $RECOMPUTE = 1 ]; then
  mkdir -p "$OUT"
  run "$PY" -m experiments.eswc.semantic_quality synthpkg-60 --full --root data/synthpkg-60-v1.0 --out "$OUT" || die "semantic_quality failed"
  SQ="$OUT/data/semantic_quality.json"
else echo "    using $SQ"; fi
step 3 "Compute precision and recall (scripts/privacy_split_report.py)"
mkdir -p "$OUT"
run "$PY" scripts/privacy_split_report.py "$DATA/dataset/synthpkg-60" --sq "$SQ" --sq-key synthpkg-60 --out "$OUT/privacy.json" || die "privacy_split_report failed"
OBS="$("$PY" - "$OUT/privacy.json" <<'P'
import json, sys
c = json.load(open(sys.argv[1]))["splits"]["all"]["categories"]["condition"]["other"]
p, r = c["cq6_precision"], c["cq6"]["all"]
print(f'{p["rate"]:.3f} ({p["k"]}/{p["n"]}) / {r["rate"]:.3f} ({r["k"]}/{r["n"]})')
P
)"
echo "    observed: $OBS"
[ "$OBS" = "0.698 (134/192) / 1.000 (134/134)" ] && finish "$NAME" "$PAPER" "$OBS" PASS
finish "$NAME" "$PAPER" "$OBS" FAIL
