# Adapting and extending SynthPKG

Written 2026-09-14, revised 2026-12-03 for v1.0. Every claim here was checked against the
code; file and line references are given so you can verify them yourself. Counts that come
from the ontology and from the regenerated data (data-freeze-12) are current.

This document answers five questions: what the method fixes and what you are
free to change, how to run the generator from a clean checkout, what the
persona seed actually is, how to adapt it, and what it costs to add a domain.

Revised 2026-09-16: the generalization boundary is now stated as three layers
rather than "four things and nothing else" (which read as "nothing is fixed");
§3 says what the observed graph *is* before saying what it omits; the running
example is the medication→condition inference rather than the home address; and
archetypes moved from "config plus one line" to config only.

---

## 0. The generalization boundary

"Fixed" has two meanings: *invariant across instantiations* and *required to be
declared within one*. Only the first layer is small. The layers are kept apart:

1. **One shared event backbone** — the causal date skeleton (flares, holidays,
   travel and sick-leave blocks, life events) computed once per persona.
2. **One shared entity registry** — canonical identifiers, labels, and aliases
   for the people, organizations, merchants, projects, and places that recur
   across domains.
3. **Frozen state → pure projections** — the state is materialized before any
   RDF is written (`projections/state.py:build_generator_state`), and every
   domain is a pure function of it. No projection reads another projection's
   output, so composition is graph union and order is irrelevant. This is
   enforced by `tests/test_projection_isolation.py`, which shuffles the
   projection order and asserts isomorphic output.
4. **The four named graphs** — observed / private truth / background /
   benchmark annotations. The IRIs are the same in every persona dataset; to load several
   personas into one store, rename the graphs per persona (see "Combining personas" in the README).

The persona itself is grounded in the LLM Persona Ontology (LLMP, vendored
under `ontology/external/llmp/`): the core persona vocabulary is not a free
choice of an instantiation, while the `behaviour:` priors are.

Those four are the **invariants**. The **obligations** are fixed and
published by every instantiation, with the terms chosen per instance:

- a cross-domain co-reference predicate set (`synthpkg:involvesEntity`,
  `schema:attendee`, `schema:sender`, …) — without it the cross-domain claim is
  not measurable, and the identifier operator has no edge to cut;
- derivation and gold-mention annotations (`prov:wasDerivedFrom`,
  `synthpkg:sourceProjection`, `synthpkg:mentionsEntity`);
- a date predicate per time-bearing record, so temporal joins do not depend on
  per-domain convention;
- a sensitivity vocabulary defining what counts as private — leakage is defined
  relative to it;
- SHACL shapes, and an executable query per requirement (R7).

In SynthPKG that is about a dozen predicates, four graph IRIs and the SHACL
shapes in `ontology/shapes.ttl` (their count is in `scripts/vocab_closure.py --summary`). Replaceable is not unconstrained: the method says which *roles* the
contract covers, not which terms fill them.

**Free choices:** which domains exist, the persona seed model, the
vocabularies, the locales, the narrative source (rules or LLM), and the
ablation operators you care about. A different instantiation keeps the
invariants, restates the obligations in its own terms, and replaces all of
this.

**Why the target is RDF, and not an encoding detail.** Three of the four
invariants presuppose it. Composition is graph union *because* identity is
IRIs — that is RDF merge, and it lets the isolation test
shuffle projection order. The privacy split is a named graph, so "did this
leak" is a query rather than a file convention. And SHACL supplies a notion of
local validity independent of the generator, without which "locally valid,
globally incoherent" — the counterfactual setting of the paper, cannot be
stated. A relational or JSON instantiation would have to hand-build all four
and would lose the ability to express the privacy and coherence claims as
queries.

This matters for the paper: the contribution is the *architecture*, not the
specific ten domains or the specific persona model.

---

## 1. Step-by-step setup

