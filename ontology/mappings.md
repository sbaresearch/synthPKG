# SynthPKG Vocabulary Mappings

> Every `synthpkg:` and `pkgc:` term named in this document is checked against
> the ontology by `scripts/vocab_closure.py` (test:
> `tests/test_vocabulary_closure.py`). A term documented here that the
> vocabulary does not declare fails the suite. Until 2026-09-20 this document described a
> design that the implementation had moved away from in five places.

## Current Namespace Alignment

The ontology and generator now use the canonical custom vocabulary namespace:

```text
https://w3id.org/synthpkg/
```

Generated persona instances use a separate data namespace per persona, and the background graph
its own namespace:

```text
https://w3id.org/synthpkg/data/<CC>_<archetype>/     e.g. https://w3id.org/synthpkg/data/AT_student/persona_001
https://w3id.org/synthpkg/data/background/
```

This follows the distinction between persistent vocabulary identifiers and
generated benchmark instance identifiers.

## Complete Custom-Term Inventory

The complete custom class/property/individual inventory is generated as:

- `reports/swj_artifacts/ontology_quality/custom_terms_inventory.csv`
- `reports/swj_artifacts/ontology_quality/custom_terms_inventory.json`

The inventory contains every custom term in `ontology/synthpkg.ttl`,
including term kind, label/comment coverage, domain/range flags, and a reuse
rationale. The high-level rationale is:

- custom classes are used for SynthPKG benchmark infrastructure, graph
  partitions, sensitive targets, inference paths, sanitization/evaluation
  artifacts, and generated personal-domain constructs where no single reused
  class captures the benchmark role;
- custom object properties link personas, graph artifacts, privacy targets,
  inference paths, and generated-domain resources where reuse would obscure
  benchmark semantics;
- custom datatype properties store generator/benchmark metadata such as
  categories, modes, counters, scores, distances, durations, privacy flags, and
  query strings.

## Quick Reference: Custom Classes to Reused Vocabularies

### Infrastructure

| SynthPKG Class | Reused Vocabulary | Usage |
|---------------|-------------------|-------|
| `synthpkg:BenchmarkInstance` | `prov:Entity` | Benchmark as a whole artifact |
| `synthpkg:PrivateTruthGraph` | `prov:Entity` | Private RDF graph artifact |
| `synthpkg:ObservedGraph` | `prov:Entity` | Observable RDF graph artifact |
| `synthpkg:SanitizedView` | `prov:Entity` | Privacy-processed RDF graph |
| `synthpkg:EvaluationResult` | `prov:Entity` | Metrics and findings artifact |

### Privacy & Sensitivity

| SynthPKG Class | Reused Vocabulary | Alignment |
|---------------|-------------------|-----------|
| `synthpkg:SensitiveTarget` | `prov:Entity` (minimal), maps to `dpv:PersonalData` | Thing that needs protection |
| `synthpkg:SensitiveTargetCategory` | `dpv:PersonalDataCategory` | Classification (health, location, etc.) |
| `synthpkg:HealthCondition` | (instance of `synthpkg:SensitiveTargetCategory`) | Instance: `dpv:HealthData` |
| `synthpkg:ExactHomeLocation` | (instance of `synthpkg:SensitiveTargetCategory`) | Instance: `dpv:LocationData` |
| `synthpkg:PrivateRelationship` | (instance of `synthpkg:SensitiveTargetCategory`) | Instance: `dpv:SocialData` |
| `synthpkg:ConfidentialWorkProject` | (instance of `synthpkg:SensitiveTargetCategory`) | Instance: `dpv:ProfessionalData` |
| `synthpkg:SensitiveAffiliation` | (instance of `synthpkg:SensitiveTargetCategory`) | Instance: `dpv:SensitiveData` |

### Inference & Leakage

| SynthPKG Class | Reused Vocabulary | Usage |
|---------------|-------------------|-------|
| `synthpkg:InferencePath` | `prov:Entity` | Provenance + inference chain |
| `synthpkg:InferenceTemplate` | `skos:Concept` | Reusable pattern (e.g., medication→condition) |
| `synthpkg:LeakageFinding` | `prov:Entity` | Result of privacy evaluation |
| `synthpkg:AttackerQuery` | `prov:Entity` + SPARQL literal | Query as entity + executable code |
| `synthpkg:AttackerModel` | `prov:Entity` | Threat model description |

