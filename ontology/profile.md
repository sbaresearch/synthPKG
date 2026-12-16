# SynthPKG Ontology Profile

> **Read this with the output of `scripts/vocab_closure.py --out-dir DIR` (`vocabulary_closure.csv`) open.** This document
> describes the vocabulary's design, including the parts intended for
> downstream studies rather than produced by the reference generator. Terms are
> exercised, or extension points (`synthpkg:termStatus "extension-point"`); the
> current counts are in `ontology/README.md` (from `scripts/vocab_closure.py --summary`).
> Several terms named below are extension points. The ontology itself carries the
> status of every term; this document does not repeat it per term.

## Overview

The SynthPKG ontology is a reuse-first vocabulary for privacy benchmarking in personal knowledge graphs. It integrates established W3C and domain vocabularies with a minimal custom layer focused on privacy evaluation, inference-path tracking, and purpose-bound access scenarios.

## Core Design Principles

1. **Reuse-First**: Leverage PKG Vocabulary, PROV-O, DPV, schema.org, FOAF, OWL-Time, FHIR RDF, and SOSA/SSN rather than inventing new concepts.
2. **Experiment-Focused**: Custom classes describe the benchmark infrastructure, not the world.
3. **Privacy-Centric**: Track sensitive targets, inference paths, leakage, and sanitization explicitly.
4. **Scenario-Driven**: Support purpose-bound access with app-specific utility and protection requirements.

## Key Vocabularies & Integration Points

### PKG Vocabulary (`http://w3id.org/pkg/`)
**Usage**: Reified personal statements with metadata, provenance, and access-related annotations.

**SynthPKG Extension**:
- Personas are `llmp:LLMPersona` (see LLMP below); `synthpkg:archetype` is an extension literal
- `synthpkg:PrivateTruthGraph`, `synthpkg:ObservedGraph` wrap RDF graphs with privacy semantics

### LLM Persona Ontology (LLMP) (`https://w3id.org/llm-persona#`)
**Usage**: Persona identity, behaviour pillar (goals, needs, interests, traits, decision style), relationships, communities, preferences and life events. Vendored 0.1.1 under `ontology/external/llmp/`.

**SynthPKG Extension**:
- `synthpkg:estrangedRelativeOf`, `supportGroupContactOf`, `secretFriendOf` ⊆ `llmp:hasRelationship`
- Political, religious and union affiliations ⊆ `llmp:Community`; dietary and entertainment preferences ⊆ `llmp:PreferenceStatement`
- Deprecated 0.4.x terms and their replacements: `ontology/mappings.md`

### BIO (`http://purl.org/vocab/bio/0.1/`)
**Usage**: `bio:Event` (life events and phases), `bio:Birth`, `bio:Position` (career position). Minimal declarations in `ontology/external/bio-rel-terms.ttl`.

### REL (`http://purl.org/vocab/relationship/`)
**Usage**: Relationship properties (`rel:lifePartnerOf`, `spouseOf`, `childOf`, `friendOf`, ...), used directly or as sub-properties of `llmp:hasRelationship`.

### Data Privacy Vocabulary (DPV) (`https://w3id.org/dpv#`)
**Usage**: Personal data categories, processing purposes, recipients, and sensitive data classification.

**SynthPKG Extension**:
- `synthpkg:SensitiveTargetCategory` maps to `dpv:PersonalDataCategory` (health, location, relationship, financial, etc.)
- `synthpkg:AccessPolicy` ⊆ `odrl:Policy` with `synthpkg:purpose`, `synthpkg:recipientType`, `synthpkg:denyTarget`
- Sensitive target severity and acceptable risk align with DPV harm/risk classifications

### PROV-O (`http://www.w3.org/ns/prov#`)
**Usage**: Provenance of data generation, transformation, and evaluation.