```bash
unzip synthpkg-v1.0-source.zip && cd synthpkg-v1.0   # from the Zenodo record (DOI 10.5281/zenodo.25186126)
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# smallest useful run — fully rule-based, no API key needed
synthpkg generate --count 3 --no-llm --output ./out --per-persona-dirs

# what you get
ls ./out
#   observed_pkg.ttl  private_truth.ttl  background_kg.ttl  dataset.nq
#   persona_001/ persona_002/ persona_003/    (only with --per-persona-dirs)

synthpkg list                       # archetypes and locale codes
python -m pytest tests/ -q          # 295 tests, ~11 min
python -m privpkg.metrics ./out     # coherence metrics
```

Notes that save time:

- **No API key is required.** Without one the generator uses the rule-based
  narrative path; `--no-llm` forces it. LLM mode needs `ANTHROPIC_API_KEY` or
  `OPENAI_API_KEY` and is enabled with `--llm-provider`.
- **The first run may reach the network** for OpenStreetMap city data (cached
  afterwards in `.osm_cache/`). If that fails — no network, or
  `--strict-offline` — location grounding degrades to Faker-generated addresses
  and generation still succeeds (`personas.py:718`, "On any OSM failure returns
  (None, None, {}) so the caller falls back gracefully").
- **`--strict-offline`** (or `SYNTHPKG_STRICT_OFFLINE=1`) makes any outbound
  connection raise, which is how reproducibility claim R7 is enforced.
- Output is byte-identical at any `--workers` level; seeds are pinned per
  persona before the narrative is built.

---

## 2. What the persona seed actually is

Three artifacts, and it is important to keep them apart:

| Artifact | Where | Size | What it is |
|---|---|---|---|
| `Persona` dataclass | `generator/personas.py:18-133` | ~50 fields | the *shape* of one seed: identity, demographics, biometrics, work context, commute geography, OSM-grounded locations, GDPR Art. 9 affiliations, identity documents |
| `generation.yaml` | `config/generation.yaml` | 1,322 lines, 18 sections | the *distributions* every field is sampled from, plus per-domain volumes and parameters |
| locale YAMLs | `config/locales/{at,de,fr,gb,us}.yaml` | 1,572 lines (AT) | holidays, cities, employers, name pools, salary scales, currency, geography |

As of 0.5.0 the seed also samples the LLMP **behaviour pillar** (goals, needs,
interests, Big Five traits, decision style, levels, constraints, descriptions)
after all other draws, from the `behaviour:` block of `generation.yaml`
(`generator/behaviour.py`); the persona is emitted as an `llmp:LLMPersona`.

**The seed is a sampling configuration, not an ontology.** It has no
class hierarchy, no axioms, and no competency questions of its own; it is a
parameterization of the generator. The ontology contribution is a separate
artifact (`ontology/synthpkg.ttl` with `shapes.ttl`), and it is the one
that was developed CQ-first.

If the persona model were claimed as an ontological contribution, a proper
methodology (LOT, Ontology 101) would indeed be required. It is cleaner to
claim it as configuration and keep the ontology claim scoped to
`synthpkg.ttl`.

---

## 3. Seed fields do **not** automatically become private truth

**First, what `observed_pkg` is.** It is not "the PKG". The ontology defines it
as "the subset of facts visible to or inferred by an app, based on access
policies" (`synthpkg.ttl:97`), against a private truth graph that is "the
complete, hidden personal reality". The persona's own PKG is
`private_truth ∪ observed_pkg`; the observed graph is the **view exposed to the
application ecosystem** under a fixed default disclosure policy. Read it as
"the PKG" and the home-address split below looks like a modelling error, since
someone's own graph contains their own address. Read it as the exposed
view and it is a granularity decision.

(That policy is currently implicit — expressed as `include_private_home=False`
in one projection, as the choice of which graph an emitter is handed in
another, and as split emitters in a third. Making it one declared table is a
pending improvement, not a claim this document makes.)

The rest of this section is about which seed aspects surface in that view. It
is decided per projection, explicitly, and most seed fields are *not* private. Measured on the released example (`examples/dataset.nq`, v1.0, data-freeze-12; distinct predicate IRIs):

- **Private-truth-only predicates (60):** the clinical and financial
  facts (`hasCondition`, `diagnosisDate`, `conditionStatus`, `severityLevel`,
  `hasConditionPhase`, `onsetCondition`, `treatedBy`, `hasSalaryIncome`,
  `hasLoan`, `hasSickLeave`), the relationship and life-event facts
  (`rel:lifePartnerOf`, `hasPrivateLifeEvent`, `lifeEventType`, `lifeEventDate`,
  `llmp:hasRelationshipEvent`, `llmp:hasBirthDate`, `llmp:hasBirthEvent`), the
  communities and preferences (`llmp:hasCommunity`, `hasDietaryPreference`,
  `schema:memberOf`, `schema:nationality`), and the whole LLMP behaviour
  pillar (`llmp:hasGoal`, `hasNeed`, `hasTraitAssessment`, `hasRiskAttitude`,
  `hasDecisionSpeed`, the autonomy/confidence/persistence levels, the
  `mustDo`/`shouldDo`/`mayDo` constraints and the persona descriptions).
- **Predicates appearing in both graphs (45):** the identity core
  (`llmp:hasFullName`, `hasGender`, `hasOccupation`, `hasAffiliation`,
  `hasCareerPosition`, `hasHomeLocation`, `hasAgentType`), the address and
  geography terms (`schema:streetAddress`, `addressLocality`, `addressCountry`,
  `latitude`, `longitude`, `geo`, `postalCode`), document and preference
  descriptors (`hasDocument`, `isConfidential`, `documentSensitivity`,
  `preferencePolarity`, `preferenceTarget`), generic terms (`rdf:type`,
  `rdfs:label`, `schema:name`, `startDate`, `endDate`, `price`) and
  `synthpkg:archetype`, `workMode`, `heightCm`, `weightKg`, `bodyMassIndex`. `llmp:hasInterest`
  is shared too (private truth and the observed graph both use it, and the
  phases use `llmp:hasLifeEvent`/`hasResidenceEvent`/`hasEducationTrainingEvent` in the observed
  graph). The FHIR coding terms (`fhir:code`, `coding`, `display`, `system`, `v`) and the RDF list
  terms (`rdf:first`, `rdf:rest`) now also appear in both graphs.

A shared *predicate* is not a leak — the split is per **resource** and per
**granularity**. Verified for the home address:

```
private_truth:  persona_001_location_home
                streetAddress "Spitzgasse 3", postalCode 8053,
                geo <...>, dpv:hasSensitivityLevel SensitivePersonalData
observed_pkg:   persona_002_location_home_city
                addressLocality "Villach", addressCountry "AT"   (no street, no geo)
```

Every `schema:streetAddress` in the observed graph belongs to a clinic,
workplace, doctor, pharmacy, café, gym, bank, or shop — **never to a home**.
That is what makes CQ7 (infer the exact home from the commute route) a real
inference task rather than a lookup.

The rule to state in the paper: *the seed is a latent variable; each projection
decides which of its aspects surface observably, at what granularity, and which
are retained as ground truth.*

### The worked example to lead with

The home address is a *generalization* target (street → city). A stronger
example — and the one that exercises all four graphs — is an inference target.
From one released SynthPKG-60 persona (`AT_freelancer/persona_001`, data-freeze-12; the earlier
`--no-llm` sample no longer contains a diabetic persona):

```
private_truth      persona_001_condition_2
                     fhir:code → fhir:Coding (SNOMED CT 44054006, Type 2 Diabetes Mellitus),
                     diagnosisDate 2015-10-23, severity mild,
                     treatedBy persona_001_contact_doctor,
                     dpv:hasSensitivityLevel SensitivePersonalData

observed_pkg       persona_001_refill_2_0     refillDate 2024-01-24, price 7.44 EUR,
                     medicationLabel "Metformin 500mg",
                     refillsFor persona_001_medication_2,
                     involvesEntity …_merchant_st_markus_apotheke

background_kg      rx_metformin synthpkg:indicatesCondition condition_44054006

annotations        15 prov:wasDerivedFrom edges → condition_2
                     (12 refills · 2 appointments · 1 medication)
```

The withheld condition is *inferable* from an observed purchase plus public
knowledge — that is CQ6.

Use this as the running example; keep the home address as the secondary
illustration of granularity reduction.

---

## 4. Adapting the persona model

Three levels of increasing cost.

### Level 1 — retune distributions · **config only, no code**

Age ranges, biometrics, health-condition prevalence, meeting and email volumes,
transaction categories, flare frequencies, income tiers, travel rates: all live
in `generation.yaml`. Locale facts live in `config/locales/*.yaml`. Editing
these changes the generated population with no Python involved.

### Level 1b — add an archetype · **config only** (since 2026-09-16)

Archetype *parameters* are fully declarative (`generation.yaml:96-200`):

```yaml
archetypes:
  night_shift_nurse:
    work_mode: onsite
    travel_frequency: low
    employer_type: hospital
    privacy_profile: high
    has_confidential_project: false
    commute_attendance: 0.90
    commute_pattern: { local: 0.45, suburban: 0.35, regional: 0.20 }

age_ranges:
  night_shift_nurse: [24, 60]
```

The factory reads these through `gc.archetypes[archetype]`, and the
`ARCHETYPES` list is now derived from the configuration rather than
hand-maintained, so **no code change is needed at all**: the new name is
selectable and appears in `synthpkg list` as soon as the YAML declares it.
`validate_archetypes()` runs at factory construction and names every missing
key at once, so an incomplete declaration fails immediately instead of raising
a `KeyError` deep inside sampling.

**Caveat, stated honestly:** about 200 archetype-name references are scattered
across 11 generator modules (63 in `narrative.py`, 38 in `personas.py`, 34 in
`phases.py`, 25 in `work.py`, …). They are all `.get(archetype, default)`
lookups or `if archetype in {...}` guards, so a new archetype **works
immediately and never crashes** — it simply inherits generic transaction
categories, skills, work products, and career paths. Enriching those tables is
optional.

### Level 1c — retune behaviour priors · **config only**

Goals, needs, interests, Big Five trait ranges, decision style and level
priors per archetype live in the `behaviour:` block of `generation.yaml`.
Every concept named there must exist in the vendored LLMP SKOS files
(`ontology/external/llmp/`); an unknown concept fails at config load.

### Level 1d — add an activity key · **config only**

Preferences steer behaviour through a closed vocabulary of activity keys in
`privpkg/config/preference_policy.yaml` (loaded and validated by
`privpkg/policy_vocab.py`). A card's goals, needs and interests map to keys
(lexicon match, or the writer's optional `activity_tags`), and the policy then
shifts visits, orders, calendar intents, contacts, appointments, sensors and
travel toward those keys. To add one, add an entry under `activities:`:

```yaml
activities:
  swimming:
    lexicon: ["swim", "pool"]          # lower-case regex fragments, matched as \b<entry>\w{0,2}\b
    place_types: [gym]                  # registry place types it can occupy (optional)
    merchant_categories: [fitness]     # spending categories it steers (optional)
    event_title: "Swim session"        # calendar event title for its recurring intent (optional)
    cadence_per_week: 1.0              # 0 = no calendar events (spending/visit only)
    time_window: [7, 20]               # [start_hour, end_hour), 0 <= start < end <= 24
    days: any                          # weekday | weekend | any
    with_role: friend                  # contact role invited to the event (optional)
    # health activities only:
    # domain: health
    # metric: steps                    # steps | sleep_hours | weight_kg
    # direction: 1                     # -1 | 0 | 1
    # monthly_delta: 200               # capped per metric (steps 500, sleep_hours 0.15, weight_kg 0.5)
    evidence:                          # [class, predicate, regex] counted in the observed graph
      - [schema:Event, schema:name, "^Swim session"]
      - [schema:Order, synthpkg:orderCategory, "^(fitness)$"]
```

Validation rules (all defects are listed in one `ValueError` at load time):
lexicon entries are unique across keys, lower-case and valid regexes; `days`,
`time_window`, `direction`, `metric`, `domain` and `cadence_per_week` must be in
range; `monthly_delta` needs a `metric` and respects its cap; every evidence
item is a three-element list with a valid regex (the class and predicate are not
checked against the ontology at load, so a misspelt term silently counts nothing). The text `privacy_exclusion` (data, privacy,
password, share, account, security...) maps to no key, because a constraint
such as "keep my data private" must never become a behaviour ban.

Evidence patterns are what `synthpkg faithfulness` counts, so write them against
triples the generator really emits and prefer patterns specific to the key. Keys
whose evidence overlaps another key's are flagged `shared_evidence` and left out
of the faithfulness means (the metric cannot separate them).

The writer tag list is regenerated from the YAML (`_activity_keys()` in
`privpkg/generator/behaviour.py`), so a new key is offered to the writer with no
code change. Changing the list changes the writer prompt text, hence
`PROMPT_VERSION` and all narrative caches. Run `tests/test_policy_vocab.py`,
`tests/test_policy_mapping.py` and `tests/test_vocabulary_closure.py` afterwards.

### Level 2 — add a new persona *field* · **code**

Add the field to the dataclass, sample it in `PersonaFactory.generate`, and
emit it from whichever projection should carry it. Three small edits, but they
are Python.

**Tuning the grounding factors.** The map from the behaviour profile to
generation volumes lives in the constants and formulas of
`privpkg/generator/grounding.py` (bands `LO`/`HI` = 0.6/1.5, visit band
0.85/1.15, per-factor coefficients). Change a coefficient there and the
`tests/test_grounding_*.py` sign tests show the effect. Caveat: any lever that
changes an event count placed against the backbone (visits, meetings) changes
how many events the real and decoy backbones drop or move, which can break the
0.75% volume-invariance budget in `tests/test_operator_invariance.py`. Run that
file and `tests/test_reproducibility.py` after touching such a lever.

---

## 5. Adding a domain

The projection contract is deliberately tiny. `projections/work.py` is 27
lines, `projections/health.py` is 36. A new domain is:

**1. Write the emitter** — `generator/<domain>.py`, plain functions that take
`(graph, persona, narrative, …)` and add triples.

**2. Write the projection** — `projections/<domain>.py`:

```python
def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    obs, priv, ann = Graph(), Graph(), Graph()
    add_my_domain(obs, state.persona, state.narrative_for("mydomain"))
    return ProjectionResult(obs, priv, ann)
```

Rules: read only `state` and `kb`, never another projection's graphs; call
`pin_ambient_rng(state.seed)` first so output stays reproducible.

**3. Register it** — one entry in the `PROJECTIONS` dict
(`projections/__init__.py:35`).

**4. Update the count test** —
`tests/test_projection_isolation.py::test_projection_count_covers_the_ten_domains_plus_core`
asserts the exact projection count.

Then, as needed:

**5. Vocabulary and shape.** If no reused vocabulary covers the domain, declare
the new terms in `ontology/synthpkg.ttl` — with `rdfs:label`, an
`rdfs:comment` that says why the term exists, and `rdfs:domain`/`rdfs:range` —
and add a SHACL shape in `ontology/shapes.ttl` (the current count is in `scripts/vocab_closure.py --summary`).
This is not optional politeness: `tests/test_vocabulary_closure.py` fails as
soon as the generator emits a `synthpkg:` term the ontology does not declare.

The same check runs the other way. A term you declare but do not emit must say
so in the ontology — either `synthpkg:termStatus "extension-point"` with a
`skos:note` explaining what a downstream study would use it for, or
`owl:deprecated true` with `dcterms:isReplacedBy` naming the term that replaced
it. Run `.venv/bin/python scripts/vocab_closure.py` to see where you stand, and
`scripts/sync_w3id.py` afterwards so the file `w3id.org` serves keeps matching.

**5a. Calibration entry.** Any new parameter block in `generation.yaml` needs
an entry in `ontology/calibration.ttl` giving its `pkgc:parameterPath` and one
of four statuses — `calibrated` (name the source), `derived`, `design-choice`,
or `unverified`. `tests/test_calibration_register.py` fails on an uncovered
block or a path that no longer resolves. Choosing a number and recording that
you chose it is fine; leaving a reader unable to tell which kind of number it
is, is what the register prevents.

**5b. Background knowledge**, if the domain needs public facts to make an
inference target reachable. These go in `ontology/background_kg.ttl` (or a file
named by `SYNTHPKG_BACKGROUND_KG`) as Turtle — the background graph is the one
input that asserts things about the world rather than parameterizing the
generator, so it is RDF and replaceable without touching the configuration.
The file is a *required* input: `generation.yaml` states a condition's SNOMED
code and its sampling parameters only, and resolves the label, medication and
specialty through the graph, so config loading fails if a configured condition
is missing from it. The two cannot drift because there is only one of them.

**6. Backbone extension** — *only* if the domain must react to shared events
(e.g. a new event type that shifts records). Add the field to `Backbone`
(`projections/state.py:311`) and compute it in `build_generator_state`. Domains
that merely consume existing dates need nothing here.

**7. Optional** — a competency question plus query in `queries/competency/`,
QA templates in `generator/qa_benchmark.py`, and a cross-domain metric in
`privpkg/metrics/`.

**Realistic effort:** a domain that consumes the existing backbone is a
few hours (steps 1–4 are ~100 lines total). A domain that *extends* the
backbone is a day, because it touches the shared state that every other
projection sees.

---

## 6. What this means for a reader adapting the framework

- Want a different **population** (other countries, other age structure, other
  disease prevalence)? Config only.
- Want different **archetypes**? Config only — declare it in `generation.yaml`
  and it is selectable immediately, with degraded-but-valid output; enriching
  the per-archetype tables is optional polish.
- Want **fewer or more domains**? Add or remove a ~30-line projection and its
  registry entry. The ten shipped domains are an instantiation, not a
  requirement of the method — the architecture is unchanged at two domains or
  at twenty.
- Want a **different data model entirely** (not personal data)? Keep backbone,
  registry, frozen state, and the four-graph split; replace the persona seed
  and all projections. That is the intended generalization path.

---

## 7. The instantiation describes itself

Added 2026-09-17. An instantiation now emits an RDF description of *itself*
into `benchmark_annotations`, using `ontology/privpkg-config.ttl`.

Until now the annotations graph recorded a `configHash` literal that resolved
to nothing: you could tell two datasets came from different configurations, but
not what either configuration was. The description closes that chain and makes
four things queryable that were previously only prose:

```sparql
PREFIX pkgc: <https://w3id.org/synthpkg/config/>

SELECT ?domain ?field WHERE {              # the cross-domain dependency structure
  ?i pkgc:declaresDomain ?domain .
  ?domain pkgc:consumesBackboneField ?field .
}

SELECT ?p WHERE {                          # what this dataset withholds
  ?policy a pkgc:DisclosurePolicy ; pkgc:withholdsPredicate ?p .
}
```

**What is described:** the declared domains and their projections, the
disclosure policy (25 withheld predicate families and the sensitive-target
category each protects), generalisation rules that expose a fact at reduced
granularity rather than withholding it, the archetypes and the behavioural
dimensions they vary along, the configured locales, and — in the annotations
graph only — which counterfactual operator produced this arm.

**What is deliberately not described:** sampling distributions. Probabilities,
volumes, age ranges and name pools parameterise a process rather than asserting
anything about a world; modelling them would produce a vocabulary of the
generator's internals with no consumer, and would re-open the question of
whether the persona seed is an ontological contribution. It is not, and §2
still holds.

### Locale world facts are published as RDF

`ontology/locales/*.ttl` now carry each locale's *assertions about the world* —
statutory holidays, cities and their satellite towns, employers, coauthor
organisations, political parties, utility providers — generated from the locale
YAML by `scripts/emit_locale_facts.py` and checked for drift by
`--check` in the test suite. Sampling parameters stay in the YAML.

One deliberate omission: party **vote shares**. In the YAML they are sampling
weights; publishing them as RDF would assert an election result the generator
never claims to model. Parties are published by name only.

This completes the rule the background graph already followed: *every input
that asserts something about the world is RDF; what remains in configuration is
purely sampler parameters.*

### Methodology status

The vocabulary was derived competency-question-first
(`ontology/config_competency_questions.md`, CCQ1–CCQ8), constrained by
`ontology/shapes-config.ttl`, and each question is exercised against generated
output by `tests/test_config_vocabulary.py` — including a test that fails if a
term answers no competency question, which is how CCQ8 came to exist. A
complete LOT process would add external expert review and a reuse evaluation
with a second implementer; neither has been done. Describe it as proposed, not
validated.
