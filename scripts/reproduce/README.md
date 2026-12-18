# Reproduce the paper

One bash script per result. Run them from anywhere; they switch to the repository root. Each prints numbered steps, the elapsed time and a final `PASS` or `FAIL` line with the paper's value. `--help` on each script gives time, cost and requirements.

Setup once: `pip install -e ".[dev,viewer]"`, then `bash scripts/reproduce/download_data.sh` (SynthPKG-60 from Zenodo, SHA-256 checked, into `data/`). Set `PY=/path/to/python` to use a specific interpreter.

| Script | Paper result | Expected | Needs data/ | Time |
|---|---|---|---|---|
| `download_data.sh` | SynthPKG-60 archive | checksum matches | - | minutes |
| `qa.sh` | QA mean F1 (214 questions, 48 personas) | 0.407 / 0.654 | no | seconds |
| `privacy.sh` | condition inferred from medication | 0.698 (134/192) / 1.000 | yes | about 3 min |
| `competency_questions.sh` | CQ1-CQ8 on SynthPKG-60 | CQ1 55 personas; 475/475 | yes | about 2 min |
| `entity_resolution.sh` | ER pairwise F1, LLM resolver | 0.584 / 0.657 / 0.576 | no (saved runs) | seconds |
| `validation.sh` | SHACL (24 / 40 shapes) and HermiT | 0 violations; consistent | yes (HermiT: Docker) | minutes |
| `synthpkg2.sh` | SynthPKG-2 offline rebuild | REPRODUCTION OK | no | 5-10 min |
| `all.sh` | all of the above except paid runs; summary table | ALL PASS | yes | about 30 min |

No script calls a paid API unless you pass `entity_resolution.sh --rerun` (about $4 per setting, needs `AZURE_API_KEY`, asks for confirmation; results are not bit-exact). The exact commands behind each script and the files that hold each number: [`results/eval-r3/README.md`](../../results/eval-r3/README.md).
