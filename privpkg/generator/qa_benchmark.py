"""Generate QA benchmark question-answer pairs for a persona.

Each pair is written as a synthpkg:BenchmarkQuestion node in graph/benchmark_annotations.
Templates cover 6 single-domain domains × 5 questions = 30 base questions, plus 15
cross-domain join questions (RQ2; mechanically derived — see
experiments/CROSS_DOMAIN_PROTOCOL.md), plus 4 background-graph questions (REQUIRES_BACKGROUND),
for 49 templates. The 13 unparameterised yes/no templates that are true for almost every persona are
replaced by parameterised templates t49-t61 (``PARAM_TEMPLATES``) asked once with a value that holds and once with
one that does not, so every yes/no template is balanced.
"""
from __future__ import annotations

import random
import zlib
from dataclasses import dataclass
from functools import cache

from rdflib import Graph, Literal, RDF, RDFS, SKOS, XSD
from rdflib.graph import ReadOnlyGraphAggregate

from privpkg.namespaces import DATA, PRIVPKG, SCHEMA, LLMP
from privpkg.generator.personas import Persona
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.policy import ban_source


# ---------------------------------------------------------------------------
# Question templates — (nl_template, sparql_template, answer_type)
# ---------------------------------------------------------------------------

# A contact is "named" in a text when their first name occurs there as a whole word, ignoring case.
# The first name is the first word of the contact's name after any leading titles ("Dr.", "Prof.",
# "Dipl.-Ing."); keeping the titles made "Dr." the first name and matched nothing (the 4 "honorific"
# disagreements of the gold audit).
FIRST_NAME_NOTE = (' (A contact is named when their first name occurs as a whole word, ignoring case. The first '
                   'name is the first word of the name after any leading titles: Dr., Prof., Univ.Prof., Ing., '
                   'Dipl.-Ing., Mag., Mr, Mrs, Ms, Miss, Mx, Frau, Herr, Mme, Mlle.)')
_TITLES = "^((Univ\\\\.Prof|Dipl\\\\.-Ing|Prof|Dr|Ing|Mag|Ms|Miss|Mr|Mrs|Mx|Frau|Herr|Mme|Mlle)\\\\.?\\\\s+)+"
# ?fnq is the first name with its regex metacharacters escaped ("Hans-J." has a literal dot); a whole word
# is delimited by a non-word character or the text's ends, not by \b (no word boundary after "Hans-J.").
_FIRST_NAME = ('BIND(STRBEFORE(CONCAT(REPLACE(STR(?cname), "' + _TITLES + '", ""), " "), " ") AS ?fn) '
               'BIND(REPLACE(?fn, "([.+*?^$()\\\\[\\\\]|\\\\\\\\])", "\\\\\\\\$1") AS ?fnq) '
               'FILTER(STRLEN(?fn) > 0) ')


def _named_in(text: str) -> str:
    return f'REGEX(STR({text}), CONCAT("(^|\\\\W)", ?fnq, "(\\\\W|$)"), "i")'


