#!/usr/bin/env bash
# Build the ESWC release collections. Run from the repo root.
# core needs the LLM (one run, ~2026-11-28); synthpkg-60-alias and mini then replay core's narrative cache
# offline (--strict-offline, zero LLM calls). Resumable: re-run to continue. Never deletes .narrative_cache.
# To regenerate already-built groups after code fixes: build_collections ... --strict-offline --rebuild.
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=${OUT:-eval/experiments/eswc-collections}
JOBS=${JOBS:-4}
PY=${PY:-.venv/bin/python}
mkdir -p "$OUT/logs"
$PY -m experiments.eswc.running_guard "$OUT/RUNNING.md" || exit 1
printf '# Running ESWC generation (%s)\n\n| run | log |\n|---|---|\n' "$(date -Is)" > "$OUT/RUNNING.md"
for c in core synthpkg-60-alias mini; do
  echo "| $c | $OUT/logs/$c.log |" >> "$OUT/RUNNING.md"
  $PY -m experiments.eswc.build_collections --collection "$c" --out "$OUT" --jobs "$JOBS" 2>&1 | tee "$OUT/logs/$c.log"
done
