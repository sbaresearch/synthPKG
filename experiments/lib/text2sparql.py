"""Text-to-SPARQL system under test (B1).

Given a natural-language question and a compact schema card, an LLM generates a
SPARQL query over the observed PKG. Generation is *data-independent* (the question
text is identical across personas/conditions), so each unique question is generated
once and cached on disk by content hash, then reused. The query uses a <PERSON>
placeholder substituted with the actual persona IRI at execution time.

The LLM here is the *system under test*, never the grader — scoring compares the
generated query's result set against the canonical query's result set (see
experiments/lib/qa.py).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

# Overridable to keep a round's generations in their own directory. The manual
# override used to be load-bearing: the cache key was (model, question) only,
# so editing the schema card silently replayed answers written against the old
# one. Since 2026-09-20 the key includes a hash of the card, so a card edit is
# a cache miss whether or not anyone remembers to set this.
import os
CACHE_DIR = Path(os.environ.get(
    "SYNTHPKG_QA_CACHE",
    Path(__file__).resolve().parents[1] / "qa_cache"))

PERSON_PLACEHOLDER = "<PERSON>"

# Compact schema card: the predicates/classes a question may need. Deliberately
# describes the vocabulary without leaking the canonical queries.
SCHEMA_CARD = """\
You are given an RDF personal knowledge graph (observed PKG). Prefixes:
  synthpkg: <https://w3id.org/synthpkg/>
  schema:  <https://schema.org/>
  fhir:    <http://hl7.org/fhir/>
  foaf:    <http://xmlns.com/foaf/0.1/>
  dpv:     <https://w3id.org/dpv#>
  llmp:    <https://w3id.org/llm-persona#>
  rel:     <http://purl.org/vocab/relationship/>
  xsd:     <http://www.w3.org/2001/XMLSchema#>

The person of interest is the IRI <PERSON>. Relevant patterns:
  Health:        <PERSON> synthpkg:hasCondition ?c ; synthpkg:hasMedication ?m .
                 <PERSON> synthpkg:hasEvent ?a . ?a a schema:MedicalClinic ;
                 schema:medicalSpecialty ?s .
                 <PERSON> synthpkg:hasMedicationRefill ?rf . ?rf synthpkg:refillDate ?rd ;
                 synthpkg:medicationLabel ?rxl .
                 ?c dpv:hasSensitivityLevel dpv:SensitivePersonalData .
                 (a condition's code: ?c fhir:code/fhir:coding/rdf:first/fhir:code/fhir:v ?snomed;
                 the Coding is an rdf:List, primitives sit behind fhir:v.)
  Finance:       <PERSON> synthpkg:hasSalaryIncome ?n . ?n schema:price ?p .
                 <PERSON> synthpkg:hasTransaction ?t . ?t synthpkg:transactionCategory ?cat ;
                 schema:name ?merchant ; schema:priceCurrency ?cur . <PERSON> synthpkg:hasLoan ?l .
  Calendar:      <PERSON> synthpkg:hasEvent ?e . ?e schema:attendee <PERSON> ;
                 schema:name ?title ; synthpkg:eventCategory ?ecat ;
                 schema:startDate ?d ; synthpkg:isRecurring ?r .
                 ?e synthpkg:involvesEntity ?contact .
  Contacts:      <PERSON> schema:knows ?c . ?c foaf:name ?cname ;
                 synthpkg:contactLayer ?layer ; synthpkg:contactRole ?role .
                 <PERSON> ?relprop ?pr . (?relprop in rel:lifePartnerOf, synthpkg:estrangedRelativeOf,
                 synthpkg:supportGroupContactOf, synthpkg:secretFriendOf: sub-properties of llmp:hasRelationship)
  Location:      <PERSON> llmp:hasHomeLocation ?h . ?h schema:addressLocality ?city .
                 <PERSON> llmp:hasAffiliation ?o . ?o schema:name ?org .
                 <PERSON> synthpkg:hasLocationVisit ?v . ?v synthpkg:locationType ?lt .
                 <PERSON> synthpkg:hasCommuteRoute ?cm . ?cm synthpkg:commuteMode ?mode .
  Communication: <PERSON> synthpkg:hasEmailThread ?th . ?th schema:name ?subj ;
                 schema:sender ?senderIRI ; synthpkg:senderName ?sname ;
                 schema:recipient <PERSON> ; synthpkg:emailCategory ?emcat ;
                 dpv:hasSensitivityLevel ?lvl . <PERSON> synthpkg:hasCall ?call .
                 (schema:sender is the contact's IRI; the display name is the
                 synthpkg:senderName literal.)
  Travel:        <PERSON> synthpkg:hasTrip ?tr . ?tr a synthpkg:Trip ;
                 synthpkg:destination ?dest ; synthpkg:travelPurpose ?tp ;
                 time:hasBeginning/time:inXSDDateTimeStamp ?tb ;
                 time:hasEnd/time:inXSDDateTimeStamp ?te .
  Sensors:       ?obs a sosa:Observation ; sosa:madeBySensor ?sensor ;
                 sosa:hasFeatureOfInterest <PERSON> ;
                 sosa:observedProperty synthpkg:steps ;
                 sosa:hasSimpleResult ?val ; synthpkg:resultDate ?date .
                 (synthpkg:resultDate is a typed xsd:date - no SUBSTR needed.)
  Life events:   <PERSON> llmp:hasLifeEvent ?phase . (life phases of the person.)