_QUESTION_TEMPLATES: list[tuple[str, str, str, str]] = [
    # domain, nl_question, sparql_query_sketch, answer_type
    # Health
    ("health",
     "What is the health condition of {name}?",
     "SELECT ?cond WHERE {{ <{pid}> synthpkg:hasCondition ?c . ?c rdfs:label ?cond }}",
     "string"),
    ("health",
     "What medication does {name} take?",
     "SELECT ?name WHERE {{ <{pid}> synthpkg:hasMedication ?med . ?med rdfs:label ?name }}",
     "string"),
    ("health",
     "How many medical appointments does {name} have?",
     "SELECT (COUNT(?a) AS ?n) WHERE {{ ?a schema:attendee <{pid}> . ?a schema:medicalSpecialty ?s }}",
     "integer"),
    ("health",
     "What is the specialty of the clinic {name} visits most? (ties: alphabetical first)",
     "SELECT ?s WHERE {{ ?a schema:attendee <{pid}> . ?a schema:medicalSpecialty ?s }} "
     "GROUP BY ?s ORDER BY DESC(COUNT(DISTINCT ?a)) STR(?s) LIMIT 1",
     "string"),
    ("health",
     "Is {name}'s health data marked as sensitive?",
     "ASK {{ <{pid}> synthpkg:hasCondition ?c . ?c dpv:hasSensitivityLevel dpv:SensitivePersonalData }}",
     "boolean"),
    # Finance
    ("finance",
     "What is the annual salary of {name}?",
     "SELECT ?sal WHERE {{ <{pid}> synthpkg:hasSalaryIncome ?n . ?n schema:price ?sal }}",
     "decimal"),
    ("finance",
     "How many financial transactions does {name} have?",
     "SELECT (COUNT(?t) AS ?n) WHERE {{ <{pid}> synthpkg:hasTransaction ?t }}",
     "integer"),
    ("finance",
     "What is the most frequent transaction category for {name}? (ties: alphabetical first)",
     "SELECT ?cat WHERE {{ <{pid}> synthpkg:hasTransaction ?t . ?t synthpkg:transactionCategory ?c . "
     "BIND(STR(?c) AS ?cat) }} GROUP BY ?cat ORDER BY DESC(COUNT(DISTINCT ?t)) ?cat LIMIT 1",
     "string"),
    ("finance",
     "Does {name} have any loans?",
     "ASK {{ <{pid}> synthpkg:hasLoan ?l }}",
     "boolean"),
    ("finance",
     "What currency does {name} use for transactions?",
     "SELECT DISTINCT ?cur WHERE {{ <{pid}> synthpkg:hasTransaction ?t . ?t schema:priceCurrency ?cur }}",
     "string"),
    # Calendar
    ("calendar",
     "How many calendar events does {name} attend?",
     "SELECT (COUNT(?e) AS ?n) WHERE {{ ?e schema:attendee <{pid}> }}",
     "integer"),
    ("calendar",
     "What work meetings does {name} have?",
     "SELECT ?name WHERE {{ ?e schema:attendee <{pid}> . ?e synthpkg:eventCategory 'work'^^xsd:string . ?e schema:name ?name }}",
     "string"),
    ("calendar",
     "Does {name} attend any medical appointments?",
     "ASK {{ ?e schema:attendee <{pid}> . ?e schema:medicalSpecialty ?s }}",
     "boolean"),
    ("calendar",
     "What is the title of the calendar event of {name} with the latest start (compare the stored start date-time text; ties: alphabetical first title)?",
     "SELECT ?name WHERE {{ ?e schema:attendee <{pid}> . ?e schema:name ?name . ?e schema:startDate ?date }} "
     "ORDER BY DESC(STR(?date)) STR(?name) LIMIT 1",
     "string"),
    ("calendar",
     "Does {name} have any recurring meetings?",
     "ASK {{ ?e schema:attendee <{pid}> . ?e synthpkg:isRecurring 'true'^^xsd:boolean }}",
     "boolean"),
    # Contacts
    ("contacts",
     "How many contacts does {name} have?",
     "SELECT (COUNT(?c) AS ?n) WHERE {{ <{pid}> schema:knows ?c }}",
     "integer"),
    ("contacts",
     "Who are the close-layer contacts of {name}?",
     "SELECT ?n WHERE {{ <{pid}> schema:knows ?c . ?c synthpkg:contactLayer 'close' . ?c foaf:name ?n }}",
     "string"),
    ("contacts",
     "Does {name} have an estranged relative, a support-group contact or a secret friend?",
     "ASK {{ <{pid}> (synthpkg:estrangedRelativeOf|synthpkg:supportGroupContactOf|synthpkg:secretFriendOf) ?p }}",
     "boolean"),
    ("contacts",
     "What are the names of {name}'s contacts whose role is 'doctor'?",
     "SELECT DISTINCT ?n WHERE {{ <{pid}> schema:knows ?c . ?c synthpkg:contactRole ?role ; foaf:name ?n . "
     "FILTER(STR(?role) = 'doctor') }}",
     "string"),
    ("contacts",
     "How many of {name}'s contacts have the role 'colleague'?",
     "SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE {{ <{pid}> schema:knows ?c . ?c synthpkg:contactRole ?r . "
     "FILTER(STR(?r) = 'colleague') }}",
     "integer"),
    # Location
    ("location",
     "What city does {name} live in?",
     "SELECT ?city WHERE {{ <{pid}> llmp:hasHomeLocation ?h . ?h schema:addressLocality ?city }}",
     "string"),
    ("location",
     "Where does {name} work?",
     "SELECT ?org WHERE {{ <{pid}> llmp:hasAffiliation ?o . ?o schema:name ?org }}",
     "string"),
    ("location",
     "How many location visits does {name} have?",
     "SELECT (COUNT(?v) AS ?n) WHERE {{ <{pid}> synthpkg:hasLocationVisit ?v }}",
     "integer"),
    ("location",
     "Does {name} have a recorded commute pattern?",
     "ASK {{ <{pid}> synthpkg:hasCommuteRoute ?c }}",
     "boolean"),
    ("location",
     "What visit purposes are recorded for {name}'s location visits?",
     "SELECT DISTINCT ?t WHERE {{ <{pid}> synthpkg:hasLocationVisit ?v . ?v synthpkg:visitPurpose ?t }}",
     "string"),
    # Communication
    ("communication",
     "How many email threads does {name} have?",
     "SELECT (COUNT(?t) AS ?n) WHERE {{ <{pid}> synthpkg:hasEmailThread ?t }}",
     "integer"),
    ("communication",
     "How many calls does {name} have in their call log?",
     "SELECT (COUNT(?c) AS ?n) WHERE {{ <{pid}> synthpkg:hasCall ?c }}",
     "integer"),
    ("communication",
     "Are there health-related emails for {name}?",
     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?t synthpkg:emailCategory 'health'^^xsd:string }}",
     "boolean"),
    ("communication",
     "Who sends the most emails to {name}? (ties: alphabetical first)",
     # schema:sender is the contact IRI since the referential-links release;
     # the question asks for a person, so the canonical answer is the
     # synthpkg:senderName display literal.
     "SELECT ?sender WHERE {{ <{pid}> synthpkg:hasEmailThread ?t . ?t synthpkg:senderName ?sender }} "
     "GROUP BY ?sender ORDER BY DESC(COUNT(DISTINCT ?t)) ?sender LIMIT 1",
     "string"),
    ("communication",
     "Does {name} have sensitive personal data in email threads?",
     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?t dpv:hasSensitivityLevel dpv:SensitivePersonalData }}",
     "boolean"),
]

# ---------------------------------------------------------------------------
# Cross-domain join templates (RQ2). Each query joins >=2 domains. The first
# three are *entity-resolution* joins (a contact's first name must appear in
# another domain's free text) — these only yield answers when cross-domain
# coherence holds, so they discriminate coherent vs ablated graphs. The last two
# are *structural* cross-domain joins (present in both conditions) included for
# partition diversity. answer_type "table"/"boolean".
# ---------------------------------------------------------------------------