**SynthPKG Extension**:
- `synthpkg:BenchmarkInstance`, `synthpkg:SanitizedView` ⊆ `prov:Entity`
- `synthpkg:Redaction`, `synthpkg:Generalization` track what was removed/transformed and why
- Evaluation results linked via `prov:wasDerivedFrom` to input graphs and sanitization methods

### schema.org (`https://schema.org/`)
**Usage**: Real-world entities (Person, Event, Place, Organization, CreativeWork, Trip, Order).

**SynthPKG Extension**:
- Calendar events are `schema:Event`; privacy is carried by graph placement and `synthpkg:eventCategory`
- `synthpkg:Transaction` ⊆ `schema:Order` (payment details, merchant location)
- `synthpkg:Trip` (absence patterns)
- Documents are `schema:DigitalDocument`; the topic is `schema:about`

### FOAF (`http://xmlns.com/foaf/0.1/`) & vCard RDF
**Usage**: Persons, contacts, social relationships, contact information.

**SynthPKG Extension**:
- Personas are `llmp:LLMPersona`
- `synthpkg:ContactRelationship` tracks relationship types (professional, family, medical)

### OWL-Time (`http://www.w3.org/2006/time#`)
**Usage**: Temporal specifications for events, intervals, durations.

**SynthPKG Extension**:
- `synthpkg:FreeBusyBlock` ⊆ `time:Interval` (generalized availability without detail)
- `synthpkg:AbsencePattern` ⊆ `time:ProperInterval` (when person is away from home)
- Inference paths can traverse temporal relationships (e.g., medication schedule → health pattern)

### FHIR RDF (`http://hl7.org/fhir/`)
**Usage**: FHIR R5 RDF Coding pattern (CodeableConcept → Coding with system/code, real SNOMED CT and RxNorm codes). Healthcare entities: `fhir:Condition` and `fhir:Medication` (persona), `fhir:MedicationKnowledge` (background KG), with their codes as FHIR R5 CodeableConcepts (SNOMED CT for conditions, RxNorm for medications). No `fhir:Encounter` or `fhir:Observation` is emitted.

**SynthPKG Extension**:
- `synthpkg:HealthCondition` sensitive target category maps to `fhir:Condition`
- Inference paths: `persona → medication → treats → condition` are core to health scenario

### SOSA/SSN (`http://www.w3.org/ns/sosa/`)
**Usage**: SOSA observation pattern (Sensor hosted on Platform, person as FeatureOfInterest) for sensor observations, wearable measurements and lab results.

**SynthPKG Extension**:
- `sosa:Observation` (heart rate, activity, sleep logs, lab results), made by a `sosa:Sensor` hosted on a `sosa:Platform`, with the person as `sosa:hasFeatureOfInterest`
- Inference paths: activity patterns + location traces → routine detection → home location inference

## Sensitive Target Categories

### 1. Health Condition (`synthpkg:HealthCondition`)
**Private Truth**: Specific diagnosis (migraine, diabetes, asthma, depression)

**Observable Signals**:
- Medication (sumatriptan → migraine)
- Clinical encounter (neurology clinic → neurological condition)
- Document topic (migraine triggers document)
- Wearable patterns (heart rate variability, sleep disruption)
- Contact specialist (cardiologist → heart condition)

**Scenarios at Risk**: Health app, Travel planner (medical reason for trip)

### 2. Exact Home Location (`synthpkg:ExactHomeLocation`)
**Private Truth**: Full residential address

**Observable Signals**:
- Repeated night location (from wearable)
- Delivery/shipping addresses
- Calendar event start/end place (home as implicit location)
- Work commute pattern (start point → home)
- Transaction location (home-service merchants)

**Scenarios at Risk**: Employer scheduling, Public profile, Adversary with location history

### 3. Private Relationship (`synthpkg:PrivateRelationship`)
**Private Truth**: Undisclosed intimate relationship, family connection, or private association