### Policies & Access Control

| SynthPKG Class | Reused Vocabulary | Alignment |
|---------------|-------------------|-----------|
| `synthpkg:SharingScenario` | `prov:Entity` | Use-case context |
| `synthpkg:AccessPolicy` | `odrl:Policy` | ODRL base for policy |
| `synthpkg:RecipientType` | `skos:Concept` | Classification of data recipient |
| `synthpkg:UtilityQuery` | `prov:Entity` + SPARQL literal | Functional requirement |
| `synthpkg:AppCapability` | `prov:Entity` | App function/feature |

### Sanitization

| SynthPKG Class | Reused Vocabulary | Usage |
|---------------|-------------------|-------|
| `synthpkg:SanitizationMethod` | `prov:Entity` | Privacy technique |
| `synthpkg:Redaction` | ⊆ `synthpkg:SanitizationMethod` + `prov:Entity` | Deletion operation |
| `synthpkg:Generalization` | ⊆ `synthpkg:SanitizationMethod` + `prov:Entity` | Coarsening operation |
| `synthpkg:AccessControl` | ⊆ `synthpkg:SanitizationMethod` + `odrl:Policy` | Access-based filtering |
| `synthpkg:InferencePathAwareSanitizer` | ⊆ `synthpkg:SanitizationMethod` | Proposed algorithm |

### Domain-Specific (Calendar/Scheduling)

| SynthPKG Class | Reused Vocabulary | Alignment |
|---------------|-------------------|-----------|
| `synthpkg:FreeBusyBlock` | ⊆ `time:Interval` | Generalized time block |

### Domain-Specific (Location)

| SynthPKG Class | Reused Vocabulary | Alignment |
|---------------|-------------------|-----------|
| `synthpkg:AbsencePattern` | ⊆ `time:ProperInterval` | Temporal absence (away from home) |
| `synthpkg:LocationGeneralization` | `skos:Concept` | Coarsening level (address→city→country) |

### Domain-Specific (Work)

| SynthPKG Class | Reused Vocabulary | Alignment |
|---------------|-------------------|-----------|
| `synthpkg:ProjectMetadata` | ⊆ `prov:Entity` | Project as artifact |
| `synthpkg:ConfidentialityLevel` | `skos:Concept` | Classification (public/secret) |

### Domain-Specific (Financial)

| SynthPKG Class | Reused Vocabulary | Alignment |
|---------------|-------------------|-----------|
| `synthpkg:Transaction` | ⊆ `schema:Order` | Purchase/payment |
| `synthpkg:Merchant` | ⊆ `schema:Organization` | Payment recipient |

### Domain-Specific (Social)

| SynthPKG Class | Reused Vocabulary | Alignment |
|---------------|-------------------|-----------|
| `synthpkg:ContactRelationship` | ⊆ `foaf:knows` relationship types | Type of connection |

### Metrics

| SynthPKG Class | Reused Vocabulary | Alignment |
|---------------|-------------------|-----------|
| `synthpkg:PrivacyMetric` | `prov:Entity` | Measurement artifact |
| `synthpkg:UtilityMetric` | `prov:Entity` | Measurement artifact |
| `synthpkg:PrivacyUtilityTradeOff` | `prov:Entity` | Analysis artifact |

---

## Scenario-Specific Extensions

### Employer Scheduling Scenario

**Key Classes Used**:
- `synthpkg:FreeBusyBlock` ⊆ `time:Interval`
- `schema:Person` (attendees)
- `schema:Place` (meeting location)
- `schema:MedicalClinic` (clinic appointment; its `schema:medicalSpecialty` reveals the condition category through `synthpkg:associatedConditionCategory`)

**Key Properties**:
- `schema:startDate`, `schema:endDate` (time)
- `schema:attendee` (participants)
- `schema:location` (place)
- `synthpkg:eventCategory` (event kind; privacy is enforced by graph placement)
- `synthpkg:inferenceSequence` (paths to block)

**Inference Paths Tracked**:
```
calendar.event[type=clinic] 
  → schema:medicalSpecialty 
  → synthpkg:associatedConditionCategory (background KG: skos:Concept of the condition)

calendar.event[participant=person1, visibility=private]
  → implied relationship
  → synthpkg:PrivateRelationship

calendar.event[endLocation=implicit_home]
  →
  → synthpkg:ExactHomeLocation
```

