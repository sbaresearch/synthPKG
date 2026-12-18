# Question answering on SynthPKG-60

We evaluated a text-to-SPARQL baseline on **214 questions from nine templates** across 48 synthetic personas. DeepSeek-V4-Pro generated a SPARQL query for each question. We executed the query on the persona’s observed graph and compared the answer with the reference answer.

## Results

| Personas | Questions | Schema only · mean F1 | Schema + 3 examples · mean F1 |
|---|---:|---:|---:|
| All 48 | 214 | 0.407 | 0.654 |

Each score is the mean over questions. Both settings use exactly the same questions.

**Which personas are evaluated.** 12 randomly selected personas provide the few-shot examples and are not evaluated (listed in `meta.dev_personas` of `results/eval-r3/qa_results.json`). The remaining 48 personas are evaluated.

## How the questions were selected

The benchmark was built in three steps. The counts come from `results/eval-r3/results/qa_gate.json` and `results/eval-r3/qa_sample.json`.

| Step | Count |
|---|---:|
| Question templates in the generator | 52 |
| Templates dropped by the quality gate | 5 |
| Templates kept | 47 |
| Questions asked on SynthPKG-60 | 3,946 |
| Questions dropped (total) | 272 |
| Questions dropped because their template was dropped | 252 |
| Questions dropped because both queries returned an empty result | 20 |
| Questions kept | 3,674 |
| Questions sampled for the QA run (seed 0, stratified by template and answer type, 47 strata) | 1,500 |
| Nine selected templates, 48 evaluation personas (example personas removed) | 214 |

The nine templates are the ones described under "Selection" below: we reviewed the wording and reference queries and selected templates that can be answered from the observed graph.

## Questions by template

The table preserves the question wording from the generator. `{name}` stands for the persona’s name. `{arg}` is a meeting title for `t51` and a calendar month in `YYYY-MM` format for `t56`. `t35` and `t56` combine several life domains (cross-domain, 60 questions); the other seven templates are single-domain (154 questions). `verify.py` prints the scores per scope: single-domain 0.435 / 0.766, cross-domain 0.333 / 0.367.

| ID | Question template | Questions | Domains |
|---|---|---:|---|
| `t07` | What is the most frequent transaction category for `{name}`? (ties: alphabetical first) | 19 | single |
| `t09` | What currency does `{name}` use for transactions? | 18 | single |
| `t18` | What are the names of `{name}`'s contacts whose role is 'doctor'? | 20 | single |
| `t19` | How many of `{name}`'s contacts have the role 'colleague'? | 20 | single |
| `t20` | What city does `{name}` live in? | 22 | single |
| `t24` | What visit purposes are recorded for `{name}`'s location visits? | 21 | single |
| `t35` | Which of `{name}`'s contacts also appear as a participant in the call log? | 22 | cross |
| `t51` | Does `{name}` have a recurring meeting titled "`{arg}`"? | 34 | single |
| `t56` | Does `{name}` have a medical appointment in the month "`{arg}`" (YYYY-MM) and a pharmacy transaction in that same month? | 38 | cross |

## Evaluation

**Selection.** We reviewed the wording and reference queries and selected templates that can be answered from the observed graph. We excluded questions asking for totals already supplied in the schema summary. The question about the number of colleagues remains because it requires filtering contacts by role. We included every sampled question from the nine selected templates, then removed the questions of the 12 example personas.

**Reference answers.** The generator fills the question and SPARQL templates with persona-specific values. The authors developed the templates and reference queries with assistance from Claude Opus 5.5. Claude Sonnet 5.5 generated alternative queries without seeing the originals. The benchmark retains questions when the two queries agree on a non-empty result or the same Boolean answer. Both yes and no are valid answers.

**Baseline.** We used DeepSeek-V4-Pro via Azure at the provider’s default temperature with a 4,096-token output limit. The first prompt included the question and a summary of the classes and properties in the graph. The second added three question–query pairs from the 12 example personas, ranked by word overlap. We drew examples only from the example personas and excluded examples from the target persona or template family and used at most one example per family. The model did not receive the target reference query or answer.

**Scoring.** For a SELECT query, F1 measures the overlap between the distinct returned rows and the reference rows, regardless of order. An ASK query scores 1 for the correct Boolean answer and 0 otherwise. Unparseable queries, execution failures and timeouts score 0.

## Reference queries and worked examples

These nine examples use the **SynthPKG-2 tutorial persona** `AT_student/persona_001`. Each query was executed on that persona’s `observed_pkg.ttl`. The scores above come from SynthPKG-60. Expand a question to see its answer and runnable reference query.