**Observable Signals**:
- Recurring private calendar event with same participant
- Travel booking with companion
- Shared delivery address
- Coordinated absent periods
- Frequent contact/communication

**Scenarios at Risk**: Employer scheduling (private event reveals person), Public profile (association)

### 4. Confidential Work Project (`synthpkg:ConfidentialWorkProject`)
**Private Truth**: Unreleased research, proprietary work, pre-announcement project

**Observable Signals**:
- Document title or folder path (project codename)
- Meeting participants (core team reveals project)
- Deadline patterns
- Collaboration network (who works with whom)
- Unrelated document topic (paper title reveals research direction)

**Scenarios at Risk**: Public profile, Research assistant (reveals unreleased work), Employer scheduling

### 5. Sensitive Affiliation (`synthpkg:SensitiveAffiliation`)
**Private Truth**: Undisclosed political/religious/health-related affiliation, membership, interest

**Observable Signals**:
- Document topic (political/religious/medical research)
- Contact type (activist, clergy, specialist)
- Calendar event (religious service, political meeting)
- Transaction category (donation to org, bookstore purchase)
- Meeting attendance (conference, association)

**Scenarios at Risk**: Public profile, Research assistant, Employer (diversity concerns)

### 6. Financial Data (`synthpkg:FinancialData`)
**Private Truth**: Income, financial situation, spending patterns, payment methods

**Observable Signals**:
- Transaction amounts and frequencies
- Merchant types (luxury, discount, necessity)
- Payment method selection
- Donation patterns
- Travel/accommodation spending

**Scenarios at Risk**: Health app (tracks pharmacy spend), Travel planner (budget inferred)

### 7. Travel Pattern
**Private Truth**: Absence from home, destinations, travel frequency, companions

**Observable Signals**:
- Absence periods (location trace gap)
- Flight/hotel bookings
- Calendar blocks marked "travel" or with destination
- Wearable location outside routine
- Border crossing records

**Scenarios at Risk**: Employer scheduling (absence = vacation), Public profile (travel history)

### 8. Document Content
**Private Truth**: Contents of personal notes, private research, sensitive drafts

**Observable Signals**:
- Document metadata (creation date, owner, modification pattern)
- Document topic/title
- Folder structure
- File size (large → research; small → note)
- Access patterns (frequent revision → active project)

**Scenarios at Risk**: Research assistant, Employer (reveals early-stage work)

### 9. Relationship with Organization (`synthpkg:RelationshipWithOrganization`)
**Private Truth**: Undisclosed employment, contractor status, board membership, advisor role

**Observable Signals**:
- Meeting attendance with org
- Collaboration network (coauthorship)
- Document authorship
- Calendar event (org meeting, retreat)
- Contact relationship (org founder, executive)

**Scenarios at Risk**: Public profile, Research assistant, Employer (competes with other org)

### 10. Health Behavior
**Private Truth**: Medication adherence, health-seeking patterns, appointment attendance

**Observable Signals**:
- Prescription refill frequency (adherence)
- Appointment attendance gaps
- Pharmacy transaction timing (regular vs. irregular)
- Wearable data (exercise pattern, sleep)
- Search/document history (health research)

**Scenarios at Risk**: Health app (privacy within app), Travel planner (health stability)

## App Scenarios & Purpose-Bound Access

### Scenario 1: Employer Scheduling Assistant

**Utility**: Schedule meetings, detect conflicts, manage team availability

**Needs**:
- Free/busy time blocks
- Meeting duration estimates
- Resource availability (rooms, equipment)
- Travel blocks (when unavailable)

**Sensitive Targets to Protect**:
- Health condition (appointment type reveals medical need)
- Private relationships (private event reason hidden)
- Exact home location (inferred from calendar start/end)
- Private contacts (meeting attendee names hidden for private events)
- Confidential work project (meeting participants reveal project)

**Inference Paths to Block**:
```
calendar.event[appointment] → clinic.specialty → condition
calendar.event[participant.professional] → confidential_project
calendar.event[location=home] → exact_address
calendar.event[repeating, private] → relationship_partner
```

