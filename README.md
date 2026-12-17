# SynthPKG

**An ontology, a generator and two datasets of synthetic personal knowledge graphs (PKGs) in RDF.**

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25186126.svg)](https://doi.org/10.5281/zenodo.25186126)
[![Code: MIT](https://img.shields.io/badge/code-MIT-blue)](LICENSE)
[![Data and ontology: CC BY 4.0](https://img.shields.io/badge/data%20%26%20ontology-CC%20BY%204.0-green)](LICENSE-DATA)
[![Python 3.10+](https://img.shields.io/badge/python-%E2%89%A53.10-blue)](pyproject.toml)
[![Ontology docs](https://img.shields.io/badge/ontology-docs-informational)](https://w3id.org/synthpkg/)

## What is SynthPKG

SynthPKG generates fictional people with a year of multi-domain records as four RDF named graphs (observed, private, background, annotation). Rules build the structure; an optional LLM writes only narrative text, cached for offline rebuilds.


<a href="docs/figures/fig_overview.svg"><img src="docs/figures/fig_overview.png" width="900" alt="SynthPKG pipeline overview"></a>

*Pipeline of the SynthPKG generator, from persona sampling to the serialised graphs and checks.*

## Components

| Component | What | Where | Format |
|---|---|---|---|
| Generator | rule-based persona generator with optional LLM narrative, CLI `synthpkg` | [`privpkg/`](privpkg/) | Python |
| Ontology | `synthpkg:` vocabulary, SHACL shapes, reuse of LLMP, FHIR, SOSA, schema.org | [`ontology/`](ontology/), https://w3id.org/synthpkg/ ([WIDOCO docs](docs/w3id/widoco/index-en.html)) | OWL/Turtle |
| SynthPKG-60 | 60 personas: 12 archetypes, 5 locales (AT, DE, FR, GB, US), one year each | Zenodo record, `synthpkg-60-v1.0.tar.gz` | Turtle, N-Quads |
| SynthPKG-2 | 2 personas for tutorials and offline reproduction | [`collections/synthpkg-2/`](collections/synthpkg-2/) | Turtle, N-Quads |
| QA / ER benchmark | 3,674 questions, entity-resolution gold, incomplete variants | `benchmark/` in the SynthPKG-60 archive; [`results/eval-r3/`](results/eval-r3/) | JSON |
| Viewer | read-only web viewer (Persona, Graph, Timeline, Map, Analysis) | [`viewer/`](viewer/README.md) | Python, JS |

The QA evaluation reported in the paper uses a 263-question, nine-template subset of the evaluated sample (two conditions, F1 0.399 and 0.658), documented in [`results/eval-r3/qa-subset-263/`](results/eval-r3/qa-subset-263/); reproduce the numbers with the command under [Reproducing the paper](#reproducing-the-paper).

Availability: all components are archived together in one Zenodo record, DOI [10.5281/zenodo.25186126](https://doi.org/10.5281/zenodo.25186126); see [`CITATION.cff`](CITATION.cff).

Third-party terms (OpenStreetMap, SNOMED CT, LOINC, RxNorm, LLMP) are in [`NOTICE`](NOTICE).

## Quickstart

Browse the bundled SynthPKG-2 dataset in the viewer (Python 3.10+, no API key).

Open http://127.0.0.1:8000, click load button and pick a persona from the list.

### Local

```bash
# Download synthpkg-v1.0-source.zip from the Zenodo record (DOI above), or clone the repository
cd synthPKG
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,viewer]"
python -m viewer collections/synthpkg-2
# VIEWER_HOST / VIEWER_PORT change the address
```

### Docker

```bash
docker build -t synthpkg .
docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD/collections:/data/out:ro" -e SYNTHPKG_OUT_DIR=/data/out/synthpkg-2 synthpkg
# open http://127.0.0.1:8000
```

| Persona | Graph |
|---|---|
| <img src="docs/figures/viewer-persona.png" width="420" alt="Viewer: persona tab"> | <img src="docs/figures/viewer-graph.png" width="420" alt="Viewer: graph tab"> |

## Generate personas

Options: `synthpkg list all`, `synthpkg generate --help`. Docker needs `docker build -t synthpkg .` once; files land in `./out`.

### Without an LLM

No key needed. `--strict-offline` uses only bundled data and never touches the network. Without `--seed`, a random seed is drawn and printed (`seed N (random; pass --seed N to reproduce)`), so each run gives different personas; pass `--seed` to repeat one.

```bash
# Local. Fully offline example (same output on every machine); progress goes to stderr (-q silences it), the first run is slower
synthpkg generate -n 1 -a retiree -l AT --seed 18 --no-llm --strict-offline -o out/demo
# Local. Any archetype/locale (downloads OpenStreetMap places on first use)
synthpkg generate -n 1 --no-llm -o out/demo
```

```bash
mkdir -p out   # created by you, so it is not root-owned
# Docker. Fully offline example
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/out:/data/out" --entrypoint synthpkg synthpkg generate -n 1 -a retiree -l AT --seed 18 --no-llm --strict-offline -o /data/out/demo
# Docker. Any archetype/locale (needs network)
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/out:/data/out" --entrypoint synthpkg synthpkg generate -n 1 --no-llm -o /data/out/demo
```

### With an LLM narrative

Put your provider's API key in `.env` (`AZURE_API_KEY`, `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`). For Azure, edit `<your-resource>` in [`examples/llm-config.example.json`](examples/llm-config.example.json).

```bash
cp .env.example .env

# Local. OpenAI
synthpkg generate -n 1 --llm-provider openai --llm-model gpt-6-luna -o out/llm-demo
# Local. Anthropic
synthpkg generate -n 1 --llm-provider anthropic --llm-model claude-haiku-4-5 -o out/llm-demo
# Local. Azure
synthpkg generate -n 1 --llm-provider azure --llm-config examples/llm-config.example.json -o out/llm-demo
```

```bash
mkdir -p out
# Docker. OpenAI
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider openai --llm-model gpt-6-luna -o /data/out/llm-demo
# Docker. Anthropic
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider anthropic --llm-model claude-haiku-4-5 -o /data/out/llm-demo
# Docker. Azure 
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" -v "$PWD/examples:/data/examples:ro" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider azure --llm-config /data/examples/llm-config.example.json -o /data/out/llm-demo
```

### With a photo portrait

`--portrait photo` calls an image API. These examples also generate the LLM narrative, so the keys must be in `.env`.

```bash
# Local. OpenAI for narrative and image (OPENAI_API_KEY in .env)
synthpkg generate -n 1 --portrait photo --llm-config examples/llm-config.openai.example.json -o out/demo
# Local. Azure for narrative and image (AZURE_API_KEY in .env, <your-resource> set in both endpoints)
synthpkg generate -n 1 --llm-provider azure --portrait photo --llm-config examples/llm-config.example.json -o out/demo
# Local. Azure narrative + OpenAI image (both keys in .env)
synthpkg generate -n 1 --llm-provider azure --portrait photo --llm-config examples/llm-config.azure-openai.example.json -o out/demo
```

```bash
mkdir -p out
# Docker. OpenAI for narrative and image
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" -v "$PWD/examples:/data/examples:ro" --entrypoint synthpkg synthpkg \
  generate -n 1 --portrait photo --llm-config /data/examples/llm-config.openai.example.json -o /data/out/demo
# Docker. Azure for narrative and image
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" -v "$PWD/examples:/data/examples:ro" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider azure --portrait photo --llm-config /data/examples/llm-config.example.json -o /data/out/demo
# Docker. Azure narrative + OpenAI image
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" -v "$PWD/examples:/data/examples:ro" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider azure --portrait photo --llm-config /data/examples/llm-config.azure-openai.example.json -o /data/out/demo
```

### View your generated personas

Start the viewer on the folder below, or run `python -m viewer`, type `out/demo` in the "Run folder" box at the top left and click **Load**.

```bash
python -m viewer out/demo
# Docker, then open http://127.0.0.1:8000
docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD/out:/data/out:ro" -e SYNTHPKG_OUT_DIR=/data/out/demo synthpkg
```

## Datasets

SynthPKG-2 is in this repository; SynthPKG-60 is distributed with the Zenodo record.

```bash
python scripts/download_core.py --out data     # SynthPKG-60, unpacks to data/synthpkg-60-v1.0/
# Rebuild SynthPKG-2 offline from the shipped caches, compare hashes, rerun quality checks (5-10 min, host only).
# The last line is: REPRODUCTION OK: all hashes and metrics match
make reproduce
```

Each persona folder:

| File | What it is |
|---|---|
| `observed_pkg.ttl` | observed graph: what a PKG application can read |
| `private_truth.ttl` | private graph: withheld facts |
| `background_kg.ttl` | public knowledge |
| `source_projection.ttl` | source records |
| `dataset.nq` | all four named graphs, including the QA questions |
| `policy_report.json` | policy report |
| `persona_card.ttl` | persona summary (flat runs: in `<persona_id>/`) |
| `persona.nq` (collections only) | this persona's merged graphs |
| `qa_gate.json` (collections only) | quality-gate report |
| `llm_trace/` (LLM runs only) | LLM prompts and answers per persona |
| `.narrative_cache/` (LLM runs only, hidden folder) | saved LLM answers; copy it to replay the run offline with `--strict-offline` (Finder hides dot-folders: Cmd+Shift+. shows them) |

SPARQL competency queries: [`queries/competency-v2/`](queries/competency-v2/) (current CQ1-CQ8; earlier set in [`queries/competency/`](queries/competency/)). Extending the generator: [`docs/EXTENDING.md`](docs/EXTENDING.md).

Supplementary material for the paper (appendix): [docs/supplementary-material.pdf](docs/supplementary-material.pdf)

## Ontology

| File in [`ontology/`](ontology/) | Content |
|---|---|
| `synthpkg.ttl` | the vocabulary (62 classes, 209 properties) |
| `privpkg-config.ttl` | instantiation vocabulary |
| `shapes*.ttl` | SHACL shapes |
| `background_kg.ttl` | background graph |
| `external/llmp` | vendored LLMP 0.1.1 |

Namespace `https://w3id.org/synthpkg/`, version IRI `https://w3id.org/synthpkg/1.0`. Documentation: https://w3id.org/synthpkg/ (pyLODE) and [`docs/w3id/widoco/`](docs/w3id/widoco/index-en.html) (WIDOCO). Design rationale: [`docs/vocabulary_rationale.md`](docs/vocabulary_rationale.md).

```bash
make ontology-checks     # ROBOT + HermiT consistency and OWL 2 DL profile (Docker), report in out/ontology-checks/
python scripts/vocab_closure.py --summary
```

## For reviewers and advanced use

### Reproducing the paper

Offline SynthPKG-2 rebuild plus published outputs in [`results/eval-r3/`](results/eval-r3/). Entity-resolution, privacy and data-quality numbers: configurations in [`docs/eval-reporting.md`](docs/eval-reporting.md) and `scripts/make_paper_numbers.py`; the QA numbers are in [`results/eval-r3/qa-subset-263/`](results/eval-r3/qa-subset-263/). [`results/eval-r3/README.md`](results/eval-r3/README.md) lists where each paper number lives.

```bash
# SynthPKG-2 offline rebuild (make reproduce): see Datasets
mkdir -p out/eval
python scripts/download_core.py --out data           # SynthPKG-60, SHA-256 checked
python -m experiments.eswc.semantic_quality synthpkg-60 --full --root data/synthpkg-60-v1.0 --out out/eval
python scripts/privacy_inference_report.py data/synthpkg-60-v1.0/dataset/synthpkg-60 --json out/eval/privacy_inference.json
python -m experiments.eswc.er_benchmark --collections data/synthpkg-60-v1.0 \
  --out out/eval/er_results.json --resolvers exact_label,fuzzy_label,tfidf
```

The four commands above need no key (the first takes over 15 min). The `er_benchmark` command with `exact_label,fuzzy_label,tfidf` yields the non-LLM baselines only, not the paper's ER rows (LLM resolver: 0.584 / 0.657 / 0.576). For those, run `bash scripts/eval_drivers/er_run_r3.sh run` then `agg` (needs `AZURE_API_KEY`; not bit-exact). The QA numbers of the paper (263 questions, 0.399 / 0.658) are checked offline against the saved run, also without a key (prints 263 / 0.399 / 0.658):

```bash
python results/eval-r3/qa-subset-263/verify.py --source results/eval-r3
```

The next two need `AZURE_API_KEY` and are optional. LLM re-runs are not bit-exact. The `qa_benchmark` defaults below are not the paper's run (which uses conditions `schema` and `schema+fewshot`, rate 0); the paper's QA run is `bash scripts/eval_drivers/qa_run_r3.sh run` then `agg`, after which `verify.py --source` derives the 263-question subset:

```bash
python -m experiments.eswc.qa_benchmark --benchmark data/synthpkg-60-v1.0/benchmark \
  --collections data/synthpkg-60-v1.0 --out out/eval/qa_results.json --workers 8
python -m experiments.eswc.build_collections --collection synthpkg-60 --out collections --jobs 12 \
  --cache-from data/synthpkg-60-v1.0/narrative_cache
```

Driver chain for all paper numbers: [`scripts/eval_drivers/README.txt`](scripts/eval_drivers/README.txt).

### Availability and FAIR

| | |
|---|---|
| Findable | namespace https://w3id.org/synthpkg/; DOI [10.5281/zenodo.25186126](https://doi.org/10.5281/zenodo.25186126); [`CITATION.cff`](CITATION.cff) |
| Accessible | Zenodo record (DOI above); `SHA256SUMS` in every archive |
| Interoperable | RDF 1.1 (Turtle, N-Quads), OWL, SHACL; reuse of LLMP, FHIR R5, SOSA, schema.org |
| Reusable | MIT code, CC BY 4.0 data and ontology, [`NOTICE`](NOTICE); VoID description in `void.ttl` of each collection |

No telemetry.

### Maintenance

The authors maintain this repository. See [`docs/MAINTENANCE.md`](docs/MAINTENANCE.md).

### Notes

- Docker runs as root: files in `./out` are root-owned (add `--user "$(id -u):$(id -g)"`).
- The viewer is for local use only; do not expose it on a network.
- `make reproduce` runs on the host only; `--strict-offline` (or `SYNTHPKG_STRICT_OFFLINE=1`) blocks all network access.

## Citation

Paper under review; release DOI [10.5281/zenodo.25186126](https://doi.org/10.5281/zenodo.25186126); see [`CITATION.cff`](CITATION.cff).

```bibtex
@inproceedings{ekelhart2027synthpkg,
  author    = {Ekelhart, Andreas and Veas, Crist{\'o}bal and Ekaputra, Fajar J.},
  title     = {{SynthPKG}: A Semantic Resource and Extensible Generator for Multi-Domain Personal Knowledge Graphs},
  booktitle = {ESWC 2027, Resource Track (under review)},
  year      = {2027}
}
```

## License

Code: MIT ([`LICENSE`](LICENSE)). Ontology and data (SynthPKG-60, SynthPKG-2, `examples/`): CC BY 4.0
([`LICENSE-DATA`](LICENSE-DATA)), except OpenStreetMap-derived places and routes (ODbL 1.0), SNOMED CT
identifiers (SNOMED International terms), LOINC and RxNorm codes. See [`NOTICE`](NOTICE).

All data is synthetic; not for diagnosis, and frequencies are not real-population estimates.

## Acknowledgements

SBA Research (Vienna), University of Vienna, Vienna University of Economics and Business.