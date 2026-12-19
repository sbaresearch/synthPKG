# SynthPKG 1.0

First public release (Git tag `v1.0`). The generator, the ontology (version IRI
`https://w3id.org/synthpkg/1.0`) and the datasets share the version 1.0.

## Contents

- **Generator** (`privpkg/`, `experiments/`): builds personas with the stages described in the paper and
  writes one folder per persona with the named graphs `observed_pkg`, `private_truth`, `background_kg` and
  `benchmark_annotations`.
- **Ontology** (`ontology/`): `synthpkg.ttl` declares 62 classes and 209 object and datatype properties, with
  SHACL shapes and a background knowledge graph. `make ontology-checks` runs the HermiT consistency check.
- **SynthPKG-60**: 60 personas, released as the archive `synthpkg-60-v1.0.tar.gz` (SHA-256
  `6897c8a807a1bcf77663fbf2cf735474d5804b9fe0e3a21312d395238bb5fdb7`, DOI 10.5281/zenodo.25186126).
- **SynthPKG-2**: two personas in `collections/synthpkg-2/`, regenerated offline with `make reproduce`. Appointments link from their clinic via `schema:event`.
- **Question answering benchmark** and **competency questions** (`queries/competency-v2/`).
- **Evaluation results** of the paper (`results/eval-r3/`) with the commands that reproduce them (see the
  [README](../README.md#reproducing-the-paper)).
- **Viewer** (`viewer/`) for browsing a generated persona.

Licences: `LICENSE` (code), `LICENSE-DATA` (data); third-party terms are in `NOTICE` (OpenStreetMap ODbL 1.0, SNOMED CT, LOINC, RxNorm, LLMP).
