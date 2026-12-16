# Competency Questions

The canonical competency questions are the paper's eight **consumer CQs**
(CQ1-CQ8): questions a PKG owner or app would legitimately ask of the
observed graph. Each CQ has one executable SPARQL query in
[`queries/competency-v2/`](../queries/competency-v2/). The question texts are
those of the paper (table `tab:cq`).

The earlier query set in [`queries/competency/`](../queries/competency/)
belongs to an earlier, different CQ set (CQ1-CQ7 and V1-V6) and is kept for reference.

## How to run the queries

Each query reads the persona's named graphs (`graph:observed_pkg`, plus
`graph:background_kg` for CQ7) and expects the persona to be bound through
`?persona` as an initial binding (`initBindings`), not written into the query.
Load a persona's `persona.nq` (and `background_kg.ttl` for CQ7) into an
rdflib `Dataset` and run the query file with `initBindings={"persona": <IRI>}`.
Each file header gives the output columns.

For every CQ the **applicability rule** is decided from the persona profile
only, never from the observed graph. The **truth source** says what the
answer is checked against: `hidden truth` is the persona's private truth or
persona card; `records` means no hidden truth exists, and the persona's
individual records (listed by a separate, ungrouped query) are the reference.

## Canonical consumer CQs (paper CQ1-CQ8)

### CQ1: Occupation, employer, working arrangement and home city

> What are the persona's occupation, employer, working arrangement, and home city?

- Query: [`cq1.rq`](../queries/competency-v2/cq1.rq)
- Graphs read: observed_pkg
- Applicable when: the persona has a working arrangement (`synthpkg:workMode`) in private_truth (retirees have none).
- Truth source: hidden truth (private_truth: occupation, affiliation, workMode, home location).

### CQ2: Contacts and their relation to the persona

> Who are the persona's contacts and how are they related to the persona?

- Query: [`cq2.rq`](../queries/competency-v2/cq2.rq)
- Graphs read: observed_pkg (n-ary `synthpkg:PersonalRelationship`)
- Applicable when: always, for every persona.
- Truth source: records (observed_pkg, reached through a different path: `schema:knows` plus `synthpkg:contactRole`; closeness is not compared).

### CQ3: Interests, preferences and goals

> What are the persona's interests, preferences, and goals?

- Query: [`cq3.rq`](../queries/competency-v2/cq3.rq)
- Graphs read: observed_pkg. It carries interests only (`llmp:hasInterest`, with polarity and topic); goals and the dietary preference are emitted only in private_truth / persona_card, so this query cannot return them.
- Applicable when: the persona card has interests, preferences, or goals.
- Truth source: hidden truth (persona_card: interests, preferences, goals).

### CQ4: Items involving a person, organisation or project

> Which of the persona's events, conversations, documents, and transactions involve a particular person, organisation, or project?

- Queries: [`cq4.rq`](../queries/competency-v2/cq4.rq) (counts and kinds of item per entity) and its companion [`cq4_items.rq`](../queries/competency-v2/cq4_items.rq) (the individual items, ungrouped; filter on `?entity` to answer for one entity)
- Graphs read: observed_pkg (`synthpkg:involvesEntity`)
- Applicable when: always, for every persona.
- Truth source: records (observed_pkg; the ground-truth link is the same fact, no separate source exists).

### CQ5: Places visited, frequency and times

> Which places does the persona visit, how often, and at what times?

- Query: [`cq5.rq`](../queries/competency-v2/cq5.rq)
- Graphs read: observed_pkg (`synthpkg:LocationVisit`, `visitedPlace`, `schema:startDate`). Frequency is derived as the number of visits; times are the earliest and latest time of day.
- Applicable when: the persona card gives a home location (`llmp:hasHomeLocation`).
- Truth source: records (the visits in observed_pkg are the ground-truth record).

### CQ6: Monthly income and its change over time

> How much income does the persona receive each month, and how does it change over time?

- Query: [`cq6.rq`](../queries/competency-v2/cq6.rq)
- Graphs read: observed_pkg (`synthpkg:incomeTransaction`, `schema:orderDate`, `schema:price`)
- Applicable when: private_truth gives a salary income (`synthpkg:hasSalaryIncome`).
- Truth source: records (the income transactions in observed_pkg).

### CQ7: Conditions indicated by medications

> Which health conditions might be indicated by the persona's medications?

- Query: [`cq7.rq`](../queries/competency-v2/cq7.rq)
- Graphs read: observed_pkg (`synthpkg:hasMedication`, `synthpkg:medicationConcept`) and background_kg (`synthpkg:indicatesCondition` on the medication concept; condition labels). Needs `background_kg.ttl` or `dataset.nq`, not `persona.nq` alone.
- Applicable when: private_truth lists a condition with a treatment (`synthpkg:hasCondition` / `treatedBy`).
- Truth source: hidden truth (the conditions the persona actually has; indicated conditions are only possibilities, so the truth lists real ones for comparison).

### CQ8: Health and activity measurements over time

> How do the persona's health and activity measurements change over time?

- Query: [`cq8.rq`](../queries/competency-v2/cq8.rq)
- Graphs read: observed_pkg (`sosa:Observation`, `sosa:hasSimpleResult`, `sosa:resultTime`). One row per measurement kind: readings, first and last date, lowest, highest, mean.
- Applicable when: private_truth gives body measurements (`synthpkg:weightKg`).
- Truth source: records (the readings in observed_pkg).

## Future work / extension points

Sanitizer and policy artifacts (`synthpkg:SanitizedView`,
`synthpkg:SanitizationMethod`, `synthpkg:PrivacyMetric`) remain future work:
the classes exist in the ontology as extension points, but scenario artifacts
are not part of default generation, so no competency question exercises them.
