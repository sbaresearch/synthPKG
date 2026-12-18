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

## See it now

**[Open the online viewer](https://sbaresearch.github.io/synthPKG/viewer/)**: browse the two SynthPKG-2 personas in your browser, nothing to install.

| Persona | Graph |
|---|---|
| <img src="docs/figures/viewer-persona.png" width="420" alt="Viewer: persona tab"> | <img src="docs/figures/viewer-graph.png" width="420" alt="Viewer: graph tab"> |

## What's included
- **Generator**: [`privpkg/`](privpkg/) · how to use it: [docs/GENERATING.md](docs/GENERATING.md) · how to extend it: [docs/EXTENDING.md](docs/EXTENDING.md)
- **Ontology**: vocabulary and validation shapes in [`ontology/`](ontology/README.md), published at <https://w3id.org/synthpkg/>
- **Competency questions**: eight SPARQL queries in [`queries/competency-v2/`](queries/competency-v2/)
- **Datasets**: SynthPKG-60 and SynthPKG-2 (see [Get the data](#get-the-data))
- **Saved evaluation runs**: [`results/eval-r3/`](results/eval-r3/README.md)
- **Viewer**: [`viewer/`](viewer/README.md)

## Get the data
Both datasets can be downloaded from the [v1.0 GitHub release](https://github.com/sbaresearch/synthPKG/releases/tag/v1.0). SynthPKG-60 is also archived on Zenodo (DOI above).

To download SynthPKG-60, check its SHA-256 and unpack it into `data/`:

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

Open http://127.0.0.1:8000. It opens the first persona; click another persona chip to switch, or type a run folder path (or press Browse) and click **Load** to view your own data.

## Generate a persona

```bash
# offline, no key, same output on every machine
# -n personas, -a archetype (kind of person), -l country, --seed for repeatable output
synthpkg generate -n 1 -a retiree -l AT --seed 18 --no-llm --strict-offline -o out/demo
# optional: an LLM writes the narrative text (paid, needs an API key; see docs/GENERATING.md)
# <model> is a model name from your provider, for example gpt-4o
synthpkg generate -n 1 --llm-provider openai --llm-model <model> -o out/llm-demo
```
View it with `python -m viewer out/demo`. All options, providers and Docker variants: [docs/GENERATING.md](docs/GENERATING.md).

## Reproduce the paper

After the Quickstart install and the data download, each paper result has one script that prints `PASS` or `FAIL` against the paper's number:

| Paper result | Command | Time |
|---|---|---|
| Question answering, F1 0.407 / 0.654 | `bash scripts/reproduce/qa.sh` | seconds |
| Privacy leak: diagnosis inferred from medication, 0.698 / 1.000 | `bash scripts/reproduce/privacy.sh` | 3 min |
| SPARQL competency questions, CQ1 non-empty on 55 personas, 475/475 | `bash scripts/reproduce/competency_questions.sh` | 2 min |
| Entity resolution (matching duplicate records), F1 0.584 / 0.657 / 0.576 (saved runs; `--rerun` is paid, about $4) | `bash scripts/reproduce/entity_resolution.sh` | seconds |
| Validation shapes (SHACL) and ontology consistency check (HermiT) | `bash scripts/reproduce/validation.sh` | minutes |
| SynthPKG-2 rebuilt offline, identical hashes | `bash scripts/reproduce/synthpkg2.sh` | 5-10 min |
| Everything above, no paid runs | `bash scripts/reproduce/all.sh` | about 30 min |

Details: [`results/eval-r3/README.md`](results/eval-r3/README.md). Supplementary material: [docs/supplementary-material.pdf](docs/supplementary-material.pdf).

## Cite

See [`CITATION.cff`](CITATION.cff).

```bibtex
@misc{ekelhart2026synthpkg,
  author    = {Ekelhart, Andreas and Veas, Crist{\'o}bal and Ekaputra, Fajar J.},
  title     = {{SynthPKG}: A Semantic Resource and Extensible Generator for Multi-Domain Personal Knowledge Graphs},
  year      = {2026},
  version   = {1.0},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.25186126},
  url       = {https://github.com/sbaresearch/synthPKG}
}
```

## License and maintenance

Code: MIT ([`LICENSE`](LICENSE)). Ontology and data: CC BY 4.0 ([`LICENSE-DATA`](LICENSE-DATA)), except some third-party parts with their own terms; see [`NOTICE`](NOTICE). All data is synthetic; not for diagnosis, and frequencies are not real-population estimates.

Maintained by the authors ([`docs/MAINTENANCE.md`](docs/MAINTENANCE.md)). SBA Research (Vienna), University of Vienna, Vienna University of Economics and Business.