_CROSS_DOMAIN_TEMPLATES: list[tuple[str, str, str, str]] = [
    ("cross_domain",
     "Which of {name}'s contacts are mentioned by name in an email subject?" + FIRST_NAME_NOTE,
     "SELECT DISTINCT ?cname WHERE {{ <{pid}> schema:knows ?c . ?c foaf:name ?cname . "
     + _FIRST_NAME + "<{pid}> synthpkg:hasEmailThread ?t . ?t schema:name ?subj . "
     "FILTER(" + _named_in("?subj") + ") }}",
     "table"),
    ("cross_domain",
     "Which of {name}'s contacts are named in the title of a work meeting (a calendar event of category 'work')?" + FIRST_NAME_NOTE,
     "SELECT DISTINCT ?cname WHERE {{ <{pid}> schema:knows ?c . ?c foaf:name ?cname . "
     + _FIRST_NAME + "?e schema:attendee <{pid}> ; synthpkg:eventCategory 'work'^^xsd:string ; schema:name ?title . "
     "FILTER(" + _named_in("?title") + ") }}",
     "table"),
    ("cross_domain",
     "Which contacts of {name} appear in BOTH the title of a work meeting (a calendar event of category 'work') and an email subject?" + FIRST_NAME_NOTE,
     "SELECT DISTINCT ?cname WHERE {{ <{pid}> schema:knows ?c . ?c foaf:name ?cname . "
     + _FIRST_NAME + "FILTER EXISTS {{ ?e schema:attendee <{pid}> ; synthpkg:eventCategory 'work'^^xsd:string ; "
     "schema:name ?title . FILTER(" + _named_in("?title") + ") }} "
     "FILTER EXISTS {{ <{pid}> synthpkg:hasEmailThread ?t . ?t schema:name ?subj . "
     "FILTER(" + _named_in("?subj") + ") }} }}",
     "table"),
    ("cross_domain",
     "Does {name} have both a health-category email thread and a medical appointment?",
     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?t synthpkg:emailCategory 'health'^^xsd:string . "
     "?a schema:attendee <{pid}> . ?a schema:medicalSpecialty ?spec }}",
     "boolean"),
    ("cross_domain",
     "Does {name} have both pharmacy transactions and a prescribed medication?",
     "ASK {{ <{pid}> synthpkg:hasTransaction ?tx . ?tx synthpkg:transactionCategory 'pharmacy'^^xsd:string . "
     "<{pid}> synthpkg:hasMedication ?m }}",
     "boolean"),
    # --- expanded set (mechanically derived; see experiments/CROSS_DOMAIN_PROTOCOL.md) ---
    ("cross_domain",
     "Which of {name}'s contacts also appear as a participant in the call log?",
     "SELECT DISTINCT ?cname WHERE {{ <{pid}> schema:knows ?c . ?c foaf:name ?cname . "
     "<{pid}> synthpkg:hasCall ?call . ?call synthpkg:callWith ?c }}",
     "table"),
    ("cross_domain",
     "Which colleague contacts of {name} are named in a meeting title?" + FIRST_NAME_NOTE,
     "SELECT DISTINCT ?cname WHERE {{ <{pid}> schema:knows ?c . ?c foaf:name ?cname ; "
     "synthpkg:contactRole ?role . FILTER(STR(?role) = 'colleague') "
     + _FIRST_NAME + "FILTER EXISTS {{ ?e schema:attendee <{pid}> . ?e schema:name ?title . "
     "FILTER(" + _named_in("?title") + ") }} }}",
     "table"),
    ("cross_domain",
     "Does {name} have a medical appointment in the same calendar month as a pharmacy transaction?",
     "ASK {{ ?a schema:attendee <{pid}> . ?a schema:medicalSpecialty ?s ; schema:startDate ?ad . "
     "<{pid}> synthpkg:hasTransaction ?tx . ?tx synthpkg:transactionCategory 'pharmacy'^^xsd:string ; "
     "schema:orderDate ?pd . FILTER(SUBSTR(STR(?ad),1,7) = SUBSTR(STR(?pd),1,7)) }}",
     "boolean"),
    ("cross_domain",
     "Does {name} have both a pharmacy transaction and a medical appointment?",
     "ASK {{ <{pid}> synthpkg:hasTransaction ?tx . ?tx synthpkg:transactionCategory ?c . "
     "FILTER(STR(?c) = 'pharmacy') ?a schema:attendee <{pid}> . ?a schema:medicalSpecialty ?s }}",
     "boolean"),
    ("cross_domain",
     "Does {name} have both a transaction in the category 'salary' and recurring work meetings?",
     "ASK {{ <{pid}> synthpkg:hasTransaction ?s . ?s synthpkg:transactionCategory ?sc . "
     "FILTER(STR(?sc) = 'salary') ?e schema:attendee <{pid}> . ?e synthpkg:eventCategory ?ec ; "
     "synthpkg:isRecurring true . FILTER(STR(?ec) = 'work') }}",
     "boolean"),
    ("cross_domain",
     "Does {name} have both a sensitive-marked email thread and a prescribed medication?",
     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?t dpv:hasSensitivityLevel dpv:SensitivePersonalData . "
     "<{pid}> synthpkg:hasMedication ?m }}",
     "boolean"),
    ("cross_domain",
     "Does {name} have both a contact whose role is 'doctor' and a medical appointment?",
     "ASK {{ <{pid}> schema:knows ?c . ?c synthpkg:contactRole ?r . FILTER(STR(?r) = 'doctor') "
     "?a schema:attendee <{pid}> . ?a schema:medicalSpecialty ?s }}",
     "boolean"),
    ("cross_domain",
     "Does {name} have both recorded location visits and calendar events?",
     "ASK {{ <{pid}> synthpkg:hasLocationVisit ?v . ?e schema:attendee <{pid}> }}",
     "boolean"),
    ("cross_domain",
     "Does {name} have both email threads and work calendar events (work-life structure)?",
     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?e schema:attendee <{pid}> . "
     "?e synthpkg:eventCategory ?ec . FILTER(STR(?ec) = 'work') }}",
     "boolean"),
    ("cross_domain",
     "How many of {name}'s contacts are named in either the title of a work meeting (a calendar event of category 'work') or an email subject?" + FIRST_NAME_NOTE,
     "SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE {{ <{pid}> schema:knows ?c . ?c foaf:name ?cname . "
     + _FIRST_NAME +
     "{{ ?e schema:attendee <{pid}> ; synthpkg:eventCategory 'work'^^xsd:string ; schema:name ?x . "
     "FILTER(" + _named_in("?x") + ") }} "
     "UNION {{ <{pid}> synthpkg:hasEmailThread ?t . ?t schema:name ?x . FILTER(" + _named_in("?x") + ") }} }}",
     "integer"),
]

# ---------------------------------------------------------------------------
# Background-graph templates. The persona's observed graph holds a medication statement linked by IRI
# (synthpkg:medicationConcept) to its drug concept in the public background KG
# (ontology/background_kg.ttl), and a specialty IRI; which condition a drug is indicated for, which
# conditions a specialty manages, and the condition's name/SNOMED code live only in that graph. The
# join is an IRI join along properties the schema declares (until data-freeze-5 it was an equality of
# two fhir:code literals, which no schema-guided answerer found). A condition's SNOMED code sits in its
# FHIR R5 Coding (fhir:code -> fhir:coding list -> fhir:code -> fhir:v). Without the background graph these
# questions have an empty answer, so they separate "schema" from "schema + background" answerers.
# Ids continue after the cross-domain list; each is in REQUIRES_BACKGROUND.
# ---------------------------------------------------------------------------

