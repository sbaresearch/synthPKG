#!/usr/bin/env bash
# QA rerun on the stratified sample (stratified sample). Modes: dry | run | agg.  Resumable: per-persona result files and the
# prompt-keyed LLM cache make a rerun skip everything finished. Run from the repo root.
#   systemd-run --user --unit=qa-r3 -p MemoryMax=12G -p MemorySwapMax=0 --working-directory=$PWD \
#       scripts/eval_drivers/qa_run_r3.sh run
# qa_bg.py is not run: it repairs result files that predate the background fix, and rewrites every
# schema+background question (outside the sample); a fresh run already writes bgreq.json in qa_one.py.
set -u
MODE="${1:-run}"; PAR="${QA_PAR:-4}"; WORKERS="${QA_WORKERS:-4}"
cd "$(dirname "$0")/../.."
export PYTHONPATH="$PWD"
PY="${PY:-python}"
export EVAL_DIR="$PWD/out/eval-r3" SYNTHPKG_DATA="$PWD/out/eval-r3/data/synthpkg-60-v1.0"
export SYNTHPKG_DATA_TARBALL="$PWD/out/eval-r3/release/synthpkg-60-v1.0.tar.gz"
export QA_SAMPLE="$EVAL_DIR/qa_sample.json"
mkdir -p "$EVAL_DIR/logs"
persona_pass() { xargs -P "$PAR" -I{} "$PY" scripts/eval_drivers/qa_one.py {} "$WORKERS" < "$EVAL_DIR/keys.txt"; }
done_count() { ls "$EVAL_DIR"/qa/persona/*/done 2>/dev/null | wc -l; }
case "$MODE" in
  dry) export QA_DRY=1; rm -rf "$EVAL_DIR/qa/dry"; persona_pass ;;
  run)
    echo "[$(date -Is)] start run, par=$PAR workers=$WORKERS"
    for pass in 1 2 3; do
      persona_pass; echo "[$(date -Is)] pass $pass done, personas finished: $(done_count)/60"
      [ "$(done_count)" -eq 60 ] && break
    done
    [ "$(done_count)" -eq 60 ] || { echo "INCOMPLETE: rerun 'qa_run_r3.sh run' to resume"; exit 1; }
    exec "$0" agg ;;
  agg)
    [ "$(done_count)" -eq 60 ] || { echo "agg: only $(done_count)/60 personas done"; exit 1; }
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
      echo "AGG PENDING: tracked files differ from HEAD (provenance stamp refuses). Commit, then: scripts/eval_drivers/qa_run_r3.sh agg"; exit 2
    fi
    "$PY" scripts/eval_drivers/qa_agg.py && "$PY" scripts/eval_drivers/qa_extra.py && echo "[$(date -Is)] agg done" ;;
  *) echo "usage: $0 dry|run|agg"; exit 64 ;;
esac
