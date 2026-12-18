#!/usr/bin/env bash
# Question answering: mean F1 0.407 (schema) / 0.654 (schema + three examples), from the saved run.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
NAME="QA mean F1"; PAPER="0.407 / 0.654"
usage() { cat <<'U'
Usage: bash scripts/reproduce/qa.sh

Recomputes the question-answering table of the paper (214 questions, 48 personas, two conditions)
from the saved run in results/eval-r3/ and checks the 428 saved predictions against the saved
scores. Expected: 214 questions, F1 0.407 / 0.654; single-domain 0.435 / 0.766; cross-domain 0.333 / 0.367.

Offline. Time: seconds. Cost: none, no API key, no SynthPKG-60 download.
Requires: Python 3.10+ with the repository installed (pip install -e ".[dev]").
U
}
case "${1:-}" in --help|-h) usage; exit 0;; "") ;; *) usage >&2; exit 2;; esac
_TOTAL=2
hdr "Question answering (paper Section 6)" "Offline check of results/eval-r3 (qa-eval-48/verify.py)"
step 1 "Recompute scores and verify predictions.jsonl"
run "$PY" results/eval-r3/qa-eval-48/verify.py --source results/eval-r3 || die "verify.py failed"
step 2 "Compare with the paper"
has_all "$LOG" "0.407" "0.654" "0.435" "0.766" "0.333" "0.367" "428 predictions reproduce" \
  || die "expected value missing from the output: $MISSING"
finish "$NAME" "$PAPER" "0.407 / 0.654" PASS