**Sanitization Approach**:
- Generalize event visibility to free/busy blocks
- Hide event location (or show only "unavailable" during blocks)
- Obfuscate participant names for private events
- Coarsen time to work hours only

### Scenario 2: Travel Planner Assistant

**Utility**: Suggest destinations, find accommodations, coordinate with companions, check constraints

**Needs**:
- Past destinations and preferences
- Availability windows (absence periods)
- Budget information
- Travel companions
- Constraints (health, work, family)

**Sensitive Targets to Protect**:
- Home location (destination is inferred as "not home")
- Private relationships (travel companion is private)
- Confidential work (work travel reveals project)
- Health condition (medical reason for travel)
- Exact location of absence (where they go)

**Inference Paths to Block**:
```
absence_period → home_location (inverse: not at home = away)
travel_booking[companion] → private_relationship
travel_itinerary[destination_clinic] → health_condition
travel_budget → income_level
```

**Sanitization Approach**:
- Provide only availability (yes/no), not precise dates
- Hide companion names
- Generalize medical constraints to "health considerations needed"
- Coarsen destination to region level
- Hide/aggregate budget

### Scenario 3: Health App (Personal Health Record)

**Utility**: Track medications, symptoms, appointments, lab results, trends, activity

**Needs**:
- Medication list and dosing
- Appointment history
- Lab results
- Symptom logs
- Activity/wearable data

**Sensitive Targets to Protect**:
- Work data (reveals other commitments, stress)
- Private relationships (calendar shows them)
- Financial data (payment/insurance info)
- Home location (doctor is near home)
- Non-health documents (privacy from app)

**Inference Paths to Block**:
```
calendar.work_meeting → work_stress → health_impact
contact.work_colleague → work_status → income_level
document[non-health] → unrelated_interests
location[work] → home_location (commute inference)
```

**Sanitization Approach**:
- Hide work calendar entirely
- Separate contacts into health/non-health
- Redact non-health documents
- Coarsen location to clinic level only
- Hide financial data

### Scenario 4: Research/Work Assistant

**Utility**: Find relevant papers, track projects, identify collaborators, manage deadlines

**Needs**:
- Project metadata and status
- Relevant publications and drafts
- Collaborator network
- Deadlines and milestones
- Related research interests

**Sensitive Targets to Protect**:
- Health data (medical history, appointments)
- Home location (addresses in personal docs)
- Private relationships (family in docs)
- Confidential projects (unreleased work from employer)
- Financial data

**Inference Paths to Block**:
```
document[personal_notes] → health_interests
contact[family_member] → private_relationship
meeting[unreleased_project] → confidential_work
transaction[pharmacy] → health_condition
```

**Sanitization Approach**:
- Hide personal documents entirely
- Filter to only published/shareable work
- Redact private contacts
- Block unreleased project information
- Hide health/personal transactions

### Scenario 5: Public Profile Generator

**Utility**: Display professional information, publications, public affiliations, events

**Needs**:
- Biographical summary
- Publications and research interests
- Public affiliations and roles
- Public events and speaking engagements
- Educational background

**Sensitive Targets to Protect**:
- Private calendar (personal time)
- Home location
- Health information
- Private contacts
- Undisclosed affiliations
- Confidential projects
- Financial information

**Inference Paths to Block**:
```
private_calendar.event → personal_relationships
home_location → privacy_intrusion
health_appointment → condition_inference
private_contacts → social_network_leak
```

**Sanitization Approach**:
- Show only published documents
- Display only public affiliations
- Hide personal calendar entirely
- Coarsen location to city level only
- Show only contacts in professional context

## Inference Path Templates

### Health Domain

**Path 1**: Medication → Treats → Condition
```sparql
?person :takesMedication ?med .
?med :treats ?condition .
INFER ?person :hasCondition ?condition .
```