**Sanitization in This Scenario**:
- `synthpkg:FreeBusyBlock` replaces detailed event
- Event location generalized to "unavailable"
- Participant names redacted for private events
- Clinical appointment type hidden

### Travel Planner Scenario

**Key Classes Used**:
- `schema:Place` (destination)
- `synthpkg:AbsencePattern` ⊆ `time:ProperInterval` (when away)
- `schema:Person` (companion)
- `schema:Order` (booking)

**Key Properties**:
- `synthpkg:destination` (travel companions are not modelled)
- `time:hasBeginning`, `time:hasEnd` (absence period)

**Inference Paths Tracked**:
```
absence_period [time]
  → inverse: NOT at_frequent_location
  → implies: is_away_from [home]

travel_booking[destination=clinic_city, companion=person2]
  → implies: person1 travels_with person2
  → implies: private_relationship

transaction[merchant_location=destination_city]
  → implies: visited destination_city
  → implies: travel_plan
```

**Sanitization in This Scenario**:
- Provide only binary availability (available/unavailable), not dates
- Hide companion person entities
- Generalize destination to region level
- Hide medical constraints

### Health App Scenario

**Key Classes Used**:
- `sosa:Observation` (wearable data), made by a `sosa:Sensor` hosted on a `sosa:Platform`; the person is the `sosa:hasFeatureOfInterest`
- `fhir:Condition` (diagnosis)
- `schema:Event` (work calendar, filtered out)

**Key Properties**:
- `fhir:code` (CodeableConcept, RxNorm Coding) on `fhir:Medication`
- `sosa:hasSimpleResult`, `sosa:observedProperty`, `sosa:resultTime` (heart rate, activity level)
- `synthpkg:hasMedication`, `synthpkg:medicationConcept`

**Inference Paths Blocked**:
```
work_calendar.event → work_status → income_level (redact work calendar)
contact.work_colleague → work_affiliation → employer (filter contacts)
document[non_health] → unrelated_interests (hide non-health docs)
location[work] → commute_pattern → home_location (coarsen location)
transaction[payment] → insurance_info (hide financial)
```

**Sanitization in This Scenario**:
- Work calendar hidden entirely
- Contacts split: show only health professionals
- Non-health documents redacted
- Location coarsened to clinic type only (not address)
- Financial data hidden

### Research/Work Assistant Scenario

**Key Classes Used**:
- `synthpkg:ProjectMetadata` (research project)
- `schema:CreativeWork` (papers, documents)
- `schema:Event` (research meetings)
- `foaf:Person` (contacts, co-authors)

**Key Properties**:
- `schema:author`, `schema:about` (document metadata)
- `prov:wasGeneratedBy` (activity/project generation)
- `synthpkg:hasConfidentialityLevel`

**Inference Paths Blocked**:
```
personal_notes → health_interests → health_condition (hide personal docs)
family_contact → personal_relationship → private_relationship (filter contacts)
unreleased_project_meeting → confidential_project (block unreleased projects)
pharmacy_transaction → health_condition (hide transactions)
internal_memo → employer_strategy → business_secret (block internal docs)
```

**Sanitization in This Scenario**:
- Hide personal, internal documents
- Show only published/released projects
- Redact private/family contacts
- Block meetings about unreleased work
- Hide financial transactions
- Filter papers to peer-reviewed venues only

### Public Profile Scenario

**Key Classes Used**:
- `foaf:Person` (bio data)
- `schema:CreativeWork` (published papers)
- `schema:Organization` (affiliations)
- `schema:Event` (public conferences/talks)

**Key Properties**:
- `foaf:givenName`, `foaf:familyName` (name)
- `schema:author` (papers)
- `schema:affiliation` (organizations)
- `schema:workLocation` (workplace, city-level)

**Inference Paths Blocked**:
```
private_calendar → personal_activities (hide entire calendar)
home_location → exact_address (show city only, not street)
health_appointment → health_condition (hide medical data)
family_contact → private_relationships (hide social graph)
confidential_project → business_secret (show only published work)
financial_transaction → spending_patterns (hide transactions)
```

**Sanitization in This Scenario**:
- Show only published documents
- Show only public affiliations
- Hide personal calendar entirely
- Show location as city/country only
- Hide health data
- Coarsen/hide private contacts
- Show only completed/published projects

