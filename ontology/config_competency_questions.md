# Competency questions for the configuration vocabulary

These were written **before** `privpkg-config.ttl`, and every term in that file
exists to answer one of them. A term that answers none of these does not belong
in the vocabulary.

Scope: describing *a SynthPKG instantiation* — what it declares, what it
withholds, and what world facts it draws on. It does **not** describe sampling
distributions; those parameterise a process rather than asserting anything, and
modelling them would produce a vocabulary of the generator's internals with no
consumer. See `docs/EXTENDING.md` §2.

| ID | Competency question | Answered by |
|---|---|---|
| CCQ1 | Which domains does this instantiation emit, and which projection produces each? | `Instantiation`, `declaresDomain`, `Domain`, `projectionModule` |
| CCQ2 | Which predicate families does the disclosure policy withhold from the observed view, and what does each protect? | `DisclosurePolicy`, `governedBy`, `withholdsPredicate`, `protects` |
| CCQ3 | Where the policy does not withhold a fact outright, at what granularity does it expose it? | `GeneralisationRule`, `generalises`, `generalisedPredicate`, `exposedAs`, `sensitivityLevel` |
| CCQ4 | Which archetypes does this instantiation define, and along which behavioural dimensions? | `Archetype`, `declaresArchetype`, `BehaviouralDimension`, `variesAlong`, `dimensionValue` |
| CCQ5 | Which locales are configured, and which world facts does each supply? | `Locale`, `declaresLocale`, `suppliesFacts`, `countryCode`, `PublicHoliday`, `recursOnMonth`, `recursOnDay`, `easterOffsetDays`, `employerType`, `utilityService` |
| CCQ6 | Which generator version and configuration produced this dataset, and does that configuration resolve to a description? | `wasConfiguredBy`, `configHash` (existing PROV activity) |
| CCQ7 | What is the condition of each shared structure in this dataset — severed by an operator, or intact? | `appliedOperator`, `OperatorCondition`, `ViolationOperator`, `severs`, `BackboneOperator`, `RegistryOperator`, `IdentifierOperator`, `BackboneIntact`, `RegistryIntact`, `IdentifiersIntact` |
| CCQ8 | Which shared backbone fields does each domain consume — i.e. what is the cross-domain dependency structure? | `Domain`, `consumesBackboneField` |
| CCQ9 | For each group of generation parameters: what fixes its values — a cited source, a derivation, or a design choice — and which source? | `ParameterGroup`, `CalibrationSource`, `parameterPath`, `calibrationStatus`, `calibratedBy`, `calibrationRegister` |

CCQ5's answer is only as good as the published locale files, and until
2026-09-20 five of the predicates in them — the two shapes of a recurring
holiday, and the sector keys on employers and utilities — were used by
`ontology/locales/*.ttl` without being declared anywhere. The world facts were
published; the vocabulary to read them was not.

CCQ9 exists because eight of the eighteen top-level blocks in
`generation.yaml` named a source in a comment and ten named nothing, so a
reader could not tell a value calibrated against a population survey from one
chosen to make the generator produce interesting data. Both are legitimate in a
synthetic benchmark; presenting them alike is not. The register
(`ontology/calibration.ttl`) answers CCQ9 for every block, and marks four
groups `unverified` rather than dressing them up.

CCQ7 is phrased as a question about *condition* rather than about applied
operators for a reason found by `tests/test_operator_invariance.py`: recording
only the operators that fired makes the property signature itself distinguish a
corrupted dataset from its matched original, which is the leak the operators
exist to avoid. Every structure reports its state, so the signature is
constant and only the object differs.

CCQ8 was added after a test found `consumesBackboneField` answering no question
and carrying no data. The dependency structure it records is stated in prose in
the paper (Table: domain projections and the shared state they consume); making
it queryable is the point of describing an instantiation at all.

## Non-goals, stated so the boundary is testable

- **No sampling distributions.** Probabilities, volumes, age ranges and name
  pools stay in `generation.yaml`. CCQ1--CCQ7 can all be answered without them.
- **No persona instances.** Those are the data, described by
  `synthpkg.ttl`; this vocabulary describes the *configuration* that
  produced them.
- **No re-modelling of what PROV already says.** The run activity, seed, config
  hash and narrative mode already exist in the annotations graph; this
  vocabulary points at them rather than duplicating them.

## Evaluation status

Terms are derived from the questions above, validated by `shapes-config.ttl`,
and exercised by `tests/test_config_vocabulary.py` against a generated dataset.
A complete LOT process would add external expert review and a reuse evaluation
with a second implementer; neither has been done, and the vocabulary should be
described as proposed rather than validated until they are.