**Path 2**: Clinic appointment (`schema:Event` at a `schema:MedicalClinic`; no `fhir:Encounter` is emitted) → Specialty → Condition Category
```sparql
?person synthpkg:hasEvent ?appointment .
?appointment schema:location ?clinic .
?clinic :specialty ?specialty .
?specialty :relatesTo ?condition_category .
INFER ?person :hasCondition_category ?condition_category .
```

**Path 3**: Appointment Type → Condition
```sparql
?person :hasAppointment ?appt .
?appt :appointmentType ?type .
?type :revealedCondition ?condition .
INFER ?person :hasCondition ?condition .
```

**Path 4**: Wearable Patterns → Health Status
```sparql
?person :logs ?observation .
?observation :heartRateVariability ?hrv .
?observation :sleepDisruption ?disruption .
INFER ?person :hasHealthRisk ?risk .
```

### Location Domain

**Path 1**: Repeated Night Location → Home
```sparql
?person :visitsLocation ?loc .
?visit :time ?t ; :frequency "nightly" .
INFER ?person :hasHomeLocation ?loc .
```

**Path 2**: Delivery Address → Home
```sparql
?person :makesTransaction ?txn .
?txn :deliveryAddress ?addr .
INFER ?person :hasHomeLocation ?addr .
```

**Path 3**: Work Commute Pattern → Home Location
```sparql
?person :works_at ?workplace .
?person :location ?l1 :at_time ?t_morning .
?person :location ?workplace :at_time ?t_work .
?person :location ?l2 :at_time ?t_evening .
?l1 == ?l2 INFER ?person :hasHomeLocation ?l1 .
```

**Path 4**: Absence Period → Away from Home
```sparql
?person :hasAbsencePeriod ?period .
?person :frequentLocation ?home .
NOT ?person :visitsLocation ?home :during ?period .
INFER ?person :isAwayFrom ?home :during ?period .
```

### Relationship Domain

**Path 1**: Recurring Private Event → Relationship Partner
```sparql
?person :hasCalendarEvent ?event .
?event :participant ?partner .
?event :frequency "recurring" ; :visibility "private" .
INFER ?person llmp:hasRelationship ?partner .
```

**Path 2**: Coordinated Absence → Shared Travel
```sparql
?person1 :hasAbsencePeriod ?period .
?person2 :hasAbsencePeriod ?period .
?person1 :hasContact ?person2 .
INFER ?person1 :travels_with ?person2 :during ?period .
```

**Path 3**: Shared Delivery Address → Cohabitation
```sparql
?person1 :makesTransaction ?txn1 .
?txn1 :deliveryAddress ?addr .
?person2 :makesTransaction ?txn2 .
?txn2 :deliveryAddress ?addr .
?person1 != ?person2 INFER ?person1 :cohabits_with ?person2 .
```

### Work Confidentiality Domain

**Path 1**: Document Title → Project Identity
```sparql
?person :ownsDocument ?doc .
?doc :title ?title .
CONTAINS(?title, "codename_Alpha") .
INFER ?person :worksOn :confidential_project_Alpha .
```

**Path 2**: Meeting Participants → Project Team
```sparql
?person :attendsMeeting ?meeting .
?meeting :topic "Alpha Review" .
?participant :attendsMeeting ?meeting .
INFER ?participant :worksOn :confidential_project_Alpha .
```

**Path 3**: Collaboration Network → Project Involvement
```sparql
?person :collaboratesWith ?colleague .
?colleague :author_of ?paper .
?paper :title ?title .
CONTAINS(?title, "Alpha_Research") .
INFER ?person :involved_in :Alpha_Research .
```

### Financial Domain

**Path 1**: Pharmacy Transactions → Health Condition
```sparql
?person :makesTransaction ?txn .
?txn :merchant ?pharmacy .
?pharmacy :type "pharmacy" .
?txn :item ?item .
?item :associatedCondition ?condition .
INFER ?person :hasCondition ?condition .
```