<details>
<summary>t07 · What is the most frequent transaction category for Marcel Schüller? (ties: alphabetical first)</summary>

**Reference answer**  
`grocery`

```sparql
PREFIX synthpkg: <https://w3id.org/synthpkg/>

SELECT ?cat WHERE {
  <https://w3id.org/synthpkg/data/AT_student/persona_001> synthpkg:hasTransaction ?t .
  ?t synthpkg:transactionCategory ?c .
  BIND(STR(?c) AS ?cat)
}
GROUP BY ?cat
ORDER BY DESC(COUNT(DISTINCT ?t)) ?cat
LIMIT 1
```

</details>

<details>
<summary>t09 · What currency does Marcel Schüller use for transactions?</summary>

**Reference answer**  
`EUR`

```sparql
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX schema: <https://schema.org/>

SELECT DISTINCT ?cur WHERE {
  <https://w3id.org/synthpkg/data/AT_student/persona_001> synthpkg:hasTransaction ?t .
  ?t schema:priceCurrency ?cur
}
```

</details>

<details>
<summary>t18 · What are the names of Marcel Schüller's contacts whose role is 'doctor'?</summary>

**Reference answer**  
`Dr. Milan Varga`

```sparql
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX schema: <https://schema.org/>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>

SELECT DISTINCT ?n WHERE {
  <https://w3id.org/synthpkg/data/AT_student/persona_001> schema:knows ?c .
  ?c synthpkg:contactRole ?role ;
    foaf:name ?n .
  FILTER(STR(?role) = 'doctor')
}
```

</details>

<details>
<summary>t19 · How many of Marcel Schüller's contacts have the role 'colleague'?</summary>

**Reference answer**  
`0`

```sparql
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX schema: <https://schema.org/>

SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE {
  <https://w3id.org/synthpkg/data/AT_student/persona_001> schema:knows ?c .
  ?c synthpkg:contactRole ?r .
  FILTER(STR(?r) = 'colleague')
}
```

</details>

<details>
<summary>t20 · What city does Marcel Schüller live in?</summary>

**Reference answer**  
`Sankt Pölten`

```sparql
PREFIX llmp: <https://w3id.org/llm-persona#>
PREFIX schema: <https://schema.org/>

SELECT ?city WHERE {
  <https://w3id.org/synthpkg/data/AT_student/persona_001> llmp:hasHomeLocation ?h .
  ?h schema:addressLocality ?city
}
```

</details>

<details>
<summary>t24 · What visit purposes are recorded for Marcel Schüller's location visits?</summary>

**Reference answer**  
`bakery`, `bank`, `bookshop`, `cafe`, `cinema`, `clothes_shop`, `commute_arrive`, `commute_depart`, `commute_return`, `gym`, `language_school`, `medical_appointment`, `park`, `pharmacy`, `post_office`, `restaurant`, `supermarket`

```sparql
PREFIX synthpkg: <https://w3id.org/synthpkg/>

SELECT DISTINCT ?t WHERE {
  <https://w3id.org/synthpkg/data/AT_student/persona_001> synthpkg:hasLocationVisit ?v .
  ?v synthpkg:visitPurpose ?t
}
```

</details>

<details>
<summary>t35 · Which of Marcel Schüller's contacts also appear as a participant in the call log?</summary>

**Reference answer**  
`Alex Marx`, `Carina Rausch`, `Catharina Heller`, `Cecilia Fuhrmann`, `Dipl.-Ing. Melina Klaus`, `Dr. Milan Varga`, `Elvira Seifert`, `Estelle Gartner`, `Ferdinand Köck`, `Fridolin Eibl`, `Jannik Schüller`, `Katharina Bauer`, `Laurin Steinböck`, `Lia Klotz`, `Lilian Pröll`, `Liliane Schmied`, `Lola Günther`, `Manuel Hofstätter`, `Marvin Trimmel`, `Nathan Kaltenbrunner`, `Nikola Landl`, `Nikolai Schwaiger`, `Rosalie Hartl`, `Steven Gritsch`, `Timon Ortner`, `Viktoria Wurzer`

```sparql
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX schema: <https://schema.org/>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>

SELECT DISTINCT ?cname WHERE {
  <https://w3id.org/synthpkg/data/AT_student/persona_001> schema:knows ?c .
  ?c foaf:name ?cname .
  <https://w3id.org/synthpkg/data/AT_student/persona_001> synthpkg:hasCall ?call .
  ?call synthpkg:callWith ?c
}
```

</details>

<details>
<summary>t51 · Does Marcel Schüller have a recurring meeting titled "Seminar (Zoom)"?</summary>

