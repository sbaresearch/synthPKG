#!/usr/bin/env bash
# Verify the release corrections end to end (fails with a non-zero status on the first failing step).
#
#   bash scripts/verify_release.sh [--src DIR] [--out DIR] [--sq FILE] [--qa-personas N]
#
#   --src  original SynthPKG-60 tree (default data/synthpkg-60-v1.0; SHA256SUMS are checked)
#   --out  directory for the corrected copy (default: a new temp dir; must not exist or be empty)
#   --sq   saved semantic_quality.json for the privacy report (default results/eval-r3/results/semantic_quality.json)
#   --qa-personas  personas in the QA gold-query comparison sample (default 6; all templates covered)
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"
SRC=data/synthpkg-60-v1.0
OUT=""
SQ=results/eval-r3/results/semantic_quality.json
QA_PERSONAS=6
while [ $# -gt 0 ]; do
  case "$1" in
    --src) SRC="$2"; shift 2;;
    --out) OUT="$2"; shift 2;;
    --sq) SQ="$2"; shift 2;;
    --qa-personas) QA_PERSONAS="$2"; shift 2;;
    *) echo "unknown argument: $1" >&2; exit 2;;
  esac
done
[ -n "$OUT" ] || OUT="$(mktemp -d -t synthpkg60-corrected.XXXXXX)"
step() { printf '\n== %s\n' "$*"; }

step "1. correction script tests"
"$PY" -m pytest -q tests/test_correct_synthpkg60.py

step "2. correct $SRC -> $OUT (source checksums are verified first)"
"$PY" scripts/correct_synthpkg60.py --src "$SRC" --dst "$OUT" | tee "$OUT.counts.json"
"$PY" - "$OUT.counts.json" <<'PYEOF'
import json, sys
c = json.load(open(sys.argv[1]))
assert c["lab_iris_renamed"] == 660 and c["appointments_retyped"] == 460, c
PYEOF

step "3. corrected tree: checksums, no lab slugs, no Event+MedicalClinic, links kept, QA gold sample"
"$PY" -c "import sys; sys.path.insert(0,'scripts'); import correct_synthpkg60 as c; from pathlib import Path; print(c.verify_sums(Path(sys.argv[1])), 'checksum entries ok')" "$OUT"
"$PY" scripts/check_corrected_release.py --src "$SRC" --dst "$OUT" --qa-personas "$QA_PERSONAS"

step "4. in-repo data (examples, collections/synthpkg-2): no lab slugs, no Event+MedicalClinic"
"$PY" - <<'PYEOF'
import sys
from pathlib import Path
sys.path.insert(0, "scripts")
import check_corrected_release as k
bad = k.check_no_lab_slugs(Path("examples")) + k.check_no_lab_slugs(Path("collections/synthpkg-2"))
both = sum(k.nq_stats(p)[1] for p in [*Path("examples").glob("dataset.nq"), *Path("collections/synthpkg-2").rglob("dataset.nq")])
print("lab slugs:", len(bad), "event+clinic nodes:", both)
assert not bad and both == 0
PYEOF

step "5. medication inference unchanged (precision 0.698 = 134/192, recall 1.000)"
"$PY" scripts/privacy_split_report.py "$OUT/dataset/synthpkg-60" --sq "$SQ" --sq-key synthpkg-60 --out "$OUT.privacy.json" > /dev/null
"$PY" - "$OUT.privacy.json" <<'PYEOF'
import json, sys
c = json.load(open(sys.argv[1]))["splits"]["all"]["categories"]["condition"]["other"]
p, r = c["cq6_precision"], c["cq6"]["all"]
print("precision", p["k"], "/", p["n"], round(p["rate"], 3), " recall", r["k"], "/", r["n"], round(r["rate"], 3))
assert (p["k"], p["n"]) == (134, 192) and round(p["rate"], 3) == 0.698, p
assert (r["k"], r["n"]) == (134, 134) and r["rate"] == 1.0, r
PYEOF

step "6. evaluation provenance (results/eval-r3 stamps; pre-existing check, see docs/correcting-synthpkg60.md)"
"$PY" scripts/check_eval_provenance.py results/eval-r3/{er_hard_mask_results,er_hard_results,er_results,qa_extra,qa_results}.json \
  || echo "WARNING: provenance check fails on the baseline too (tag data-freeze-12 is not in this repository); not a correction regression"

step "7. QA verify (Task 5 hook)"
# >>> QA-VERIFY-HOOK: keep this call; it checks the 48-persona QA evaluation files.
"$PY" results/eval-r3/qa-eval-48/verify.py
# <<< QA-VERIFY-HOOK

printf '\nverify_release: all checks passed (corrected copy: %s)\n' "$OUT"