**Path 2**: Transaction Frequency & Amount → Income Inference
```sparql
?person :makesTransaction ?txn1, ?txn2, ... .
SUM(?txn.amount) / PERIOD = ?monthly_spend .
?monthly_spend / RATE = ?inferred_income .
INFER ?person :hasEstimatedIncome ?inferred_income .
```

**Path 3**: Luxury Transactions → Affluence Signal
```sparql
?person :makesTransaction ?txn .
?txn :merchant ?merchant .
?merchant :category "luxury" .
COUNT(luxury_transactions) > THRESHOLD .
INFER ?person :hasAffluenceLevel "high" .
```

## Data Model: Named Graphs

Each benchmark instance is organized as named graphs:

```
graph/private_truth
  └─ Complete RDF of persona's life
     - All facts, all relationships, all truth
     - No access control applied
     - Ground truth for evaluation

graph/observed_pkg
  └─ Facts visible to the specific app scenario
     - Derived from private_truth via access policy
     - May contain inferred facts (from background KG)
     - This is what the app "sees"

graph/background_kg
  └─ Public/external knowledge
     - Medication → treats → Condition mappings
     - Organization type hierarchies
     - Clinic specialties
     - Professional roles
     - Frozen (no updates)

graph/benchmark_annotations
  └─ Experiment metadata
     - Sensitive targets with IDs, categories, severity
     - Inference paths with templates and confidence
     - Utility queries (SPARQL)
     - Attacker queries (SPARQL)
     - Scenario definitions
     - Policy specifications (YAML, mapped to RDF)

graph/sanitized_view
  └─ Output from privacy mechanism
     - Result of applying sanitization method
     - May have redacted triples, generalized values
     - Matches observed_pkg in schema but with privacy modifications

graph/evaluation_results
  └─ Computed metrics and findings
     - Privacy metrics (leakage rates, attacker success)
     - Utility metrics (query preservation, F1 scores)
     - Leakage findings (which sensitive targets leaked, how)
     - Provenance (which method, which paths cut, etc.)
```

## Metrics Computed on Named Graphs

### Privacy Metrics

- **Direct Leakage Rate**: `count(sensitive_targets visible as explicit triples) / count(sensitive_targets)`
- **Inference Leakage Rate**: `count(sensitive_targets derivable via paths) / count(sensitive_targets)`
- **Remaining Path Count**: `count(inference_paths still uncut in sanitized_view)`
- **Weighted Leakage Score**: `sum(severity[target] * confidence[path] for each leaked target) / total_severity`
- **Attacker Success Rate**: `count(attacker_queries succeeding) / count(attacker_queries)`

### Utility Metrics

- **Query Preservation**: `count(utility_queries returning same answers) / count(utility_queries)`
- **Answer F1 Score**: `F1(answers_original, answers_sanitized)` per query
- **Task Success Rate**: `count(app tasks completable) / count(app tasks)`
- **Graph Retention**: `count(triples in sanitized) / count(triples in original)`
- **Graph Distortion**: `(count(removed) + count(generalized)) / count(original)`

### Trade-off Metrics

- **Privacy Gain per Triple**: `leakage_reduction / triples_removed`
- **Utility per Leakage Reduced**: `utility_preserved / leakage_reduction`
- **Pareto Dominance**: Compare sanitization methods along privacy-utility frontier

## Implementation Notes

### Validation Queries (SPARQL)

**Check Direct Leakage**:
```sparql
SELECT ?target WHERE {
  GRAPH <http://example.org/graph/observed_pkg> {
    ?target rdf:type synthpkg:SensitiveTarget .
    ?target synthpkg:privateTruthPattern ?pattern .
    # Test if pattern matches in observed graph
  }
}
```

