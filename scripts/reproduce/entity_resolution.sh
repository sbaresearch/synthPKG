#!/usr/bin/env bash
# Entity resolution with an LLM: pairwise F1 0.584 (context off) / 0.657 (on); masked labels 0.576.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
NAME="Entity resolution, LLM resolver (pairwise F1)"; PAPER="0.584 / 0.657 / 0.576"
usage() { cat <<'U'
Usage: bash scripts/reproduce/entity_resolution.sh [--rerun]

Reads the saved entity-resolution runs of the paper (results/eval-r3/er_hard_results.json and
er_hard_mask_results.json) and prints the alias-anchored pairwise F1 of the LLM resolver:
0.584 (context off), 0.657 (context on), 0.576 (context on, neighbour labels masked).

  --rerun   run the resolver again with a paid LLM. Needs AZURE_API_KEY, costs about $4 per run
            (about $8 for both settings), takes hours, and is not bit-exact (LLM output varies).
  --help    show this text

Offline by default. Time: seconds. Cost: none (--rerun: see above).
Requires: Python 3.10+ with the repository installed. --rerun also needs SynthPKG-60 in out/eval-r3/data and the list
of persona keys out/eval-r3/keys.txt; the script prepares both.
U
}
RERUN=0
case "${1:-}" in --help|-h) usage; exit 0;; --rerun) RERUN=1;; "") ;; *) usage >&2; exit 2;; esac
SRC=results/eval-r3
if [ $RERUN = 1 ]; then
  _TOTAL=4
  hdr "Entity resolution (paper Section 6), PAID RERUN" "scripts/eval_drivers/er_run_r3.sh run"
  echo "${Y}${B}WARNING: this calls a paid LLM API (about \$4 per setting, about \$8 in total).${N}"
  echo "${Y}It needs AZURE_API_KEY in your environment or .env, and results will not be bit-exact.${N}"
  [ -n "${AZURE_API_KEY:-}" ] || [ -f .env ] || die "AZURE_API_KEY is not set and there is no .env"
  if [ "${REPRO_YES:-}" != 1 ]; then read -r -p "Type 'yes' to continue: " a; [ "$a" = yes ] || die "aborted, nothing was spent"; fi
  step 1 "Get SynthPKG-60 into out/eval-r3/data"
  run "$PY" scripts/download_core.py --out out/eval-r3/data || die "download failed"
  step 2 "List the 60 persona keys"
  (cd out/eval-r3/data/synthpkg-60-v1.0/dataset/synthpkg-60 && ls -d */persona_*) >out/eval-r3/keys.txt
  step 3 "Run the resolver and aggregate (bash scripts/eval_drivers/er_run_r3.sh run)"
  bash scripts/eval_drivers/er_run_r3.sh run || die "rerun failed"
  SRC=out/eval-r3
  step 4 "Compare with the paper"
else
  _TOTAL=2
  hdr "Entity resolution (paper Section 6)" "Offline: reads the saved runs in results/eval-r3 (no LLM call)"
  step 1 "Read the saved results"
  step 2 "Compare with the paper"
fi
OBS="$("$PY" - "$SRC" <<'P'
import json, sys
s = sys.argv[1]
def f(name, ctx):
    r = [x for x in json.load(open(f"{s}/{name}.json"))["rows"] if x["resolver"] == "llm" and x["context"] == ctx and x["rate"] == 0]
    return f'{r[0]["aa_pw_f"]:.3f}'
print(" / ".join([f("er_hard_results", "off"), f("er_hard_results", "on"), f("er_hard_mask_results", "on")]))
P
)"
echo "    observed (context off / on / masked): $OBS"
if [ $RERUN = 1 ]; then echo "    (rerun values vary slightly from the paper by design)"; fi
[ "$OBS" = "0.584 / 0.657 / 0.576" ] && finish "$NAME" "$PAPER" "$OBS" PASS
finish "$NAME" "$PAPER" "$OBS" FAIL