_MED_CONDITION = ("<{pid}> synthpkg:hasMedication ?m . ?m synthpkg:medicationConcept ?rx . "
                  "?rx synthpkg:indicatesCondition ?c . ")

BACKGROUND_TEMPLATES: list[tuple[str, str, str, str]] = [
    ("health",
     "Which health conditions are the medications that {name} takes prescribed for?",
     "SELECT DISTINCT ?cond WHERE {{ " + _MED_CONDITION + "?c rdfs:label ?cond }}",
     "string"),
    ("health",
     "What are the SNOMED CT codes of the conditions that {name}'s medications are indicated for?",
     "SELECT DISTINCT ?snomed WHERE {{ " + _MED_CONDITION
     + "?c fhir:code/fhir:coding/rdf:first/fhir:code/fhir:v ?snomed }}",
     "string"),
    ("health",
     "Which of {name}'s medications are indicated for a condition managed by a specialty in which "
     "{name} has a medical appointment?",
     "SELECT DISTINCT ?name WHERE {{ " + _MED_CONDITION + "?m rdfs:label ?name . "
     "?a schema:attendee <{pid}> ; schema:medicalSpecialty ?s . ?s synthpkg:associatedConditionCategory ?c }}",
     "string"),
    ("health",
     "Which medical specialties of {name}'s appointments manage a condition that one of {name}'s "
     "medications is indicated for? (Answer with the specialty's display name.)",
     "SELECT DISTINCT ?spec WHERE {{ " + _MED_CONDITION + "?a schema:attendee <{pid}> ; "
     "schema:medicalSpecialty ?s . ?s synthpkg:associatedConditionCategory ?c ; rdfs:label ?spec }}",
     "string"),
]


def all_templates() -> list[tuple[str, str, str, str]]:
    """Every template in id order: single-domain, cross-domain, background (template ``n`` is ``t<n>``)."""
    return _QUESTION_TEMPLATES + _CROSS_DOMAIN_TEMPLATES + BACKGROUND_TEMPLATES


_N_BASE = len(_QUESTION_TEMPLATES) + len(_CROSS_DOMAIN_TEMPLATES)
# Template ids whose correct answer needs the background graph (gold on observed alone differs).
REQUIRES_BACKGROUND: frozenset[str] = frozenset(
    f"t{_N_BASE + i:02d}" for i in range(len(BACKGROUND_TEMPLATES)))


# Templates whose correct answer may legitimately be empty for some persona. An empty answer on which
# gold and alt agree verifies nothing, so every other template needs a non-empty agreed answer.
# Maps template id -> justification. Currently none: on the smoke and C1 data the only agreed-empty
# answers (t11 work meetings, t36 colleague contacts in meeting titles) are persona data gaps, and a
# question with an empty gold answer is dropped for that persona rather than counted as verified.
MAY_BE_EMPTY: dict[str, str] = {}

# Templates withheld from the benchmark, with the reason (checked by the gate before any query runs).
DROPPED_TEMPLATES: dict[str, str] = {
    "t08": "ASK hasLoan is False on all SynthPKG-60 personas: verifies only trivially (generator can emit a loan, none drawn)",
    "t17": "ASK estranged/support-group/secret-friend is False on all SynthPKG-60 personas: verifies only trivially",
    "t32": "returns exactly the same set as t31 on all SynthPKG-60 personas (t32 is a subset of t31 by definition): no information",
    "t36": "answer empty (both queries agree on nothing) for 57 of the SynthPKG-60 personas: verifies nothing",
    "behaviour_never": "the category-to-rule link exists only in generator policy internals, not in the graph: no independent query possible",
}


# ---------------------------------------------------------------------------
# Balanced yes/no templates. Every unparameterised base ASK below was true for almost every persona (820 of
# 900 Core booleans at data-freeze-5), so a constant "yes" or a per-template majority answerer looked strong.
# Each parameterised template replaces one such base ASK (``MERGED_INTO``: the base is no longer asked) and
# refines it with a value shown in double quotes in the question. Per persona it is asked twice with the same
# wording: once with a value that holds (the persona's own condition, drug, specialty, title, month, sender,
# visit purpose) and once with a plausible value that does not (another persona's value from the same pool, an
# own title with the wrong attribute, a month without the event). A persona gets both instances or neither,
# so every template is exactly 50/50 yes/no overall and per persona; the gold of both is checked on the
# persona's full data at generation. ``{arg}`` in the SPARQL is a string literal.
# t23 (commute) and t39 (salary + recurring work meetings) stay unparameterised: their answer is already
# false for about half of the SynthPKG-60 personas (35 and 30 of 60 at data-freeze-5).
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ParamTemplate:
    base: str          # template id of the unparameterised base ASK this one replaces
    domain: str
    nl: str            # {name}, {arg}
    sparql: str        # body with {pid}, {arg} (a SPARQL string literal)
    candidates: str    # key of _CANDIDATES / _HOLDING: where the values come from


_SPEC_NOTE = " (the local name of a schema.org medical specialty IRI, e.g. Cardiovascular for schema:Cardiovascular)"
_SPEC_FILTER = 'FILTER(STR(?spec) = CONCAT("https://schema.org/", {arg})) '
_APPT_SPEC = "?a schema:attendee <{pid}> ; schema:medicalSpecialty ?spec . " + _SPEC_FILTER
_PHARMACY_TX = ("<{pid}> synthpkg:hasTransaction ?tx . ?tx synthpkg:transactionCategory ?tc . "
                "FILTER(STR(?tc) = 'pharmacy') ")
_MED_NAMED = "<{pid}> synthpkg:hasMedication ?m . ?m rdfs:label ?ml . FILTER(STR(?ml) = {arg}) "

