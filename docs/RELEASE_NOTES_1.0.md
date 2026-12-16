# SynthPKG 1.0

First public release: generator, ontology (version IRI `https://w3id.org/synthpkg/1.0`) and the
datasets SynthPKG-60 and SynthPKG-2 share the version 1.0 (Git tag `v1.0`, archive
`synthpkg-60-v1.0.tar.gz`). Earlier versions were internal.

**This release changes generated output** compared with 0.5.0:

- **Instance IRIs.** Every persona has its own namespace, `https://w3id.org/synthpkg/data/<CC>_<archetype>/`
  (for example `https://w3id.org/synthpkg/data/AT_student/persona_001`), so the graphs of several personas can be
  loaded into one store without merging resources. The shared background graph moved to
  `https://w3id.org/synthpkg/data/background/`. In a multi-persona run, cross-persona nodes belong to the
  persona whose id starts their local name. The former shared namespace `.../data/milestone1/` is gone.
- **QA gate in the builder.** `experiments.eswc.build_collections` applies the QA gate to every built group:
  questions whose gold query is not confirmed by the blind second query are removed from `persona.nq` and
  `dataset.nq`, and `persona_001/qa_gate.json` records them. Builder output, the release archive and SynthPKG-2
  carry the same verified questions, and all annotation triple counts are after the gate.
- **Gold answers.** `benchmark/qa/<group>/persona_001/qa_questions.json` has a `gold_answer` field: the gold
  query's result on the persona's full dataset with the background graph.
- **Turtle prefixes.** Released Turtle binds the conventional prefixes (`synthpkg:`, `fhir:`, `schema:`, `llmp:`,
  `data:` for the persona's namespace, ...) instead of `ns1:`, `ns2:`, ...
- **Ontology.** `synthpkg:forPersona` and the other properties that used the former
  `Persona` class (since removed from the ontology) now have domain/range `llmp:LLMPersona`. The header gained dates, publisher and
  `vann:` prefix metadata.
- **Release archive.** It contains `LICENSE`, `LICENSE-DATA` and `CITATION.cff`; its `manifest.json` has no
  local paths or commit hashes; members are owned by root (0/0).
- **Licences.** `LICENSE-DATA` states that OpenStreetMap-derived place names, addresses, coordinates and routes
  are under ODbL 1.0 ((c) OpenStreetMap contributors), besides the SNOMED CT and LOINC terms.
- The OpenStreetMap cache writes are atomic, so parallel test workers no longer read half-written files.
- **LLMP reuse without `skos:closeMatch`.** Interests and periods use LLMP directly (`llmp:hasInterest`,
  `llmp:hasResidenceEvent`, `llmp:hasEducationTrainingEvent`, dates with `schema:startDate`/`endDate`); the period
  classes (`HousingPhase`, ...) are kept. Five `synthpkg:` twins are `owl:deprecated` with `dcterms:isReplacedBy`
  (their IRIs still resolve and are never emitted). A `synthpkg:` term remains only where LLMP cannot say
  "private" and is a sub-property of an LLMP property (`hasDietaryPreference`, `hasPrivateLifeEvent`,
  `estrangedRelativeOf`). No `skos:closeMatch` is left. The private-predicate list still has 52 entries, with
  three swapped for the new terms.
- **FHIR R5 coding with real codes.** Conditions and medications use `CodeableConcept` -> `fhir:coding` ->
  `Coding` with `system`, `code` and `display`, instead of a bare literal. Codes are SNOMED CT and RxNorm
  (nine ingredients, stored in `ontology/data/rxnorm_codes.csv`). Background condition IRIs are unchanged and
  carry `skos:exactMatch` to SNOMED CT.
- **SOSA sensor pattern.** Every observation has a `sosa:Sensor` hosted by a `sosa:Platform`, the person as
  `sosa:hasFeatureOfInterest`, and an `xsd:dateTime` `resultTime`. Blood pressure and lab results have their own
  sensors; the wearable no longer emits HbA1c. The persona's BMI is `synthpkg:bodyMassIndex`; `synthpkg:bmi` is
  only the observable property.
- **Leakage check is a measurement.** The OWL RL check no longer passes or fails. It reports the private-only
  triples a reasoner derives from the observed and background graphs, how many repeat a withheld value, and the
  per-predicate counts. It is not a guarantee. On this release it derives 0 private triples.
- **Counts.** `synthpkg.ttl` declares 62 classes and 209 object and datatype properties (plus 2 annotation properties). `scripts/vocab_closure.py --summary`
  reports 74 and 239 because it also counts `privpkg-config.ttl`.
- **New checks.** `make ontology-checks` runs ROBOT and HermiT (consistency, OWL 2 DL profile) in a Docker image
  pinned by digest; the SHACL shapes grew to 56 node shapes. Each check has a test showing that it can fail.
- **Regenerated data.** SynthPKG-2 and SynthPKG-60 were rebuilt from the cached narratives, so
  facts, prompts and persona cards are unchanged and the triples that carry the changes above differ. The
  archive keeps the name `synthpkg-60-v1.0.tar.gz`; its SHA-256 is
  `6897c8a807a1bcf77663fbf2cf735474d5804b9fe0e3a21312d395238bb5fdb7`. It is the complete archive (all generator outputs, build and QA-gate files, the alias view, `NOTICE`, the current `LICENSE-DATA`, `SHA256SUMS`). Benchmark and dataset RDF files are byte-identical to the evaluated build (`EVALUATED-SHA256SUMS` lists their digests). Differences are limited to `README.md`, `LICENSE`, `LICENSE-DATA`, `CITATION.cff`, the repository URL in `void.ttl`, and the narrative-cache story entries, whose Azure endpoint was replaced by a placeholder (cache key renamed accordingly). The evaluated build has digest `7363bbd8704376cad6d1d71f2a8be284f03af96b3a0951caac7d2df19c0680c3`; the previous v1.0 archive had `7b22b02b3d5823f3cee61a2f675d3f66dbd7d2968f364258d39fb978506e43c8`. SynthPKG-2 is released as `synthpkg-2-v1.0.tar.gz`
  (SHA-256 `067a5b6a205e8043a069c67e064427391a6ad435ffb8c6bcd3eb59aa7a2264fa`).
- **QA benchmark audit.** The 47 question templates were audited with a model of another family (GPT). The audit found no disagreement, so it caused no template change. Template t46 was
  adapted earlier to read the FHIR coding.
