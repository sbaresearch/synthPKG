Evaluation drivers (parallel, resumable wrappers around experiments/eswc; the persona loop is parallelised and
cached on disk, the experiments/eswc functions are reused unchanged).

Data: SYNTHPKG_DATA=<collections root or extracted synthpkg-60-v1.0 archive> (default ./collections); with an archive the
QA/ER drivers read its benchmark/ and benchmark/er_gold directly.
Usage (from the repo root):  EVAL_DIR=/path/to/scratch python scripts/eval_drivers/<driver>.py [args]
EVAL_DIR defaults to ./out/eval (git-ignored). keys.txt (one <group>/<persona> key per line) lives in EVAL_DIR.
Order: python -m experiments.eswc.release synthpkg-60 --archive v1.0 --out <dir> --workers N (QA gold gate, export, variants,
tarball; or variants.py + gate.py + rel.py) -> sq.py + sq_agg.py (semantic quality) -> er_one.py/er_agg.py (ER)
-> qa_one.py/qa_agg.py/qa_extra.py (QA) -> ds.py + ds_agg.py (downstream) -> paper_inputs.py (stats, language tags,
vocabulary counts, manifest, timings) -> scripts/make_paper_numbers.py --data <EVAL_DIR>/results.
The paper runs of ER, QA and downstream used SYNTHPKG_DATA=<extracted synthpkg-60-v1.0> (the shipped archive).