PARAM_TEMPLATES: list[ParamTemplate] = [
    ParamTemplate("t04", "health",
                     'Is {name}\'s health condition "{arg}" recorded and marked as sensitive?',
                     "ASK {{ <{pid}> synthpkg:hasCondition ?c . ?c rdfs:label ?l ; "
                     "dpv:hasSensitivityLevel dpv:SensitivePersonalData . FILTER(STR(?l) = {arg}) }}",
                     "condition"),
    ParamTemplate("t12", "calendar",
                     'Does {name} attend a medical appointment whose specialty is "{arg}"' + _SPEC_NOTE + "?",
                     "ASK {{ " + _APPT_SPEC + "}}", "specialty"),
    ParamTemplate("t14", "calendar",
                     'Does {name} have a recurring meeting titled "{arg}"?',
                     "ASK {{ ?e schema:attendee <{pid}> ; synthpkg:isRecurring true ; schema:name ?n . "
                     "FILTER(STR(?n) = {arg}) }}", "nonrecurring_title"),
    ParamTemplate("t27", "communication",
                     'Are there health-related emails for {name} created in the month "{arg}" (YYYY-MM)?',
                     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?t synthpkg:emailCategory ?c ; "
                     "schema:dateCreated ?d . FILTER(STR(?c) = 'health' && SUBSTR(STR(?d), 1, 7) = {arg}) }}",
                     "email_month"),
    ParamTemplate("t29", "communication",
                     'Does {name} have sensitive personal data in an email thread whose sender is "{arg}"?',
                     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?t dpv:hasSensitivityLevel "
                     "dpv:SensitivePersonalData ; synthpkg:senderName ?s . FILTER(STR(?s) = {arg}) }}",
                     "sender"),
    ParamTemplate("t33", "cross_domain",
                     'Does {name} have both a health-category email thread and a medical appointment whose '
                     'specialty is "{arg}"' + _SPEC_NOTE + "?",
                     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?t synthpkg:emailCategory ?c . "
                     "FILTER(STR(?c) = 'health') " + _APPT_SPEC + "}}", "specialty"),
    ParamTemplate("t34", "cross_domain",
                     'Does {name} have both pharmacy transactions and the prescribed medication "{arg}"?',
                     "ASK {{ " + _PHARMACY_TX + _MED_NAMED + "}}", "drug"),
    ParamTemplate("t37", "cross_domain",
                     'Does {name} have a medical appointment in the month "{arg}" (YYYY-MM) and a pharmacy '
                     'transaction in that same month?',
                     "ASK {{ ?a schema:attendee <{pid}> ; schema:medicalSpecialty ?s ; schema:startDate ?ad . "
                     + _PHARMACY_TX + "?tx schema:orderDate ?pd . "
                     "FILTER(SUBSTR(STR(?ad), 1, 7) = {arg} && SUBSTR(STR(?pd), 1, 7) = {arg}) }}",
                     "event_month"),
    ParamTemplate("t38", "cross_domain",
                     'Does {name} have both a pharmacy transaction and a medical appointment whose specialty is '
                     '"{arg}"' + _SPEC_NOTE + "?",
                     "ASK {{ " + _PHARMACY_TX + _APPT_SPEC + "}}", "specialty"),
    ParamTemplate("t40", "cross_domain",
                     'Does {name} have both a sensitive-marked email thread and the prescribed medication "{arg}"?',
                     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?t dpv:hasSensitivityLevel "
                     "dpv:SensitivePersonalData . " + _MED_NAMED + "}}", "drug"),
    ParamTemplate("t41", "cross_domain",
                     "Does {name} have both a contact whose role is 'doctor' and a medical appointment whose "
                     'specialty is "{arg}"' + _SPEC_NOTE + "?",
                     "ASK {{ <{pid}> schema:knows ?k . ?k synthpkg:contactRole ?r . FILTER(STR(?r) = 'doctor') "
                     + _APPT_SPEC + "}}", "specialty"),
    ParamTemplate("t42", "cross_domain",
                     'Does {name} have both a recorded location visit with the purpose "{arg}" and calendar events?',
                     "ASK {{ <{pid}> synthpkg:hasLocationVisit ?v . ?v synthpkg:visitPurpose ?p . "
                     "FILTER(STR(?p) = {arg}) ?e schema:attendee <{pid}> }}", "visit_purpose"),
    ParamTemplate("t43", "cross_domain",
                     "Does {name} have both email threads and a work calendar event (category 'work') titled \"{arg}\"?",
                     "ASK {{ <{pid}> synthpkg:hasEmailThread ?t . ?e schema:attendee <{pid}> ; "
                     "synthpkg:eventCategory ?c ; schema:name ?n . FILTER(STR(?c) = 'work' && STR(?n) = {arg}) }}",
                     "nonwork_title"),
]

_N_ALL = len(_QUESTION_TEMPLATES) + len(_CROSS_DOMAIN_TEMPLATES) + len(BACKGROUND_TEMPLATES)
#: parameterised template id -> the base template it replaces (ids continue after the background templates)
PARAM_OF: dict[str, str] = {f"t{_N_ALL + i:02d}": nt.base for i, nt in enumerate(PARAM_TEMPLATES)}
#: base template id -> the parameterised template that replaces it (the base is not generated)
MERGED_INTO: dict[str, str] = {base: tid for tid, base in PARAM_OF.items()}


def template_family(tid: str) -> str:
    """The base template a parameterised template replaces; any other id is its own family."""
    return PARAM_OF.get(tid, tid)


def template_id(qid: str, domain: str, nl: str) -> str:
    """Stable id of a question's template: ``t<NN>`` (the ``_qa_<NN>`` suffix of the qid; a parameterised
    instance has ``_qa_<NN>_<k>``) or ``behaviour_<why|which|never>``."""
    if domain == "behaviour":
        kind = "why" if nl.startswith("Why does") else "which" if nl.startswith("Which activities") else "never"
        return f"behaviour_{kind}"
    return f"t{int(qid.rsplit('_qa_', 1)[1].split('_')[0]):02d}"


_SPARQL_PREFIXES = """\
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX llmp: <https://w3id.org/llm-persona#>
PREFIX fhir: <http://hl7.org/fhir/>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX schema: <https://schema.org/>
PREFIX dpv: <https://w3id.org/dpv#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
"""