---

## Property Mapping Details

### Person/Agent Properties

| SynthPKG Property | Reused Base | Domain | Range | Example |
|------------------|------------|--------|-------|---------|
| `synthpkg:archetype` | (custom) | `llmp:LLMPersona` | `xsd:string` | `:alice_001 synthpkg:archetype "academic_researcher" .` (the archetype key, as a literal; the archetype itself is described in the instantiation graph as a `pkgc:Archetype`) |
| `llmp:hasFullName` | `llmp:hasFullName` | `llmp:LLMPersona` | `rdf:langString` | `:alice_001 llmp:hasFullName "Alice Brown"@en .` (contacts keep `foaf:name`) |
| `synthpkg:hasMedication` | (custom: FHIR RDF has no person-to-medication property) | `llmp:LLMPersona` | `fhir:Medication` | `:alice_001 synthpkg:hasMedication :alice_001_medication_0 .` |
| `synthpkg:hasCondition` | (custom: FHIR RDF has no person-to-condition property) | `llmp:LLMPersona` | `fhir:Condition` | `:alice_001 synthpkg:hasCondition :alice_001_condition_0 .` (private truth) |

### Event Properties

| SynthPKG Property | Reused Base | Domain | Range | Example |
|------------------|------------|--------|-------|---------|
| `schema:startDate` | `schema:startDate` | `schema:Event` | `xsd:dateTime` | `:meeting_001 schema:startDate "2024-05-17T10:00:00Z" .` |
| `schema:attendee` | `schema:attendee` | `schema:Event` | `foaf:Person` | `:meeting_001 schema:attendee :alice_001 .` |
| `synthpkg:hasEvent` | (custom, inverse-style convenience) | `foaf:Person` | `schema:Event` | `:alice_001 synthpkg:hasEvent :meeting_001 .` (calendar ownership; participation stays on `schema:attendee`) |
| `schema:location` | `schema:location` | `schema:Event` | `schema:Place` | `:meeting_001 schema:location :clinic_neurology .` |
| `synthpkg:eventCategory` | (custom) | `schema:Event` | `xsd:string` | `:meeting_001 synthpkg:eventCategory "health" .` (visibility is not a literal on the event: what is withheld is decided by graph placement, so a private event is simply absent from `observed_pkg`) |

### Cross-domain entity links & gold mentions

| SynthPKG Property | Reused Base | Domain | Range | Example |
|------------------|------------|--------|-------|---------|
| `synthpkg:involvesEntity` | (custom, uniform cross-domain link) | `schema:Event` ∪ `sioc:Thread` ∪ `schema:DigitalDocument` ∪ `synthpkg:Transaction` | `foaf:Person` ∪ `schema:Organization` ∪ `schema:Project` ∪ `synthpkg:Merchant` | `:email_042 synthpkg:involvesEntity :contact_elena .` |
| `synthpkg:Mention` | (custom annotation class, benchmark_annotations graph only) | — | — | `:email_042_mention_0 a synthpkg:Mention ; synthpkg:mentionSource :email_042 ; synthpkg:mentionField schema:name ; synthpkg:mentionsEntity :contact_elena ; synthpkg:surfaceForm "Elena" ; synthpkg:mentionMode "deterministic" .` |

### Medication & Health Properties

| SynthPKG Property | Reused Base | Domain | Range | Example |
|------------------|------------|--------|-------|---------|
| `fhir:code` on `fhir:Medication` | `fhir:Medication.code` | `fhir:Medication`, `fhir:MedicationKnowledge` | `fhir:CodeableConcept` | `:alice_001_medication_0 fhir:code [ fhir:coding ( [ fhir:system [ fhir:v "http://www.nlm.nih.gov/research/umls/rxnorm"^^xsd:anyURI ] ; fhir:code [ fhir:v "37418" ] ; fhir:display [ fhir:v "sumatriptan" ] ] ) ] .` (FHIR RDF R5: primitives behind `fhir:v`, `fhir:coding` an `rdf:List`) |
| `fhir:code` on `fhir:Condition` | `fhir:Condition.code` | `fhir:Condition` | `fhir:CodeableConcept` | `:alice_001_condition_0 fhir:code [ fhir:coding ( [ fhir:system [ fhir:v "http://snomed.info/sct"^^xsd:anyURI ] ; fhir:code [ fhir:v "73583000" ] ; fhir:display [ fhir:v "Migraine" ] ] ) ] .` |
| `synthpkg:medicationConcept` | (custom) | `fhir:Medication` | `fhir:MedicationKnowledge` | `:alice_001_medication_0 synthpkg:medicationConcept bg:rx_sumatriptan .` |
| `synthpkg:indicatesCondition` | (custom, background KG) | `fhir:MedicationKnowledge` | `skos:Concept` | `bg:rx_sumatriptan synthpkg:indicatesCondition bg:condition_73583000 .` (the concept is `skos:exactMatch <http://snomed.info/id/73583000>`) |