Names in titles/subjects are free text; matching a contact to a meeting/email may
require string matching (CONTAINS/STRBEFORE on the first name). Extra prefixes:
  time: <http://www.w3.org/2006/time#>   sosa: <http://www.w3.org/ns/sosa/>"""

_PROMPT = """\
{schema}

Write a single SPARQL query that answers the question. Use the prefixes above and
the IRI <PERSON> for the person. Return ONLY the SPARQL query inside a ```sparql
code block, no explanation.

Question: {question}"""


def _hash(model: str, question: str, schema: str = SCHEMA_CARD) -> str:
    """Cache key over model, question *and* the schema card.

    The card is part of the prompt, so two runs that show the model different
    vocabularies are different conditions. Before 2026-09-20 the key omitted
    it, which meant editing the card silently replayed answers produced from
    the old one -- including answers written against three predicates the
    card named but the data never had (hasAppointment, specialty and
    hasCommute, corrected the same day). Keying on the card makes such an
    edit a cache miss, as it must be.
    """
    h = hashlib.sha256(
        f"{model}\x00{question}\x00{hashlib.sha256(schema.encode()).hexdigest()[:16]}"
        .encode()).hexdigest()[:32]
    return h


def _extract_sparql(text: str) -> str:
    m = re.search(r"```(?:sparql)?\s*(.+?)```", text, re.DOTALL | re.IGNORECASE)
    q = m.group(1) if m else text
    return q.strip()


def _call_anthropic(prompt: str, model: str, api_key: str | None) -> tuple[str, str | None]:
    import anthropic
    client = anthropic.Anthropic(api_key=api_key)
    # 600 was ample for non-thinking models, but Claude 5-family models spend
    # part of the budget on adaptive thinking before emitting the query, so a
    # tight cap truncates valid SPARQL (observed: 27% invalid for sonnet-5 at
    # 600). Raising the ceiling cannot change a model whose output already fits.
    resp = client.messages.create(
        model=model, max_tokens=4000,
        messages=[{"role": "user", "content": prompt}])
    # Claude 5-family models (sonnet-5, opus-5) run adaptive thinking by
    # default, so content[0] is a ThinkingBlock and indexing it raises
    # AttributeError. Take the first *text* block instead -- correct on every
    # model, thinking or not.
    text = next((b.text for b in resp.content if b.type == "text"), "")
    return text, getattr(resp, "model", None)