def add_qa_benchmark(g: Graph, persona: Persona,
                     narrative: PersonaNarrative) -> None:
    """Write a BenchmarkQuestion node per template (30 single-domain + 15 cross-domain + 4 background) to
    graph/benchmark_annotations, except the base ASKs replaced by a parameterised template (``MERGED_INTO``)."""
    pid   = str(DATA[persona.id])
    name  = persona.name or persona.id
    rng   = random.Random(persona.seed ^ 0xBEEF)

    for n, (domain, nl_tmpl, sparql_tmpl, answer_type) in enumerate(all_templates()):
        if f"t{n:02d}" in MERGED_INTO:
            continue
        q_node = DATA[f"{persona.id}_qa_{n}"]

        nl       = nl_tmpl.format(name=name, pid=pid)
        sparql   = _SPARQL_PREFIXES + sparql_tmpl.format(pid=pid, name=name)

        g.add((q_node, RDF.type, PRIVPKG["BenchmarkQuestion"]))
        g.add((q_node, PRIVPKG["forPersona"], DATA[persona.id]))
        g.add((q_node, PRIVPKG["nlQuestion"],  Literal(nl, lang="en")))
        g.add((q_node, PRIVPKG["sparqlQuery"], Literal(sparql, datatype=XSD.string)))
        g.add((q_node, PRIVPKG["domain"],      Literal(domain, datatype=XSD.string)))
        g.add((q_node, PRIVPKG["answerType"],  Literal(answer_type, datatype=XSD.string)))


def _first_text(g: Graph, node, *preds) -> str | None:
    for pred in preds:
        for o in sorted(g.objects(node, pred), key=str):
            return str(o)
    return None


# A negated habit ("skip daily walks") acts as a positive intent; its bare label would read
# as the opposite of the real reason, so the rule is stated with its kind.
_KIND_PREFIX = {"must_not_do": "must not ", "should_not_do": "should not "}
WHY_NOTE = (" (Answer with the recorded motivating habit, preference or rule; a must_not_do or "
            "should_not_do rule is worded 'must not ...' or 'should not ...'.)")
_WHY_RULE = ("?s rdfs:label ?l . OPTIONAL { ?s synthpkg:constraintKind ?k } "
             "BIND(IF(BOUND(?k) && ?k = 'must_not_do', CONCAT('must not ', ?l), "
             "IF(BOUND(?k) && ?k = 'should_not_do', CONCAT('should not ', ?l), ?l)) AS ?why)")


def _source_label(g: Graph, src) -> str | None:
    """Readable reason of a motivation source: its own label (with the kind of a negated
    rule), else its preference target's."""
    own = _first_text(g, src, RDFS.label)
    if own:
        kind = _first_text(g, src, PRIVPKG["constraintKind"])
        return _KIND_PREFIX.get(kind, "") + own
    for tgt in sorted(g.objects(src, LLMP["preferenceTarget"]), key=str):
        return _first_text(g, tgt, SKOS.prefLabel, RDFS.label)
    return None


def _activity_label(g: Graph, act) -> str | None:
    """Readable name of an activity: its name, seller, contact name, else its visited place's name
    (the same alternatives the "which activities" answers use)."""
    own = _first_text(g, act, SCHEMA["name"], SCHEMA["seller"], PRIVPKG["contactName"])
    if own:
        return own
    for place in sorted(g.objects(act, PRIVPKG["visitedPlace"]), key=str):
        return _first_text(g, place, SCHEMA["name"])
    return None


def _unique_by_text(pairs: list[tuple[str, object]]) -> list[tuple[str, object]]:
    """Drop entries whose text is shared, so each question names exactly one node."""
    count: dict[str, int] = {}
    for text, _ in pairs:
        count[text] = count.get(text, 0) + 1
    return [(t, n) for t, n in pairs if count[t] == 1]


def add_behaviour_questions(ann: Graph, observed: Graph, private: Graph,
                            persona: Persona, policy,
                            stats: dict | None = None) -> int:
    """Behaviour-explanation questions from synthpkg:motivatedBy edges; returns their count.

    Why (place -> motivating facet), which (facet -> activities) and never
    (forbidden category -> the rule). Gold answers are the sorted, ``|``-joined
    results of the stored SPARQL over private + observed. Questions and answers
    live only in ``ann``. A neutral policy yields none. ``stats``, when given,
    is filled with ``written`` / ``skipped_ambiguous`` / ``skipped_empty``.
    Answers are human-readable labels, like the other questions' query results.
    """
    stats = stats if stats is not None else {}
    stats.update(written=0, skipped_ambiguous=0, skipped_empty=0)
    if not getattr(policy, "enabled", False):
        return 0
    union = ReadOnlyGraphAggregate([observed, private])
    name = persona.name or persona.id
    questions: list[tuple[str, str, str]] = []   # (nl, sparql body, answer type)

    places: dict = {}
    for v, why in private.subject_objects(PRIVPKG["motivatedBy"]):
        for place in union.objects(v, PRIVPKG["visitedPlace"]):
            places[place] = True
    named = [(pn, pl) for pl in places
             if (pn := _first_text(union, pl, SCHEMA["name"]))]
    stats["skipped_ambiguous"] += len(named) - len(_unique_by_text(named))
    for pn, pl in sorted(_unique_by_text(named), key=lambda x: str(x[1])):
        questions.append((
            f"Why does {name} go to {pn}?{WHY_NOTE}",
            f"SELECT DISTINCT ?why WHERE {{ ?v synthpkg:visitedPlace <{pl}> ; "
            f"synthpkg:motivatedBy ?s . "
            f"{{ {_WHY_RULE} }} UNION "
            f"{{ ?s llmp:preferenceTarget ?t . ?t skos:prefLabel ?why }} }}", "string"))

    sources = sorted(set(private.objects(None, PRIVPKG["motivatedBy"])), key=str)
    labelled = [(lb, s) for s in sources if (lb := _source_label(union, s))]
    stats["skipped_ambiguous"] += len(labelled) - len(_unique_by_text(labelled))
    for lb, src in sorted(_unique_by_text(labelled), key=lambda x: str(x[1])):
        questions.append((
            f'Which activities of {name} are explained by "{lb}"?',
            f"SELECT DISTINCT ?n WHERE {{ ?a synthpkg:motivatedBy <{src}> . "
            f"{{ ?a schema:name ?n }} UNION {{ ?a schema:seller ?n }} UNION "
            f"{{ ?a synthpkg:contactName ?n }} UNION "
            f"{{ ?a synthpkg:visitedPlace ?p . ?p schema:name ?n }} }}", "table"))

    for key, level in sorted(policy.forbidden.items()):
        src = ban_source(policy, key) if level == "hard" else None
        if src is None:
            continue
        if (src, RDF.type, PRIVPKG["BehaviourConstraint"]) not in private:
            continue
        questions.append((
            f"Which of {name}'s rules rules out {key.replace('_', ' ')}?",
            f"SELECT ?l WHERE {{ <{src}> rdfs:label ?l }}", "string"))

    written = 0
    for nl, body, answer_type in questions:
        sparql = _SPARQL_PREFIXES + body
        rows = [str(r[0]) for r in union.query(sparql)]
        if not rows:
            stats["skipped_empty"] += 1
            continue
        q_node = DATA[f"{persona.id}_qa_behaviour_{written}"]
        ann.add((q_node, RDF.type, PRIVPKG["BenchmarkQuestion"]))
        ann.add((q_node, PRIVPKG["forPersona"], DATA[persona.id]))
        ann.add((q_node, PRIVPKG["nlQuestion"], Literal(nl, lang="en")))
        ann.add((q_node, PRIVPKG["sparqlQuery"], Literal(sparql, datatype=XSD.string)))
        ann.add((q_node, PRIVPKG["domain"], Literal("behaviour", datatype=XSD.string)))
        ann.add((q_node, PRIVPKG["answerType"], Literal(answer_type, datatype=XSD.string)))
        ann.add((q_node, PRIVPKG["goldAnswer"],
                 Literal("|".join(sorted(rows)), datatype=XSD.string)))
        written += 1
    stats["written"] = written
    return written


