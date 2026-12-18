# Shared helpers for the reproduction scripts. Sourced, not executed.
# Every script runs from the repository root, whatever the caller's directory.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
PY="${PY:-python}"
DATA="${SYNTHPKG_DATA:-data/synthpkg-60-v1.0}"
OUT="${REPRO_OUT:-out/eval}"

if [ -t 1 ]; then G=$'\033[32m'; R=$'\033[31m'; Y=$'\033[33m'; B=$'\033[1m'; N=$'\033[0m'; else G=; R=; Y=; B=; N=; fi
_T0=$SECONDS
_TOTAL=1
LOG="$(mktemp)"; trap 'rm -f "$LOG"' EXIT

hdr()  { echo "${B}== $1 ==${N}"; echo "$2"; echo; }
step() { echo "[$1/$_TOTAL] $2"; }
die()  { echo "${R}FAIL${N}: $1" >&2; finish "${NAME:-?}" "${PAPER:-?}" "-" FAIL; }

# Run a command, keep its output in $LOG, show it indented. Returns the command's status.
run() { local rc=0; "$@" >"$LOG" 2>&1 || rc=$?; sed 's/^/    /' "$LOG"; return $rc; }

# need_data: SynthPKG-60 must be extracted under $DATA.
need_data() {
  [ -d "$DATA/dataset/synthpkg-60" ] || {
    echo "SynthPKG-60 not found at $DATA. Get it first:  bash scripts/reproduce/download_data.sh" >&2
    finish "${NAME:-?}" "${PAPER:-?}" "no data" FAIL; }
}

# finish NAME PAPER OBSERVED STATUS: prints the final line, appends to $REPRO_SUMMARY if set, exits.
finish() {
  local name="$1" paper="$2" obs="$3" st="$4" col="$G"
  [ "$st" = PASS ] || col="$R"
  echo; echo "${col}${B}${st}${N}: $name  (paper: $paper; observed: $obs)  [$((SECONDS - _T0))s]"
  [ -n "${REPRO_SUMMARY:-}" ] && printf '%s|%s|%s|%s\n' "$name" "$paper" "$obs" "$st" >>"$REPRO_SUMMARY"
  [ "$st" = PASS ] && exit 0 || exit 1
}

# has_all FILE STRING...: every string occurs in FILE.
has_all() { local f="$1" s; shift; for s in "$@"; do grep -qF -- "$s" "$f" || { MISSING="$s"; return 1; }; done; }