def _call_openai(prompt: str, model: str, api_key: str | None) -> tuple[str, str | None]:
    """OpenAI Responses API via urllib (same pattern as narrative.py)."""
    import os
    import urllib.request
    import urllib.error
    key = api_key or os.environ.get("OPENAI_API_KEY")
    payload = {"model": model, "input": prompt, "max_output_tokens": 800}
    req = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw = data.get("output_text") or ""
    if not raw:
        for item in data.get("output", []):
            if item.get("type") != "message":
                continue
            for content in item.get("content", []):
                if content.get("type") in ("output_text", "text"):
                    raw = content.get("text", "")
                    break
            if raw:
                break
    return raw, data.get("model")


def _provider_for(model: str) -> str:
    return "openai" if model.startswith(("gpt-", "o1", "o3", "o4", "o5")) else "anthropic"


def generate_sparql(question: str, model: str = "claude-haiku-4-5",
                    api_key: str | None = None) -> str:
    """Return a SPARQL query (with <PERSON> placeholder) for the NL question.

    Cached on disk by (model, question) — generation is data-independent. Provider
    (Anthropic vs OpenAI) is inferred from the model id, so a second system-under-test
    from a different family is a drop-in `model=` change.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{_hash(model, question)}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text())["sparql"]

    prompt = _PROMPT.format(schema=SCHEMA_CARD, question=question)
    raw, resp_model = (_call_openai if _provider_for(model) == "openai"
                       else _call_anthropic)(prompt, model, api_key)
    sparql = _extract_sparql(raw)
    cache_file.write_text(json.dumps(
        {"model": model,
         "model_id": resp_model or f"unrecorded:{model}",
         "question": question, "raw": raw, "sparql": sparql}, indent=2))
    return sparql


_STD_PREFIXES = (
    "PREFIX synthpkg: <https://w3id.org/synthpkg/>\n"
    "PREFIX fhir: <http://hl7.org/fhir/>\n"
    "PREFIX schema: <https://schema.org/>\n"
    "PREFIX dpv: <https://w3id.org/dpv#>\n"
    "PREFIX llmp: <https://w3id.org/llm-persona#>\n"
    "PREFIX rel: <http://purl.org/vocab/relationship/>\n"
    "PREFIX foaf: <http://xmlns.com/foaf/0.1/>\n"
    "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>\n"
)


def ensure_prefixes(sparql: str) -> str:
    """Prepend the standard prefixes the schema card declares, if the generated
    query omitted them. The prefixes are part of the task context given to the
    model, so a missing-prefix parse error is a harness artifact, not a capability
    gap — fixing it avoids unfairly penalising the system under test. Any prefix
    the query already declares is left untouched (its declaration wins)."""
    declared = set()
    for line in sparql.splitlines():
        s = line.strip()
        if s.upper().startswith("PREFIX"):
            declared.add(s.split()[1].rstrip(":"))
    add = "".join(p for p in _STD_PREFIXES.splitlines(keepends=True)
                  if p.split()[1].rstrip(":") not in declared)
    return add + sparql


#: Placeholder spellings observed across systems under test. The prompt asks for
#: ``<PERSON>``; models differ in how faithfully they reproduce it, and an
#: unbound spelling produces a SPARQL parse error that would otherwise be scored
#: as the model failing at SPARQL rather than at an instruction-following
#: convention. Normalising here treats every SUT alike.
_PERSON_VARIANTS = ("<PERSON>", "PERSON_IRI", "<PERSON_IRI>", "{{PERSON}}",
                    "{PERSON}", ":PERSON", "?PERSON_IRI")


def bind_person(sparql: str, person_iri: str) -> str:
    """Replace the <PERSON> placeholder with the actual persona IRI; ensure prefixes."""
    bound = sparql.replace(PERSON_PLACEHOLDER, f"<{person_iri}>")
    for variant in _PERSON_VARIANTS:
        bound = bound.replace(variant, f"<{person_iri}>")
    # Bare PERSON as a standalone token (sonnet-5 emits this form); guard the
    # word boundary so PERSONAL/PERSON_NAME in a label are left alone.
    bound = re.sub(r"(?<![\w<?:])PERSON(?![\w>])", f"<{person_iri}>", bound)
    return ensure_prefixes(bound)
