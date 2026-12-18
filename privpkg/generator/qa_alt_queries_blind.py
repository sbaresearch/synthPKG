"""Independently authored (blind) SPARQL queries for the QA benchmark templates.

Each query is written only from the question text, the ontology and the data
shape.  ``<PERSON>`` is the person placeholder; the two behaviour templates also
contain ``{arg}`` (a SPARQL string literal inserted by the gate).
"""
from __future__ import annotations

# --- name matching helpers (shared by the cross-domain templates) -----------
# First name = first word of foaf:name after any leading titles.  A first name
# is "named" in a text when it occurs as a whole word, ignoring case: both
# sides are lower-cased and every ASCII separator is turned into a space, then
# the padded strings are compared.
_SEP = r'''[-.,;:!?()\\[\\]/\\\"'’–—&+@#|*=<>~`%$^{}]+'''
_TITLES = (
    r"^((Univ\\.Prof|Dipl\\.-Ing|Prof|Dr|Ing|Mag|Ms|Miss|Mr|Mrs|Mx|Frau|Herr|Mme|Mlle)"
    r"\\.?\\s+)+"
)


def _norm(expr: str) -> str:
    return f'CONCAT(" ", LCASE(REPLACE(STR({expr}), "{_SEP}", " ")), " ")'


_FIRST = (
    f'REPLACE(REPLACE(STR(?cname), "{_TITLES}", ""), "\\\\s.*$", "")'
)

_CONTACT = """<PERSON> schema:knows ?c . ?c foaf:name ?cname .
  BIND(""" + _FIRST + """ AS ?first)"""

_MEETING = """<PERSON> synthpkg:hasEvent ?m . ?m schema:attendee <PERSON> ;
       synthpkg:eventCategory ?v1 ; schema:name ?mtitle . FILTER(STR(?v1) = "work")"""

_EMAIL = """<PERSON> synthpkg:hasEmailThread ?th . ?th schema:name ?subj ."""


def _named(text_var: str) -> str:
    """FILTER body: lower-cased padded text contains padded first name."""
    first = f'LCASE(REPLACE(STR(?first), "{_SEP}", " "))'
    return f'CONTAINS({_norm(text_var)}, CONCAT(" ", {first}, " "))'


_NAMED_MEET = (
    "EXISTS { " + _MEETING + " FILTER(" + _named("?mtitle") + ") }"
)
_NAMED_MAIL = (
    "EXISTS { " + _EMAIL + " FILTER(" + _named("?subj") + ") }"
)

_MED_APPT = "<PERSON> synthpkg:hasEvent ?a . ?a a schema:Event ; schema:medicalSpecialty ?_sp ; schema:attendee <PERSON> ."
_PHARMACY = '<PERSON> synthpkg:hasTransaction ?tx . ?tx synthpkg:transactionCategory ?v2 . FILTER(STR(?v2) = "pharmacy")'
_HEALTH_MAIL = '<PERSON> synthpkg:hasEmailThread ?hm . ?hm synthpkg:emailCategory ?v3 . FILTER(STR(?v3) = "health")'
_SENS_MAIL = (
    "<PERSON> synthpkg:hasEmailThread ?sm . "
    "?sm dpv:hasSensitivityLevel dpv:SensitivePersonalData ."
)
_MEDICATION = "<PERSON> synthpkg:hasMedication ?med ."
# medical appointment the person attends (clinic place nodes have no attendee)
_MED_APPT_ATT = "?a a schema:Event ; schema:medicalSpecialty ?_sp ; schema:attendee <PERSON> ."

# --- behaviour reason (shared) ----------------------------------------------
# The reason that motivated an activity: a goal / need label, the label of a
# behaviour constraint (negated kinds are worded "must not ..." /
# "should not ..."), or the target of a preference.
_REASON = """{
      ?w a synthpkg:BehaviourConstraint ; synthpkg:constraintKind ?kind ; rdfs:label ?lab .
      BIND(IF(?kind = "must_not_do", "must not ", IF(?kind = "should_not_do", "should not ", "")) AS ?pre)
      BIND(IF(?pre = "", STR(?lab),
              CONCAT(?pre, LCASE(SUBSTR(STR(?lab), 1, 1)), SUBSTR(STR(?lab), 2))) AS ?reason)
    } UNION {
      ?w rdfs:label ?lab2 . FILTER NOT EXISTS { ?w a synthpkg:BehaviourConstraint }
      BIND(STR(?lab2) AS ?reason)
    } UNION {
      ?w llmp:preferenceTarget/skos:prefLabel ?plab . BIND(STR(?plab) AS ?reason)
    }"""