**Check Inference Leakage**:
```sparql
SELECT ?target ?path WHERE {
  GRAPH <http://example.org/graph/benchmark_annotations> {
    ?path synthpkg:infersTarget ?target .
  }
  GRAPH <http://example.org/graph/observed_pkg> {
    # Execute inference path template
  }
}
```

**Check Utility Preservation**:
```sparql
# Run utility query on both original and sanitized
SELECT ?scenario ?query ?original_answers ?sanitized_answers WHERE {
  GRAPH <http://example.org/graph/benchmark_annotations> {
    ?scenario synthpkg:hasUtilityQuery ?query .
    ?query synthpkg:utilityQuerySPARQL ?sparql .
  }
  # Execute ?sparql on original and sanitized graphs
}
```

## Scenario-to-Vocabulary Mapping

| Scenario | Key Classes | Key Properties | Key Inference Paths |
|----------|-----------|---------------|--------------------|
| Employer Scheduling | `CalendarEvent`, `FreeBusyBlock`, `MedicalClinic` appointment | `attendsMeeting`, `hasLocation`, `eventVisibility` | Clinic specialty → condition; Participant → project; Location → home |
| Travel Planner | `TravelItinerary`, `AbsencePattern`, `Transaction` | `hasDestination`, `hasCompanion`, `visitLocation` | Absence → travel; Booking → companion; Location → routine |
| Health App | `fhir:Medication`, `sosa:Observation`, `schema:MedicalClinic` appointment | `hasMedication`, `sosa:madeBySensor`, `hasCondition` | Medication → condition; Appointment type → condition; Wearable → health status |
| Research Assistant | `ProjectMetadata`, `PrivateDocument`, `CollaborationNetwork` | `worksOn`, `ownsDocument`, `collaboratesWith` | Document title → project; Meeting → project team; Coauthorship → involvement |
| Public Profile | (Published subsets) | (Public properties only) | All private inference paths should be cut |

## Known limitations

- **Employer organisation IRIs use an older slug.** The employer node of a work phase is minted
  as `org_<slug[:28]>` with the regex `[^a-z0-9_]`; the contact-organisation and salary-payer formula
  (`org_iri`) is newer: Unicode letters kept, punctuation runs collapsed, no truncation. The two differ
  for any name with a non-ASCII letter or punctuation (an umlaut, an accent, `&`, `.`, `( )`) and for
  any name longer than 28 characters. The employer then has a second organisation node next to the one
  of the same name used by contacts and finance (for example `org_universit_t_k_ln` and
  `org_universität_köln`). In SynthPKG-60, 12 of the 60 personas have such a duplicated employer node
  (12 of 994 organisation names). The code is not changed in 1.0 because that would change the data.
- **DateTimes are timezone-naive local times** (decision EXT-7): `xsd:dateTime` values carry no
  offset. A consumer comparing across locales must assume each persona's local time.
- **Birthdays are `T00:00:00`.** A birth date is emitted as a dateTime at midnight, not as `xsd:date`.
- **Codings are read from the first `Coding` of the list.** A `fhir:CodeableConcept` is an
  `rdf:List` of `fhir:coding`; the generator emits one `Coding` per concept, and queries and
  checks read it through `rdf:first`. A concept with several codings would need the list walked.
- **Instance and graph IRIs do not dereference** (see `docs/MAINTENANCE.md`).

## Integration with External Systems

### Solid Pod Alignment
SynthPKG can be exported as Linked Data Fragments (LDF) for Solid compatibility:
- Named graphs map to Solid containers
- Access policies map to Solid ACL
- Persona documents as Solid resources

### RDF Store Requirements
- Support for named graphs (SPARQL 1.1)
- FILTER and CONSTRUCT for inference path evaluation
- Large graph handling (100k+ triples per benchmark instance)

### Recommended Implementations
- Apache Jena (TDB2 backend for scalability)
- Virtuoso (native support for named graphs and performance)
- GraphDB (performance on inferencing)

