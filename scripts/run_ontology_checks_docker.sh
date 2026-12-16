#!/usr/bin/env bash
# OWL 2 DL checks of the ontology modules with ROBOT + HermiT, in Docker.
#
# For each module (synthpkg, privpkg-config, calibration) it first merges the
# module, its owl:imports closure and the vendored declaration files of the
# external terms it reuses (ontology/external/*-terms.ttl) into one bundle, then
# runs
#   robot reason --reasoner hermit      consistency + unsatisfiable classes
#   robot validate-profile --profile DL OWL 2 DL profile violations
# on the bundle. owl:imports resolve offline through ontology/catalog-v001.xml
# (LLMP versionIRI -> vendored copy). The bundle is what a consumer loads once
# every import is fetched; validating a module alone would report the
# vendored LLMP file's own undeclared references. Ontology only, never data. Output goes to out/ontology-checks/
# (gitignored); copy the final report to docs/ontology-review/checks/.
#
# Exit status is non-zero if any module is inconsistent, has an unsatisfiable
# class, or has a DL profile violation. The Docker memory cap keeps a runaway
# reasoner from taking the machine with it.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${ONTOLOGY_CHECKS_OUT:-$ROOT_DIR/out/ontology-checks}"
# Pinned: ROBOT v1.9.8 (tag) by manifest digest, so a later retag cannot change the result.
IMAGE="${ROBOT_DOCKER_IMAGE:-obolibrary/robot:v1.9.8@sha256:4eeca5d62cd80b03ed3b2539f228cbfe05e6a12dfc930903e9af4bf0d147ee2a}"
MODULES=(synthpkg privpkg-config calibration)
CATALOG="ontology/catalog-v001.xml"

mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR"/*.log "$OUT_DIR"/*.ttl "$OUT_DIR"/*.txt "$OUT_DIR"/*.sorted

robot() {
  docker run --rm --memory 8g --memory-swap 8g -u "$(id -u):$(id -g)" \
    -e ROBOT_JAVA_ARGS="-Xmx6G" \
    -v "$ROOT_DIR:/work" -w /work "$IMAGE" robot "$@"
}

{
  echo "image: $IMAGE"
  robot --version
} 2>&1 | tee "$OUT_DIR/robot_version.txt"

fail=0
summary="$OUT_DIR/summary.txt"
: > "$summary"
# A profile report starts with this header; a missing or different first line means ROBOT did not produce one.
check_report_header() { head -n 1 "$1" 2>/dev/null | grep -q '^OWL 2 DL Profile Report:'; }

# The vendored LLMP ontology alone: its violations are upstream's, subtracted from every unmerged report.
LLMP_REPORT="$OUT_DIR/llmp-alone.dl-profile.txt"
robot validate-profile --profile DL --input ontology/external/llmp/llmp-ontology.ttl \
  --output "out/ontology-checks/llmp-alone.dl-profile.txt" > "$OUT_DIR/llmp-alone.dl-profile.log" 2>&1 || true
check_report_header "$LLMP_REPORT" || { echo "LLMP-alone profile run FAILED (see llmp-alone.dl-profile.log)" >&2; exit 1; }
LLMP_SORTED="$OUT_DIR/llmp-alone.sorted"
tail -n +2 "$LLMP_REPORT" | sort > "$LLMP_SORTED"

SIDECARS=()
for f in ontology/external/*-terms.ttl; do SIDECARS+=(--input "$f"); done

for m in "${MODULES[@]}"; do
  src="out/ontology-checks/$m.bundle.ttl"
  robot --catalog "$CATALOG" merge --input "ontology/$m.ttl" "${SIDECARS[@]}" \
    --collapse-import-closure true --output "$src" \
    > "$OUT_DIR/$m.merge.log" 2>&1
  if robot --catalog "$CATALOG" reason --reasoner hermit --input "$src" \
       --dump-unsatisfiable "out/ontology-checks/$m.unsatisfiable.txt" \
       --output "out/ontology-checks/$m.reasoned.ttl" \
       > "$OUT_DIR/$m.hermit.log" 2>&1; then
    echo "$m: HermiT consistent, no unsatisfiable classes" | tee -a "$summary"
  else
    echo "$m: HermiT FAILED (inconsistent or unsatisfiable; see $m.hermit.log)" | tee -a "$summary"
    fail=1
  fi
  # 1. Profile of the bundle: every axiom of the closure in one ontology.
  if robot validate-profile --profile DL --input "$src" \
       --output "out/ontology-checks/$m.dl-profile.txt" \
       > "$OUT_DIR/$m.dl-profile.log" 2>&1; then
    echo "$m: OWL 2 DL profile OK (bundle)" | tee -a "$summary"
  else
    echo "$m: OWL 2 DL profile VIOLATIONS in the bundle (see $m.dl-profile.txt)" | tee -a "$summary"
    fail=1
  fi
  # 2. Profile of the module as a consumer's tool loads it (imports unmerged).
  #    Merging masks undeclared annotation properties (OWL API declares them on
  #    save), so own axioms are also checked unmerged. The vendored LLMP ontology
  #    has violations of its own; its report alone ($LLMP_REPORT) is subtracted
  #    line by line, so only violations that our modules add count.
  robot --catalog "$CATALOG" validate-profile --profile DL --input "ontology/$m.ttl" \
    --output "out/ontology-checks/$m.dl-profile-unmerged.txt" \
    > "$OUT_DIR/$m.dl-profile-unmerged.log" 2>&1 || true
  # validate-profile exits non-zero on violations, so the exit code cannot tell a crash from
  # findings: a real report starts with this header, anything else (missing file, parse error,
  # OOM) is a failure and must not read as "no own violations".
  if ! check_report_header "$OUT_DIR/$m.dl-profile-unmerged.txt"; then
    echo "$m: unmerged profile run FAILED (no report; see $m.dl-profile-unmerged.log)" | tee -a "$summary"
    fail=1
    continue
  fi
  tail -n +2 "$OUT_DIR/$m.dl-profile-unmerged.txt" | sort > "$OUT_DIR/$m.unmerged.sorted"
  comm -23 "$OUT_DIR/$m.unmerged.sorted" "$LLMP_SORTED" > "$OUT_DIR/$m.dl-profile-own.txt"
  upstream=$(comm -12 "$OUT_DIR/$m.unmerged.sorted" "$LLMP_SORTED" | wc -l)
  if [ -s "$OUT_DIR/$m.dl-profile-own.txt" ]; then
    echo "$m: OWL 2 DL profile VIOLATIONS in own axioms, unmerged (see $m.dl-profile-own.txt)" | tee -a "$summary"
    fail=1
  else
    echo "$m: OWL 2 DL profile OK (own axioms, unmerged; $upstream line(s) are the vendored LLMP's own, not counted)" | tee -a "$summary"
  fi
done

if [ "$fail" -ne 0 ]; then
  echo "ontology checks: FAILED (see $OUT_DIR)" >&2
  exit 1
fi
echo "ontology checks: all passed"