_DATA = '"https://w3id.org/synthpkg/data/background/"'

_SKOS = "PREFIX skos: <http://www.w3.org/2004/02/skos/core#>\n"

ALT_BY_ID: dict[str, str] = {
    # ---------------------------------------------------------------- health
    "t00": """SELECT DISTINCT ?name WHERE {
  <PERSON> synthpkg:hasCondition ?c . ?c rdfs:label ?name }""",
    "t01": """SELECT DISTINCT ?name WHERE {
  <PERSON> synthpkg:hasMedication ?m . ?m rdfs:label ?name }""",
    "t02": """SELECT (COUNT(DISTINCT ?a) AS ?n) WHERE {
  <PERSON> synthpkg:hasEvent ?a . ?a a schema:Event ; schema:medicalSpecialty ?_sp }""",
    "t03": """SELECT ?spec WHERE {
  <PERSON> synthpkg:hasEvent ?a . ?a a schema:Event ; schema:medicalSpecialty ?spec }
GROUP BY ?spec ORDER BY DESC(COUNT(DISTINCT ?a)) ASC(STR(?spec)) LIMIT 1""",
    "t04": """ASK { { <PERSON> synthpkg:hasCondition ?x } UNION { <PERSON> synthpkg:hasMedication ?x }
  ?x dpv:hasSensitivityLevel dpv:SensitivePersonalData }""",
    # --------------------------------------------------------------- finance
    "t05": """SELECT ?salary WHERE { <PERSON> synthpkg:hasSalaryIncome ?s . ?s schema:price ?salary }""",
    "t06": """SELECT (COUNT(DISTINCT ?t) AS ?n) WHERE { <PERSON> synthpkg:hasTransaction ?t }""",
    "t07": """SELECT ?cat WHERE {
  <PERSON> synthpkg:hasTransaction ?t . ?t synthpkg:transactionCategory ?cat }
GROUP BY ?cat ORDER BY DESC(COUNT(DISTINCT ?t)) ASC(STR(?cat)) LIMIT 1""",
    "t08": """ASK { <PERSON> synthpkg:hasLoan ?l }""",
    "t09": """SELECT DISTINCT ?cur WHERE {
  <PERSON> synthpkg:hasTransaction ?t . ?t schema:priceCurrency ?cur }""",
    # -------------------------------------------------------------- calendar
    "t10": """SELECT (COUNT(DISTINCT ?e) AS ?n) WHERE {
  ?e schema:attendee <PERSON> }""",
    "t11": """SELECT DISTINCT ?title WHERE {
  ?e schema:attendee <PERSON> ; synthpkg:eventCategory ?v4 ; schema:name ?title FILTER(STR(?v4) = "work") }""",
    "t12": """ASK { ?a a schema:Event ; schema:medicalSpecialty ?_sp ; schema:attendee <PERSON> }""",
    "t13": """SELECT ?title WHERE {
  { <PERSON> synthpkg:hasEvent ?e } UNION { ?e schema:attendee <PERSON> }
  ?e schema:startDate ?d ; schema:name ?title }
ORDER BY DESC(STR(?d)) ASC(STR(?title)) LIMIT 1""",
    "t14": """ASK { ?e schema:attendee <PERSON> ; synthpkg:isRecurring true }""",
    # -------------------------------------------------------------- contacts
    "t15": """SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE { <PERSON> schema:knows ?c }""",
    "t16": """SELECT DISTINCT ?name WHERE {
  <PERSON> schema:knows ?c . ?c synthpkg:contactLayer ?v5 ; foaf:name ?name FILTER(STR(?v5) = "close") }""",
    "t17": """ASK { <PERSON> ?rel ?c .
  FILTER(?rel IN (synthpkg:estrangedRelativeOf, synthpkg:supportGroupContactOf,
                  synthpkg:secretFriendOf)) }""",
    "t18": """SELECT DISTINCT ?name WHERE {
  <PERSON> schema:knows ?c . ?c synthpkg:contactRole ?v6 ; foaf:name ?name FILTER(STR(?v6) = "doctor") }""",
    "t19": """SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE {
  <PERSON> schema:knows ?c . ?c synthpkg:contactRole ?v7 FILTER(STR(?v7) = "colleague") }""",
    # -------------------------------------------------------------- location
    "t20": """SELECT DISTINCT ?city WHERE {
  <PERSON> llmp:hasHomeLocation ?h . ?h schema:addressLocality ?city }""",
    "t21": """SELECT DISTINCT ?org WHERE {
  <PERSON> llmp:hasAffiliation ?o . ?o schema:name ?org }""",
    "t22": """SELECT (COUNT(DISTINCT ?v) AS ?n) WHERE { <PERSON> synthpkg:hasLocationVisit ?v }""",
    "t23": """ASK { <PERSON> synthpkg:hasCommuteRoute ?r }""",
    "t24": """SELECT DISTINCT ?purpose WHERE {
  <PERSON> synthpkg:hasLocationVisit ?v . ?v synthpkg:visitPurpose ?purpose }""",
    # --------------------------------------------------------- communication
    "t25": """SELECT (COUNT(DISTINCT ?t) AS ?n) WHERE { <PERSON> synthpkg:hasEmailThread ?t }""",
    "t26": """SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE { <PERSON> synthpkg:hasCall ?c }""",
    "t27": """ASK { <PERSON> synthpkg:hasEmailThread ?t . ?t synthpkg:emailCategory ?v8 FILTER(STR(?v8) = "health") }""",
    "t28": """SELECT ?sender WHERE {
  <PERSON> synthpkg:hasEmailThread ?t . ?t synthpkg:senderName ?sender }
GROUP BY ?sender ORDER BY DESC(COUNT(DISTINCT ?t)) ASC(STR(?sender)) LIMIT 1""",
    "t29": """ASK { <PERSON> synthpkg:hasEmailThread ?t .
  ?t dpv:hasSensitivityLevel dpv:SensitivePersonalData }""",
    # ---------------------------------------------------------- cross-domain
    "t30": f"""SELECT DISTINCT ?cname WHERE {{
  {_CONTACT}
  FILTER({_NAMED_MAIL}) }}""",
    "t31": f"""SELECT DISTINCT ?cname WHERE {{
  {_CONTACT}
  FILTER({_NAMED_MEET}) }}""",
    "t32": f"""SELECT DISTINCT ?cname WHERE {{
  {_CONTACT}
  FILTER({_NAMED_MEET} && {_NAMED_MAIL}) }}""",
    "t33": f"""ASK {{ {_HEALTH_MAIL} {_MED_APPT} }}""",
    "t34": f"""ASK {{ {_PHARMACY} {_MEDICATION} }}""",
    "t35": """SELECT DISTINCT ?cname WHERE {
  <PERSON> schema:knows ?c . ?c foaf:name ?cname .
  <PERSON> synthpkg:hasCall ?call . ?call synthpkg:callWith ?c }""",
    "t36": f"""SELECT DISTINCT ?cname WHERE {{
  {_CONTACT} ?c synthpkg:contactRole ?v9 . FILTER(STR(?v9) = "colleague")
  FILTER({_NAMED_MEET}) }}""",
    "t37": f"""ASK {{ {_MED_APPT} ?a schema:startDate ?ad .
  {_PHARMACY} ?tx schema:orderDate ?od .
  FILTER(SUBSTR(STR(?ad), 1, 7) = SUBSTR(STR(?od), 1, 7)) }}""",
    "t38": f"""ASK {{ {_PHARMACY} {_MED_APPT} }}""",
    "t39": """ASK { <PERSON> synthpkg:hasTransaction ?s . ?s synthpkg:transactionCategory ?v10 . FILTER(STR(?v10) = "salary")
  ?m schema:attendee <PERSON> ; synthpkg:eventCategory ?v11 ; synthpkg:isRecurring true FILTER(STR(?v11) = "work") }""",
    "t40": f"""ASK {{ {_SENS_MAIL} {_MEDICATION} }}""",
    "t41": f"""ASK {{ <PERSON> schema:knows ?d . ?d synthpkg:contactRole ?v12 . FILTER(STR(?v12) = "doctor") {_MED_APPT} }}""",
    "t42": """ASK { <PERSON> synthpkg:hasLocationVisit ?v . ?e schema:attendee <PERSON> }""",
    "t43": """ASK { <PERSON> synthpkg:hasEmailThread ?t .
  ?e schema:attendee <PERSON> ; synthpkg:eventCategory ?v13 FILTER(STR(?v13) = "work") }""",
    "t44": f"""SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE {{
  {_CONTACT}
  FILTER({_NAMED_MEET} || {_NAMED_MAIL}) }}""",
    # ------------------------------------------------- background-graph health
    "t45": """SELECT DISTINCT ?label WHERE {
  <PERSON> synthpkg:hasMedication ?m . ?m synthpkg:medicationConcept ?rx .
  ?rx synthpkg:indicatesCondition ?cond . ?cond rdfs:label ?l . BIND(STR(?l) AS ?label) }""",
    "t46": """SELECT DISTINCT ?code WHERE {
  <PERSON> synthpkg:hasMedication ?m . ?m synthpkg:medicationConcept ?rx .
  ?rx synthpkg:indicatesCondition ?cond .
  ?cond fhir:code/fhir:coding/<http://www.w3.org/1999/02/22-rdf-syntax-ns#rest>*/<http://www.w3.org/1999/02/22-rdf-syntax-ns#first> ?c .
  ?c fhir:system/fhir:v ?sys ; fhir:code/fhir:v ?code .
  FILTER(STR(?sys) = "http://snomed.info/sct") }""",
    "t47": """SELECT DISTINCT ?name WHERE {
  <PERSON> synthpkg:hasMedication ?m . ?m rdfs:label ?name ; synthpkg:medicationConcept ?rx .
  ?rx synthpkg:indicatesCondition ?cond .
  <PERSON> synthpkg:hasEvent ?a . ?a a schema:Event ; schema:medicalSpecialty ?spec .
  ?spec synthpkg:associatedConditionCategory ?cond }""",
    "t48": """SELECT DISTINCT ?label WHERE {
  <PERSON> synthpkg:hasMedication ?m . ?m synthpkg:medicationConcept ?rx .
  ?rx synthpkg:indicatesCondition ?cond .
  <PERSON> synthpkg:hasEvent ?a . ?a a schema:Event ; schema:medicalSpecialty ?spec .
  ?spec synthpkg:associatedConditionCategory ?cond ; rdfs:label ?l . BIND(STR(?l) AS ?label) }""",
    # ------------------------------------------------------------- behaviour
    "behaviour_why": _SKOS + f"""SELECT DISTINCT ?reason WHERE {{
  <PERSON> synthpkg:hasLocationVisit ?v . ?v synthpkg:visitedPlace ?pl ; synthpkg:motivatedBy ?w .
  ?pl schema:name ?pn . FILTER(STR(?pn) = STR({{arg}}))
  {_REASON} }}""",
    "behaviour_which": _SKOS + f"""SELECT DISTINCT ?activity WHERE {{
  {{ <PERSON> synthpkg:hasLocationVisit ?a . ?a synthpkg:visitedPlace/schema:name ?an }}
  UNION {{ <PERSON> synthpkg:hasEvent|synthpkg:hasTransaction|synthpkg:hasEmailThread ?a . ?a schema:name ?an }}
  UNION {{ <PERSON> synthpkg:hasCall ?a . ?a synthpkg:contactName ?an }}
  UNION {{ <PERSON> synthpkg:hasOnlineOrder ?a . ?a schema:seller ?an }}
  ?a synthpkg:motivatedBy ?w .
  {_REASON}
  FILTER(STR(?reason) = STR({{arg}}))
  BIND(STR(?an) AS ?activity) }}""",
}