**Reference answer**  
Yes

```sparql
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX schema: <https://schema.org/>

ASK {
  ?e schema:attendee <https://w3id.org/synthpkg/data/AT_student/persona_001> ;
    synthpkg:isRecurring true ;
    schema:name ?n .
  FILTER(STR(?n) = "Seminar (Zoom)")
}
```

</details>

<details>
<summary>t56 · Does Marcel Schüller have a medical appointment in the month "2024-12" (YYYY-MM) and a pharmacy transaction in that same month?</summary>

**Reference answer**  
Yes

```sparql
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX schema: <https://schema.org/>

ASK {
  ?a schema:attendee <https://w3id.org/synthpkg/data/AT_student/persona_001> ;
    schema:medicalSpecialty ?s ;
    schema:startDate ?ad .
  <https://w3id.org/synthpkg/data/AT_student/persona_001> synthpkg:hasTransaction ?tx .
  ?tx synthpkg:transactionCategory ?tc .
  FILTER(STR(?tc) = 'pharmacy') ?tx schema:orderDate ?pd .
  FILTER(SUBSTR(STR(?ad), 1, 7) = "2024-12" && SUBSTR(STR(?pd), 1, 7) = "2024-12")
}
```

</details>

## Reproducing the scores

1. In `results/eval-r3/qa_results.json`, drop the 12 example personas (`meta.dev_personas`) and filter `per_persona` to `rate = 0` (the released graphs) and the conditions `schema` and `schema+fewshot`.
2. Keep the nine template IDs in the table. Pair records by **persona path and question ID**. The question ID alone repeats across personas.
3. Join the pairs with `results/eval-r3/qa_sample.json` using `persona/qid` to confirm that the example personas are excluded. Confirm that all 214 pairs have matching reference answers and are answerable from the observed graph; `verify.py --source` performs this check (`answerable_by_condition` true and a non-empty reference answer for every pair).
4. Average the stored `f1` values separately for each condition.

The generator defines the question and query templates in `privpkg/generator/qa_benchmark.py`. The released dataset stores the populated questions and queries in `benchmark/qa/<group>/<persona>/qa_questions.json`.

## Files in this folder

| File | Contents |
|---|---|
| `templates.json` | All nine question templates and reference SPARQL templates from the generator. The strings follow Python’s `str.format` syntax. Use the persona IRI for `pid` and an escaped, quoted SPARQL string for `arg`. |
| `question-results.json` | All 214 paired records with persona, question ID, template ID, reference answer, F1, exact match and failure flags for each setting. |
| `summary.json` | Overall and per-template scores (unrounded mean F1 and further counts). |
| `tutorial-examples.json` | One populated question, reference query and verified answer per template from SynthPKG-2. |
| `predictions.jsonl` | One line per question and setting (428): question text, raw model output, the SPARQL query that was executed, predicted rows on the observed graph (first 200 rows; `predicted_n_rows` is the full count), reference answer, F1 and exact match. Rebuilt offline from the original response cache by `scripts/qa_recover_predictions.py`. |
| `verify.py` | Python 3 script that recalculates the overall, per-template and single-/cross-domain scores without network access or model calls. |
| `question-files.sha256` | Checksums for the 48 evaluated persona question files, taken from `EVALUATED-SHA256SUMS`. |

Run the following command from the repository root to compare all 214 records with the original saved runs in `results/eval-r3/` (`qa_results.json` and `qa_sample.json`).

```sh
python results/eval-r3/qa-eval-48/verify.py --source results/eval-r3
```

To verify only the bundled scores, run the script without `--source`.

```sh
python results/eval-r3/qa-eval-48/verify.py
```

The saved scoring records identify each question by persona and ID. To add the original wording and reference SPARQL for every instance from an extracted SynthPKG-60 release, run the command below. `--dataset` requires the extracted full `synthpkg-60-v1.0` archive, which contains `benchmark/qa/`; this repository has no `benchmark/` folder. `scripts/download_core.py` extracts it to `data/synthpkg-60-v1.0` by default. The script verifies the source checksums before writing a new file.

```sh
mkdir -p out
python results/eval-r3/qa-eval-48/verify.py --dataset data/synthpkg-60-v1.0 --out out/questions-with-text.json
```

## Attribution

Andreas Ekelhart, Cristóbal Veas and Fajar J. Ekaputra. [SynthPKG v1.0](https://doi.org/10.5281/zenodo.25186126). The selection and score summaries above were derived from the released evaluation. Synthetic data © 2026 SBA Research, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The original third-party notices apply.