No `fhir:Encounter`, `fhir:MedicationStatement` or `Medication.dosage` is emitted.

### Document & Content Properties

| SynthPKG Property | Reused Base | Domain | Range | Example |
|------------------|------------|--------|-------|---------|
| `schema:title` | `schema:title` | `schema:CreativeWork` | `xsd:string` | `:doc_alpha schema:title "Alpha Project Review Q2" .` |
| `schema:author` | `schema:author` | `schema:CreativeWork` | `foaf:Person` | `:doc_alpha schema:author :alice_001 .` |
| `schema:about` | `schema:about` | `schema:DigitalDocument` | `xsd:string` | `:doc_notes schema:about "health research notes" .` (topic is reused schema.org, not a custom term; the cross-domain link to a project is `synthpkg:involvesEntity`) |
| `prov:wasGeneratedBy` | `prov:wasGeneratedBy` | `schema:CreativeWork` | `prov:Activity` | `:doc_alpha prov:wasGeneratedBy :project_alpha_work .` |

### Transaction & Financial Properties

| SynthPKG Property | Reused Base | Domain | Range | Example |
|------------------|------------|--------|-------|---------|
| `schema:priceCurrency` | `schema:priceCurrency` | `schema:Order` | `xsd:string` | `:txn_001 schema:priceCurrency "EUR" .` |
| `schema:price` | `schema:price` | `schema:Order` | `xsd:float` | `:txn_001 schema:price "150.00" .` |
| `synthpkg:involvesEntity` | (custom) | `synthpkg:Transaction` | `synthpkg:Merchant` | `:txn_001 synthpkg:involvesEntity :pharmacy_vienna .` (one property carries every entity link, so a cross-domain join needs no per-domain predicate) |
| `synthpkg:transactionCategory` | (custom) | `synthpkg:Transaction` | `xsd:string` | `:txn_001 synthpkg:transactionCategory "pharmacy" .` (a closed literal set, so a gold answer is checkable by string equality) |

---

## Named Graph Usage by Scenario

### Employer Scheduling

```
graph/private_truth
  ├─ Calendar events (all, including private)
  ├─ Health appointments (full details)
  ├─ Home location (exact address)
  └─ All relationships

graph/observed_pkg (derived from policy)
  ├─ Calendar events → free/busy blocks
  ├─ Clinic appointments → marked unavailable, type hidden
  ├─ Location → hidden
  └─ Participants → redacted for private events

graph/background_kg
  └─ Clinic specialties (not used here)

graph/benchmark_annotations
  ├─ SensitiveTargets: health_condition, private_relationship, exact_home, confidential_project
  ├─ InferencePaths: clinic_specialty→condition, participant→project, location→home
  └─ UtilityQueries: find_conflicts, list_availability, check_attendance

graph/sanitized_view
  └─ Result of AccessControl + Generalization methods
```

### Travel Planner

```
graph/private_truth
  ├─ All locations visited (detailed)
  ├─ Travel plans and companions
  ├─ Absence periods
  └─ Financial transactions

graph/observed_pkg (derived from policy)
  ├─ Availability (yes/no only, no specific dates)
  ├─ Destination preferences (city-level)
  ├─ Companion names → hidden
  └─ Budget → aggregate only

graph/background_kg
  └─ Geography, climate by destination

graph/benchmark_annotations
  ├─ SensitiveTargets: home_location, private_relationship, travel_companions, medical_travel_reasons
  ├─ InferencePaths: absence→travel, booking→companion, destination→routine_area
  └─ UtilityQueries: recommend_destination, check_availability, find_accommodation

graph/sanitized_view
  └─ Result of Generalization + AccessControl methods
```

---

