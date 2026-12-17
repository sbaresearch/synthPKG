# Question answering on SynthPKG-60

We evaluated a text-to-SPARQL baseline on **263 questions from nine templates** across 60 synthetic personas. DeepSeek-V4-Pro generated a SPARQL query for each question. We executed the query on the persona’s observed graph and compared the answer with the reference answer.

## Results

| Personas | Questions | Schema only · mean F1 | Schema + 3 examples · mean F1 |
|---|---:|---:|---:|
| All 60 | 263 | 0.399 | 0.658 |
| 12 test personas | 51 | 0.431 | 0.686 |

The 51 test questions are included in the 263 questions. Each score is the mean over questions. Both settings use exactly the same questions.

## Questions and scores by template

The table preserves the question wording from the generator. `{name}` stands for the persona’s name. `{arg}` is a meeting title for `t51` and a calendar month in `YYYY-MM` format for `t56`.

| ID | Question template | Questions | Schema F1 | With examples F1 |
|---|---|---:|---:|---:|
| `t07` | What is the most frequent transaction category for `{name}`? (ties: alphabetical first) | 24 | 0.125 | 1.000 |
| `t09` | What currency does `{name}` use for transactions? | 24 | 0.792 | 1.000 |
| `t18` | What are the names of `{name}`'s contacts whose role is 'doctor'? | 25 | 0.200 | 0.680 |
| `t19` | How many of `{name}`'s contacts have the role 'colleague'? | 25 | 0.880 | 1.000 |
| `t20` | What city does `{name}` live in? | 25 | 0.000 | 0.040 |
| `t24` | What visit purposes are recorded for `{name}`'s location visits? | 25 | 0.720 | 1.000 |
| `t35` | Which of `{name}`'s contacts also appear as a participant in the call log? | 25 | 0.000 | 0.040 |
| `t51` | Does `{name}` have a recurring meeting titled "`{arg}`"? | 41 | 0.341 | 0.732 |
| `t56` | Does `{name}` have a medical appointment in the month "`{arg}`" (YYYY-MM) and a pharmacy transaction in that same month? | 49 | 0.490 | 0.531 |

<details>
<summary>Test results by template</summary>

| ID | Topic | Test questions | Schema F1 | With examples F1 |
|---|---|---:|---:|---:|
| `t07` | Most frequent transaction category | 5 | 0.200 | 1.000 |
| `t09` | Transaction currency | 5 | 0.600 | 1.000 |
| `t18` | Contacts with the doctor role | 1 | 0.000 | 1.000 |
| `t19` | Number of colleagues | 5 | 0.800 | 1.000 |
| `t20` | Home city | 5 | 0.000 | 0.000 |
| `t24` | Purposes of recorded visits | 5 | 0.600 | 1.000 |
| `t35` | Contacts in the call log | 4 | 0.000 | 0.000 |
| `t51` | Recurring meeting by title | 10 | 0.300 | 0.700 |
| `t56` | Medical appointment and pharmacy transaction in the same month | 11 | 0.727 | 0.636 |

</details>

## Evaluation

**Selection.** We reviewed the wording and reference queries and selected templates that can be answered from the observed graph. We excluded questions asking for totals already supplied in the schema summary. The question about the number of colleagues remains because it requires filtering contacts by role. We included every sampled question from the nine selected templates. This is a retrospective analysis of saved runs, using the original prompts and development examples.

**Reference answers.** The generator fills the question and SPARQL templates with persona-specific values. The authors developed the templates and reference queries with assistance from Claude Opus 5.5. Claude Sonnet 5.5 generated alternative queries without seeing the originals. The benchmark retains questions when the two queries agree on a non-empty result or the same Boolean answer. Both yes and no are valid answers.

**Baseline.** We used DeepSeek-V4-Pro via Azure at the provider’s default temperature with a 4,096-token output limit. The first prompt included the question and a summary of the classes and properties in the graph. The second added three question–query pairs from development personas, ranked by word overlap. We excluded examples from the target persona or template family and used at most one example per family. The model did not receive the target reference query or answer.

**Scoring.** For a SELECT query, F1 measures the overlap between the distinct returned rows and the reference rows, regardless of order. An ASK query scores 1 for the correct Boolean answer and 0 otherwise. Unparseable queries, execution failures and timeouts score 0. No response received partial credit in this subset, so the mean F1 scores equal the exact-match rates. The model matched 105 of 263 answers with the schema alone and 173 with examples. The corresponding test counts were 22 and 35 out of 51.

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

The evaluation files are unchanged since revision `b29a097edcafab8d5d5a80ab4d699d49992f0e16` (SynthPKG v1.0). This folder was added to the repository after that revision.

1. In `results/eval-r3/qa_results.json`, filter `per_persona` to `rate = 0` (no observed records removed) and the conditions `schema` and `schema+fewshot`.
2. Keep the nine template IDs in the table. Pair records by **persona path and question ID**. The question ID alone repeats across personas.
3. Join the pairs with `results/eval-r3/qa_sample.json` using `persona/qid` to recover the split. Confirm that all 263 pairs have matching reference answers and are answerable from the observed graph; `verify.py --source` performs this check (`answerable_by_condition` true and a non-empty reference answer for every pair).
4. Average the stored `f1` values separately for each condition. Repeat for the 51 pairs whose split is `test`.

The generator defines the question and query templates in `privpkg/generator/qa_benchmark.py`. The released dataset stores the populated questions and queries in `benchmark/qa/<group>/<persona>/qa_questions.json`.

## Files in this folder

| File | Contents |
|---|---|
| `templates.json` | All nine question templates and reference SPARQL templates from the generator. The strings follow Python’s `str.format` syntax. Use the persona IRI for `pid` and an escaped, quoted SPARQL string for `arg`. |
| `question-results.json` | All 263 paired records with persona, question ID, split, template ID, reference answer, F1, exact match and failure flags for each setting. |
| `summary.json` | Overall and test scores for each template, with exact matches and unrounded mean F1. |
| `tutorial-examples.json` | One populated question, reference query and verified answer per template from SynthPKG-2. |
| `verify.py` | Python 3 script that recalculates both tables without network access or model calls. |
| `question-files.sha256` | Checksums for the 60 released persona question files, taken from `EVALUATED-SHA256SUMS`. |

Run the following command from the repository root to compare all 263 records with the original saved runs in `results/eval-r3/` (`qa_results.json` and `qa_sample.json`).

```sh
python results/eval-r3/qa-subset-263/verify.py --source results/eval-r3
```

To verify only the bundled scores, run the script without `--source`.

```sh
python results/eval-r3/qa-subset-263/verify.py
```

The saved scoring records identify each question by persona and ID. To add the original wording and reference SPARQL for every instance from an extracted SynthPKG-60 release, run the command below. `--dataset` requires the extracted full `synthpkg-60-v1.0` archive, which contains `benchmark/qa/`; this repository has no `benchmark/` folder. `scripts/download_core.py` extracts it to `data/synthpkg-60-v1.0` by default. The script verifies the source checksums before writing a new file. The saved results do not contain the generated model queries or predicted result rows.

```sh
mkdir -p out
python results/eval-r3/qa-subset-263/verify.py --dataset data/synthpkg-60-v1.0 --out out/questions-with-text.json
```

## Attribution

Andreas Ekelhart, Cristóbal Veas and Fajar J. Ekaputra. [SynthPKG v1.0](https://doi.org/10.5281/zenodo.25186126). The selection and score summaries above were derived from the released evaluation. Synthetic data © 2026 SBA Research, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The original third-party notices apply.
