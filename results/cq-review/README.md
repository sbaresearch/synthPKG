# Manual review of competency-question results

A co-author (an ontology engineer who was involved in neither the formulation of the competency questions nor the design of the data generator) reviewed the results of the eight competency questions CQ1-CQ8 (`queries/competency-v2/`) on SynthPKG-60: 8 CQs x 3 personas = 24 cases.

## Sampling

Three personas per CQ, chosen with a fixed random seed so that no locale or archetype repeats within a CQ. (The review sheet does not state the seed value.) For CQ4, CQ5, CQ6 and CQ8 each case looks at one sampled entity, place, measurement type or time window.

## What the reviewer did

For each case the reviewer compared the query result ("Answer from the dataset") with the underlying data ("What the data shows") and answered Yes, No or Not sure in the "Correct?" column:

- CQ1, CQ3: the persona card.
- CQ2, CQ4, CQ5, CQ6, CQ8: the individual records in the observed graph.
- CQ7: the medication-to-condition links in the background graph.

Odd data (for example implausible values) was noted in the comment but did not make an answer "No".

## Outcome

| Verdict | Cases | Where |
|---|---:|---|
| Yes | 20 | all other cases |
| No | 3 | CQ3 (rows 7-9): the returned interests are similar to the persona card but not the same (specific vs. broader interests, i.e. granularity) |
| Not sure | 1 | CQ6 (row 18): the second part of the question is not answered |

## Files

| File | Contents |
|---|---|
| `review.csv` | The 24 reviewed cases with the reviewer's verdict and comment. |
| `queries.csv` | The SPARQL queries that produced the answers (as shown to the reviewer). |