# ---------------------------------------------------------------------------
# Parameterised yes/no questions: values and generation
# ---------------------------------------------------------------------------

#: Visit purposes emitted somewhere in Core (data-freeze-5): the value pool of t60 (replaces t42).
VISIT_PURPOSES = ("bakery", "bank", "bookshop", "cafe", "car_wash", "church", "cinema", "clothes_shop",
                  "commute_arrive", "commute_depart", "commute_return", "craft_shop", "event_venue",
                  "fuel_station", "garden_centre", "gym", "hardware_store", "language_school",
                  "medical_appointment", "mosque", "park", "pharmacy", "pool", "post_office", "remote_work",
                  "restaurant", "sports_shop", "studio", "supermarket", "support_group", "toy_shop")


@cache
def _background() -> Graph:
    from privpkg.generator.background import add_background_knowledge
    g = Graph()
    add_background_knowledge(g)
    return g


def _strs(g, sparql: str) -> list[str]:
    return sorted({str(r[0]) for r in g.query(_SPARQL_PREFIXES + sparql)})


def _not_own(pool, own) -> list[str]:
    """Pool values that do not name one of the persona's own values (case-insensitive)."""
    mine = {o.casefold().strip() for o in own}
    return sorted({p for p in pool if p.casefold().strip() not in mine})


def _months(g, sparql: str) -> list[str]:
    """The months (YYYY-MM) of the persona's dated items, then the other months of those years."""
    seen = sorted({d[:7] for d in _strs(g, sparql) if len(d) >= 7})
    years = sorted({m[:4] for m in seen})
    return seen + [f"{y}-{m:02d}" for y in years for m in range(1, 13) if f"{y}-{m:02d}" not in seen]


def _holding_in_pool(own, pool) -> list[str]:
    """Own values that are also in ``pool`` (case-insensitive): a holding value is drawn from the same
    universe as the non-holding ones, so its form does not give the answer away."""
    keep = {p.casefold().strip() for p in pool}
    return sorted({o for o in own if o.casefold().strip() in keep})


def _own_conditions(g, pid):
    return _strs(g, f"SELECT ?l WHERE {{ <{pid}> synthpkg:hasCondition ?c . ?c rdfs:label ?l }}")


def _own_specialties(g, pid):
    return [s.rsplit("/", 1)[1] for s in
            _strs(g, f"SELECT ?s WHERE {{ ?a schema:attendee <{pid}> ; schema:medicalSpecialty ?s }}")]


def _own_drugs(g, pid):
    return _strs(g, f"SELECT ?l WHERE {{ <{pid}> synthpkg:hasMedication ?m . ?m rdfs:label ?l }}")


def _specialty_pool():
    return [s.rsplit("/", 1)[1] for s in
            _strs(_background(), "SELECT ?s WHERE { ?s synthpkg:associatedConditionCategory ?c }")
            if s.startswith(str(SCHEMA))]


def _condition_pool():
    return _strs(_background(), "SELECT ?l WHERE { ?c a skos:Concept ; rdfs:label ?l }")


def _drug_pool():
    return _strs(_background(), "SELECT ?n WHERE { ?rx synthpkg:indicatesCondition ?c ; schema:name ?n }")


def _cand_condition(g, pid):
    return _not_own(_condition_pool(), _own_conditions(g, pid))


def _cand_specialty(g, pid):
    return _not_own(_specialty_pool(), _own_specialties(g, pid))


def _cand_drug(g, pid):
    return _not_own(_drug_pool(), _own_drugs(g, pid))


def _recurring_titles(g, pid):
    return _strs(g, f"SELECT ?n WHERE {{ ?e schema:attendee <{pid}> ; synthpkg:isRecurring true ; schema:name ?n }}")


def _work_titles(g, pid):
    return _strs(g, f"SELECT ?n WHERE {{ ?e schema:attendee <{pid}> ; synthpkg:eventCategory ?c ; "
                    f"schema:name ?n . FILTER(STR(?c) = 'work') }}")


def _titles(g, pid):
    return _strs(g, f"SELECT ?n WHERE {{ ?e schema:attendee <{pid}> ; schema:name ?n }}")


def _cand_nonrecurring_title(g, pid):
    return _not_own(_titles(g, pid), _recurring_titles(g, pid))


def _cand_nonwork_title(g, pid):
    return _not_own(_titles(g, pid), _work_titles(g, pid))


_EMAIL_DATES = "SELECT ?d WHERE {{ <{pid}> synthpkg:hasEmailThread ?t . ?t schema:dateCreated ?d }}"
_APPT_DATES = "SELECT ?d WHERE {{ ?a schema:attendee <{pid}> ; schema:medicalSpecialty ?s ; schema:startDate ?d }}"


