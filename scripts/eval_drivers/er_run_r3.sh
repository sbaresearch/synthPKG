#!/usr/bin/env bash
# ER on the data-freeze-12 release: standard reference setting, the harder ER setting (ER_HARD=1) and the harder
# setting with masked neighbour labels (ER_HARD=1 ER_MASK=1). Modes: dry | run | agg. Resumable (per-persona result
# files, prompt-keyed LLM cache). Run from the repo root:
#   systemd-run --user --unit=er-r3 -p MemoryMax=12G -p MemorySwapMax=0 --working-directory=$PWD \
#       scripts/eval_drivers/er_run_r3.sh run
set -u
MODE="${1:-run}"; PAR="${ER_PAR:-4}"
cd "$(dirname "$0")/../.."
export PYTHONPATH="$PWD"
PY="${PY:-python}"
export EVAL_DIR="$PWD/out/eval-r3" SYNTHPKG_DATA="$PWD/out/eval-r3/data/synthpkg-60-v1.0"
export SYNTHPKG_DATA_TARBALL="$PWD/out/eval-r3/release/synthpkg-60-v1.0.tar.gz"
mkdir -p "$EVAL_DIR/logs"
# setting -> (env, result dir)
SETTINGS="hard:ER_HARD=1:er_hard mask:ER_HARD=1,ER_MASK=1:er_hard_mask std:ER_STD=1:er"
pass() {  # $1 = envs (comma separated)
  ( IFS=, ; for kv in $1; do export "$kv"; done
    xargs -P "$PAR" -I{} "$PY" scripts/eval_drivers/er_one.py {} < "$EVAL_DIR/keys.txt" ) ; }
done_count() { ls "$EVAL_DIR/$1"/*.json 2>/dev/null | wc -l; }
case "$MODE" in
  dry) rm -rf "$EVAL_DIR/er/dry"; for s in $SETTINGS; do IFS=: read -r n e d <<< "$s"; ER_DRY=1 pass "$e" >/dev/null; done
       "$PY" - <<'PYE'
import glob, json, os
D = os.environ["EVAL_DIR"] + "/er/dry/"
for pre in ("hard_", "mask_", "std_"):
    fs = glob.glob(D + pre + "*.json"); d = [json.load(open(f)) for f in fs]
    print(pre, "personas", len(d), "prompts", sum(x["prompts"] for x in d), "misses", sum(x["misses"] for x in d),
          "miss_chars", sum(sum(x["miss_chars"]) for x in d))
PYE
       ;;
  run)
    echo "[$(date -Is)] start run, par=$PAR"
    for pass_no in 1 2 3; do
      for s in $SETTINGS; do IFS=: read -r n e d <<< "$s"; pass "$e"; echo "[$(date -Is)] pass $pass_no $n: $(done_count $d)/60"; done
      [ "$(done_count er_hard)" -eq 60 ] && [ "$(done_count er_hard_mask)" -eq 60 ] && [ "$(done_count er)" -eq 60 ] && break
    done
    [ "$(done_count er_hard)" -eq 60 ] && [ "$(done_count er_hard_mask)" -eq 60 ] && [ "$(done_count er)" -eq 60 ] || { echo "INCOMPLETE: rerun to resume"; exit 1; }
    exec "$0" agg ;;
  agg)
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
      echo "AGG PENDING: tracked files differ from HEAD. Commit, then: scripts/eval_drivers/er_run_r3.sh agg"; exit 2
    fi
    ER_HARD=1 ER_MASK=1 "$PY" scripts/eval_drivers/er_agg.py && ER_HARD=1 "$PY" scripts/eval_drivers/er_agg.py && "$PY" scripts/eval_drivers/er_agg.py && echo "[$(date -Is)] agg done" ;;
  *) echo "usage: $0 dry|run|agg"; exit 64 ;;
esac