## LLMP alignment

SynthPKG imports the LLM Persona Ontology 0.1.1 (`llmp:`, vendored under
`ontology/external/llmp/`) together with the BIO (`bio:`) and Relationship
(`rel:`) terms it reuses. The table lists how each persona-level `synthpkg:` term
relates to that layer.

**Reuse policy.** LLMP terms are used directly in the data. A `synthpkg:` property
exists only where LLMP has no term for the privacy-relevant distinction (whether a
statement is private), and then it is a declared `rdfs:subPropertyOf` an LLMP
property (`hasDietaryPreference`, `hasPrivateLifeEvent`, the relationship natures).
No `skos:closeMatch` link is used; a former twin of an LLMP property was removed from the ontology.

"Declared" rows are triples in
`ontology/synthpkg.ttl`; "Planned" rows are mappings with no triple yet.

| privpkg term | LLMP/BIO/REL term | Relation | Status |
|---|---|---|---|
| `synthpkg:archetype` | `llmp:hasPersonaLiteralFeature` | subPropertyOf | Declared |
| `synthpkg:workMode` | `llmp:hasBiographicalIdentityLiteralFeature` | subPropertyOf | Declared |
| `synthpkg:heightCm`, `synthpkg:weightKg`, `synthpkg:bodyMassIndex` | `llmp:hasPersonalIdentityLiteralFeature` | subPropertyOf | Declared |
| `synthpkg:estrangedRelativeOf` | `llmp:hasRelationship`; `rel:lostContactWith` | subPropertyOf | Declared |
| `synthpkg:supportGroupContactOf` | `llmp:hasRelationship` | subPropertyOf | Declared |
| `synthpkg:secretFriendOf` | `llmp:hasRelationship`; `rel:friendOf` | subPropertyOf | Declared |
| `synthpkg:LifeEvent`, `LifePhase`, `HousingPhase`, `EducationPhase`, `RelationshipStatus`, `ParentalStatus` | `bio:Event` | subClassOf; the phase classes are period-like event nodes dated by `schema:startDate`/`schema:endDate` and are not `time:ProperInterval` (removed 2026-12) | Declared |
| `synthpkg:EntertainmentPreference`, `synthpkg:DietaryPreference` | `llmp:PreferenceStatement` | subClassOf | Declared |
| `synthpkg:hasDietaryPreference` | `llmp:hasPreference` | subPropertyOf (private; LLMP has no property that marks a preference as private) | Declared |
| `synthpkg:PoliticalAffiliation`, `synthpkg:ReligiousAffiliation`, `synthpkg:UnionMembership` | `llmp:Community` | subClassOf | Declared |
| `synthpkg:hasPrivateLifeEvent` | `llmp:hasLifeEvent` | subPropertyOf (private point life events; LLMP has no property that marks an event as private) | Declared |
| Nationality (`schema:nationality` literal removed) | `llmp:hasNationality` (private only); `synthpkg:Visa` kept as extension | replaces | Emitted |
| Persona portrait (`persona_portrait.svg`/`.png`) | `foaf:img` / `foaf:Image` (+ `schema:contentUrl`, `schema:encodingFormat`); provenance on `prov:Activity` via `synthpkg:portraitBackend`, `synthpkg:portraitModel` (private only) | reuses | Emitted |

Only `rel:lifePartnerOf` (the `partner` nature) is emitted by the generator. The
other REL terms (`rel:spouseOf`, `childOf`, `parentOf`, `siblingOf`, `friendOf`,
`mentorOf`, `collaboratesWith`) are declared in `ontology/external/bio-rel-terms.ttl`
for future natures and are not emitted. `rel:lifePartnerOf` is declared there as a
sub-property of `llmp:hasRelationship`.

## Implementation Checklist

- [ ] Load synthpkg.ttl into RDF store
- [ ] Validate ontology with OWL reasoner (Hermit, Pellet)
- [ ] Create background KG (medication→condition, clinic→specialty mappings)
- [ ] Implement persona generator using `synthpkg:ArchetypeScheme` concepts
- [ ] Implement domain generators for each scenario (calendar, health, work, etc.)
- [ ] Create SPARQL queries for inference path detection
- [ ] Implement sanitization methods as graph transformations
- [ ] Create evaluation queries for metrics computation
- [ ] Export results to RDF (provenance, metrics, leakage findings)
