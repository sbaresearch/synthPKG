#!/usr/bin/env bash
# Run every offline reproduction script and print a summary table. No paid runs.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
case "${1:-}" in
  --help|-h) cat <<'U'
Usage: bash scripts/reproduce/all.sh [--skip-slow]

Runs, in order: download_data, qa, privacy, competency_questions, entity_resolution (offline mode),
validation, synthpkg2. Prints a table "result | paper | observed | status" at the end and exits 0 only if
nothing failed. Never runs a paid LLM call (use entity_resolution.sh --rerun for that).

  --skip-slow   leave out validation.sh and synthpkg2.sh (the two longest steps)

Time: about 30 min in total (about 10 min with --skip-slow). Cost: none, no API key.
Requires: Python 3.10+ with the repository installed; internet for the first download (or a ready data/ folder);
Docker is optional (HermiT part of validation).
U
  exit 0;; esac
SKIP=0; [ "${1:-}" = --skip-slow ] && SKIP=1
export REPRO_SUMMARY; REPRO_SUMMARY="$(mktemp)"; trap 'rm -f "$REPRO_SUMMARY"' EXIT
T0=$SECONDS; FAIL=0
if [ -d "$HERE/../../${SYNTHPKG_DATA:-data/synthpkg-60-v1.0}/dataset/synthpkg-60" ]; then echo "SynthPKG-60 already in data/, skipping the download."
else bash "$HERE/download_data.sh" || FAIL=1; fi
LIST="qa privacy competency_questions entity_resolution"; [ $SKIP = 0 ] && LIST="$LIST validation synthpkg2"
for s in $LIST; do echo; bash "$HERE/$s.sh" || FAIL=1; done
echo; echo "Summary"
printf '%-46s | %-26s | %-34s | %s\n' "result" "paper" "observed" "status"
while IFS='|' read -r n p o st; do printf '%-46s | %-26s | %-34s | %s\n' "$n" "$p" "$o" "$st"; done <"$REPRO_SUMMARY"
echo; if [ $FAIL = 0 ]; then echo "ALL PASS [$((SECONDS - T0))s]"; else echo "SOME FAILED [$((SECONDS - T0))s]"; fi
exit $FAIL