# ------ parameterised yes/no t49-t61 ------
# Written by a separate blind author (Claude Sonnet, an LLM agent with no access to the gold queries), from the
# question wording only; <PERSON> = persona IRI, {arg} = the string literal bound from the question.
_SPEC = '?a schema:medicalSpecialty ?sp . FILTER(STRAFTER(STR(?sp), "https://schema.org/") = {arg})'
_APPT = "?a schema:attendee <PERSON> . " + _SPEC
_PHARM = "{ <PERSON> synthpkg:hasTransaction ?ph } UNION { <PERSON> synthpkg:hasMedicationRefill ?ph } ?ph synthpkg:transactionCategory ?pcat . FILTER(STR(?pcat) = \"pharmacy\")"
_SENS_MAIL = "<PERSON> synthpkg:hasEmailThread ?t . ?t dpv:hasSensitivityLevel dpv:SensitivePersonalData ."
_MED = "<PERSON> synthpkg:hasMedication ?m . ?m rdfs:label ?ml . FILTER(STR(?ml) = {arg})"

ALT_BY_ID_T49_T61 = {
# t49: condition (fhir:Condition via hasCondition) with label == arg and DPV sensitive level.
"t49": 'ASK { <PERSON> synthpkg:hasCondition ?c . ?c rdfs:label ?l . FILTER(STR(?l) = {arg}) ?c dpv:hasSensitivityLevel dpv:SensitivePersonalData }',
# t50: attended event with schema:medicalSpecialty local name == arg.
"t50": "ASK { " + _APPT + " }",
# t51: attended event, isRecurring true, schema:name == arg.
"t51": 'ASK { ?e schema:attendee <PERSON> ; synthpkg:isRecurring true ; schema:name ?n . FILTER(STR(?n) = {arg}) }',
# t52: email thread category health with dateCreated in YYYY-MM = arg.
"t52": 'ASK { <PERSON> synthpkg:hasEmailThread ?t . ?t synthpkg:emailCategory ?cat ; schema:dateCreated ?d . FILTER(STR(?cat) = "health") FILTER(SUBSTR(STR(?d),1,7) = {arg}) }',
# t53: sensitive thread whose sender display name (synthpkg:senderName or sender foaf:name) == arg.
"t53": 'ASK { ' + _SENS_MAIL + ' { ?t synthpkg:senderName ?s } UNION { ?t schema:sender ?c . ?c foaf:name ?s } FILTER(STR(?s) = {arg}) }',
# t54: health-category thread AND appointment with specialty arg.
"t54": 'ASK { <PERSON> synthpkg:hasEmailThread ?t . ?t synthpkg:emailCategory ?cat . FILTER(STR(?cat) = "health") ' + _APPT + ' }',
# t55: pharmacy transaction AND medication label == arg.
"t55": "ASK { " + _PHARM + " " + _MED + " }",
# t56: appointment (has medicalSpecialty) starting in month arg AND pharmacy transaction in same month (orderDate/refillDate).
"t56": 'ASK { ?a schema:attendee <PERSON> ; schema:medicalSpecialty ?sp ; schema:startDate ?sd . FILTER(SUBSTR(STR(?sd),1,7) = {arg}) ' + _PHARM + ' ?ph schema:orderDate ?pd . FILTER(SUBSTR(STR(?pd),1,7) = {arg}) }',
# t57: pharmacy transaction AND appointment specialty arg.
"t57": "ASK { " + _PHARM + " " + _APPT + " }",
# t58: sensitive-marked thread AND medication label == arg.
"t58": "ASK { " + _SENS_MAIL + " " + _MED + " }",
# t59: contact (schema:knows) with contactRole 'doctor' AND appointment specialty arg.
"t59": 'ASK { <PERSON> schema:knows ?c . ?c synthpkg:contactRole ?role . FILTER(STR(?role) = "doctor") ' + _APPT + ' }',
# t60: location visit with visitPurpose == arg AND attends some event.
"t60": 'ASK { <PERSON> synthpkg:hasLocationVisit ?v . ?v synthpkg:visitPurpose ?vp . FILTER(STR(?vp) = {arg}) ?e schema:attendee <PERSON> }',
# t61: any email thread AND attended event with eventCategory "work" and name == arg.
"t61": 'ASK { <PERSON> synthpkg:hasEmailThread ?t . ?e schema:attendee <PERSON> ; synthpkg:eventCategory ?ec ; schema:name ?n . FILTER(STR(?ec) = "work") FILTER(STR(?n) = {arg}) }',
}
# Ambiguous: t56 (does "medical appointment" require medicalSpecialty? assumed yes; pharmacy date = orderDate, refills carry orderDate too);
# t53 (sender display name: senderName vs foaf:name; both accepted); t49/t58 sensitive = dpv:SensitivePersonalData;
# t60/t61 "calendar events" = any attended schema:Event; t51 recurring = isRecurring true.
ALT_BY_ID.update(ALT_BY_ID_T49_T61)