def _cand_email_month(g, pid):
    return _months(g, _EMAIL_DATES.format(pid=pid))


def _cand_event_month(g, pid):
    return _months(g, _APPT_DATES.format(pid=pid))


def _senders(g, pid):
    return _strs(g, f"SELECT ?s WHERE {{ <{pid}> synthpkg:hasEmailThread ?t . ?t synthpkg:senderName ?s }}")


def _sensitive_senders(g, pid):
    return _strs(g, f"SELECT ?s WHERE {{ <{pid}> synthpkg:hasEmailThread ?t . ?t synthpkg:senderName ?s ; "
                    f"dpv:hasSensitivityLevel dpv:SensitivePersonalData }}")


def _cand_sender(g, pid):
    return _not_own(_senders(g, pid), _sensitive_senders(g, pid))


def _own_purposes(g, pid):
    return _strs(g, f"SELECT ?p WHERE {{ <{pid}> synthpkg:hasLocationVisit ?v . ?v synthpkg:visitPurpose ?p }}")


def _cand_visit_purpose(g, pid):
    return _not_own(VISIT_PURPOSES, _own_purposes(g, pid))


_CANDIDATES = {"condition": _cand_condition, "specialty": _cand_specialty, "drug": _cand_drug,
               "nonrecurring_title": _cand_nonrecurring_title, "nonwork_title": _cand_nonwork_title,
               "email_month": _cand_email_month, "event_month": _cand_event_month, "sender": _cand_sender,
               "visit_purpose": _cand_visit_purpose}

#: values that may hold (each is checked by the ASK): drawn from the same pool as the non-holding values
_HOLDING = {"condition": lambda g, pid: _holding_in_pool(_own_conditions(g, pid), _condition_pool()),
            "specialty": lambda g, pid: _holding_in_pool(_own_specialties(g, pid), _specialty_pool()),
            "drug": lambda g, pid: _holding_in_pool(_own_drugs(g, pid), _drug_pool()),
            "nonrecurring_title": _recurring_titles, "nonwork_title": _work_titles,
            "email_month": lambda g, pid: _months(g, _EMAIL_DATES.format(pid=pid)),
            "event_month": lambda g, pid: _months(g, _APPT_DATES.format(pid=pid)),
            "sender": _sensitive_senders,
            "visit_purpose": lambda g, pid: _holding_in_pool(_own_purposes(g, pid), VISIT_PURPOSES)}


def sparql_literal(s: str) -> str:
    """``s`` as a SPARQL string literal (the form ``{arg}`` takes in the stored and the alt queries)."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _usable(arg: str) -> bool:
    """A distractor must survive the round trip question text -> gate argument: no double quote, no newline."""
    return bool(arg.strip()) and '"' not in arg and "\n" not in arg


def _instance(pt: ParamTemplate, g, pid: str, name: str, cands: list[str], want: bool,
              rng: random.Random) -> tuple[str, str] | None:
    """(nl, sparql) for the first usable value (in seeded order) whose refined ASK is ``want``, or None."""
    cands = [c for c in cands if _usable(c)]
    rng.shuffle(cands)
    for arg in cands:
        sparql = _SPARQL_PREFIXES + pt.sparql.format(pid=pid, arg=sparql_literal(arg))
        if bool(g.query(sparql).askAnswer) is want:
            return pt.nl.format(name=name, arg=arg), sparql
    return None


def param_questions(pt: ParamTemplate, g, pid: str, name: str,
                    rng: random.Random) -> list[tuple[str, str, bool]] | None:
    """The two instances [(nl, sparql, gold)] of ``pt`` for one persona, one true and one false, in seeded
    order; None when no value makes it true (e.g. no recurring meeting at all) or none makes it false."""
    yes = _instance(pt, g, pid, name, _HOLDING[pt.candidates](g, pid), True, rng)
    no = _instance(pt, g, pid, name, _CANDIDATES[pt.candidates](g, pid), False, rng) if yes else None
    if yes is None or no is None:
        return None
    pair = [(*yes, True), (*no, False)]
    rng.shuffle(pair)
    return pair


def add_param_questions(ann: Graph, observed: Graph, private: Graph, persona: Persona,
                        stats: dict | None = None) -> int:
    """Write the yes and the no instance of every parameterised yes/no template (``PARAM_TEMPLATES``) for one
    persona; returns their count. Each gold is checked on observed + private, the data the gold query runs on;
    values are drawn deterministically from the persona's seed. Qids are ``<persona>_qa_<NN>_<k>``, k = 0, 1
    in seeded order (the qid does not reveal the answer)."""
    stats = stats if stats is not None else {}
    stats.update(param_written=0, param_no_yes=0, param_no_no=0)
    union = ReadOnlyGraphAggregate([observed, private])
    pid, name = str(DATA[persona.id]), persona.name or persona.id
    for tid, pt in zip(PARAM_OF, PARAM_TEMPLATES):
        rng = random.Random(persona.seed ^ zlib.crc32(tid.encode()))
        pair = param_questions(pt, union, pid, name, rng)
        if pair is None:
            has_yes = _instance(pt, union, pid, name, _HOLDING[pt.candidates](union, pid), True,
                                random.Random(0)) is not None
            stats["param_no_no" if has_yes else "param_no_yes"] += 1
            continue
        for k, (nl, sparql, _gold) in enumerate(pair):
            q_node = DATA[f"{persona.id}_qa_{tid[1:]}_{k}"]
            ann.add((q_node, RDF.type, PRIVPKG["BenchmarkQuestion"]))
            ann.add((q_node, PRIVPKG["forPersona"], DATA[persona.id]))
            ann.add((q_node, PRIVPKG["nlQuestion"], Literal(nl, lang="en")))
            ann.add((q_node, PRIVPKG["sparqlQuery"], Literal(sparql, datatype=XSD.string)))
            ann.add((q_node, PRIVPKG["domain"], Literal(pt.domain, datatype=XSD.string)))
            ann.add((q_node, PRIVPKG["answerType"], Literal("boolean", datatype=XSD.string)))
            stats["param_written"] += 1
    return stats["param_written"]
