# SynthPKG

**Realistic but fictional people, as knowledge graphs: an ontology, a generator and two datasets of synthetic personal knowledge graphs (PKGs).**

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25186126.svg)](https://doi.org/10.5281/zenodo.25186126)
[![Code: MIT](https://img.shields.io/badge/code-MIT-blue)](LICENSE)
[![Data and ontology: CC BY 4.0](https://img.shields.io/badge/data%20%26%20ontology-CC%20BY%204.0-green)](LICENSE-DATA)
[![Python 3.10+](https://img.shields.io/badge/python-%E2%89%A53.10-blue)](pyproject.toml)
[![Ontology docs](https://img.shields.io/badge/ontology-docs-informational)](https://w3id.org/synthpkg/)

## What it is

A personal knowledge graph (PKG) is the linked data one person accumulates: calendar, health, money, travel, messages. Real PKGs are private, so research on them (question answering, entity resolution, privacy) lacks shared test data. SynthPKG generates fictional people with a year of such records, as RDF (the W3C graph data format), so you can test personal-data systems without real data.

You get an **ontology** (the shared vocabulary), a rule-based **generator** (an LLM is optional and writes only text such as emails), **SynthPKG-60** (60 personas, 12 kinds of person in 5 countries) and **SynthPKG-2** (2 personas for tutorials). Each persona is four RDF graphs:

- **observed**: what a system under test may see (the person's own records);
- **private**: the hidden truth, used as the answer key;
- **background**: public world facts (for example which medication treats which condition);
- **annotation**: benchmark questions and gold answers.

Paper under review at ESWC 2027 (Resource Track).

## See it now

**[Open the online viewer](https://sbaresearch.github.io/synthPKG/viewer/)**: browse the two SynthPKG-2 personas in your browser, nothing to install.

| Persona | Graph |
|---|---|
| <img src="docs/figures/viewer-persona.png" width="420" alt="Viewer: persona tab"> | <img src="docs/figures/viewer-graph.png" width="420" alt="Viewer: graph tab"> |

## What's included

| Part | What | Details |
|---|---|---|
| Generator | `synthpkg` command, rules plus optional LLM text | [`privpkg/`](privpkg/), [docs/GENERATING.md](docs/GENERATING.md), [docs/EXTENDING.md](docs/EXTENDING.md) |
| Ontology | vocabulary, validation shapes (SHACL), reuse of existing vocabularies | [`ontology/`](ontology/README.md), https://w3id.org/synthpkg/ |
| SynthPKG-60 | 60 personas, one year each (Turtle, N-Quads) | on Zenodo, see below |
| SynthPKG-2 | 2 personas, in this repository | [`collections/synthpkg-2/`](collections/synthpkg-2/README.md) |
| Paper results | saved evaluation runs and one script per result | [`results/eval-r3/`](results/eval-r3/README.md), [`scripts/reproduce/`](scripts/reproduce/README.md) |
| Viewer | persona browser, also runs on your own data | [`viewer/`](viewer/README.md) |

## Get the data

SynthPKG-60 is archived on Zenodo, DOI [10.5281/zenodo.25186126](https://doi.org/10.5281/zenodo.25186126). To download it, check its SHA-256 and unpack it into `data/`:

```bash
bash scripts/reproduce/download_data.sh
```

SynthPKG-2 is already in [`collections/synthpkg-2/`](collections/synthpkg-2/) (file list: [README](collections/synthpkg-2/README.md#files-per-persona)).

## Quickstart

Needs Python 3.10+; no API key. Docker instead: [docs/DOCKER.md](docs/DOCKER.md).

```bash
git clone https://github.com/sbaresearch/synthPKG && cd synthPKG   # tag v1.0 is the release
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,viewer]"
python -m viewer collections/synthpkg-2
```

Open http://127.0.0.1:8000, press the load button and pick a persona.

## Generate a persona

```bash
# offline, no key, same output on every machine
synthpkg generate -n 1 -a retiree -l AT --seed 18 --no-llm --strict-offline -o out/demo
# with an LLM writing the narrative text (paid; key in .env, see docs/GENERATING.md)
synthpkg generate -n 1 --llm-provider openai --llm-model gpt-6-luna -o out/llm-demo
```

View it with `python -m viewer out/demo`. All options, providers and Docker variants: [docs/GENERATING.md](docs/GENERATING.md).

## Reproduce the paper

After `bash scripts/reproduce/download_data.sh`, each paper result has one script that prints `PASS` or `FAIL` against the paper's number:

| Paper result | Command | Time |
|---|---|---|
| Question answering, F1 0.407 / 0.654 | `bash scripts/reproduce/qa.sh` | seconds |
| Condition inferred from medication, 0.698 / 1.000 | `bash scripts/reproduce/privacy.sh` | 3 min |
| Competency questions (SPARQL), CQ1 on 55 personas, 475/475 non-empty | `bash scripts/reproduce/competency_questions.sh` | 2 min |
| Entity resolution, F1 0.584 / 0.657 / 0.576 (saved runs; `--rerun` is paid, about $4) | `bash scripts/reproduce/entity_resolution.sh` | seconds |
| SHACL and HermiT checks | `bash scripts/reproduce/validation.sh` | minutes |
| SynthPKG-2 rebuilt offline with identical hashes | `bash scripts/reproduce/synthpkg2.sh` | 5-10 min |
| Everything above, no paid runs | `bash scripts/reproduce/all.sh` | about 30 min |

Details and the file behind each number: [`results/eval-r3/README.md`](results/eval-r3/README.md). Supplementary material: [docs/supplementary-material.pdf](docs/supplementary-material.pdf).

## Ontology and queries

Vocabulary at https://w3id.org/synthpkg/ (files, SHACL shapes and HermiT check: [`ontology/README.md`](ontology/README.md)). The eight SPARQL competency questions are in [`queries/competency-v2/`](queries/competency-v2/).

## Cite

Release DOI [10.5281/zenodo.25186126](https://doi.org/10.5281/zenodo.25186126); see [`CITATION.cff`](CITATION.cff).

```bibtex
@inproceedings{ekelhart2027synthpkg,
  author    = {Ekelhart, Andreas and Veas, Crist{\'o}bal and Ekaputra, Fajar J.},
  title     = {{SynthPKG}: A Semantic Resource and Extensible Generator for Multi-Domain Personal Knowledge Graphs},
  booktitle = {ESWC 2027, Resource Track (under review)},
  year      = {2027}
}
```

## License

Code: MIT ([`LICENSE`](LICENSE)). Ontology and data: CC BY 4.0 ([`LICENSE-DATA`](LICENSE-DATA)), except OpenStreetMap-derived places (ODbL), SNOMED CT, LOINC and RxNorm codes; see [`NOTICE`](NOTICE). All data is synthetic; not for diagnosis, and frequencies are not real-population estimates.

## Maintenance and acknowledgements

Maintained by the authors ([`docs/MAINTENANCE.md`](docs/MAINTENANCE.md)). SBA Research (Vienna), University of Vienna, Vienna University of Economics and Business.
