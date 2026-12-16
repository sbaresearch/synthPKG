"""QA benchmark helpers: deterministic domain classification + answer execution.

The classifier labels each stored benchmark query as ``single_domain`` or
``cross_domain_join`` purely by inspecting which domain-anchor predicates its
triple patterns touch — no LLM, fully auditable. Answer execution runs the
canonical SPARQL against an observed_pkg graph and normalises the result to a
comparable form (set of tuples / bool / scalar) for deterministic scoring.
"""
from __future__ import annotations

import re

from rdflib import ConjunctiveGraph, Graph, Namespace, RDF

PRIVPKG = Namespace("https://w3id.org/synthpkg/")

# QA questions span private_truth (conditions, salary, home) + observed + background,
# so the benchmark target is the union of those named graphs (NOT observed alone).
_QA_GRAPHS = ["private_truth", "observed_pkg", "background_kg"]


def merged_qa_graph(cg: ConjunctiveGraph) -> Graph:
    """Union of the QA-relevant named graphs — the graph QA queries execute against."""
    from privpkg.namespaces import NAMED_GRAPHS
    g = Graph()
    for name in _QA_GRAPHS:
        for t in cg.get_context(NAMED_GRAPHS[name]):
            g.add(t)
    return g

# Domain-anchor predicates (local names). Shared/cross-cutting predicates
# (schema:name, foaf:name, rdf:type, schema:startDate, price, etc.) are ignored
# so the classification reflects genuine domain joins, not incidental literals.
_PREDICATE_DOMAIN = {
    # health
    "hasCondition": "health", "hasMedication": "health",
    "hasAppointment": "health", "specialty": "health",
    # finance
    "hasSalaryIncome": "finance", "hasTransaction": "finance",
    "hasLoan": "finance", "transactionCategory": "finance",
    # calendar
    "attendee": "calendar", "eventCategory": "calendar", "isRecurring": "calendar",
    # contacts
    "knows": "contacts", "contactLayer": "contacts", "contactRole": "contacts",
    "lifePartnerOf": "contacts", "estrangedRelativeOf": "contacts",
    "supportGroupContactOf": "contacts", "secretFriendOf": "contacts",
    # location
    "hasHomeLocation": "location", "hasAffiliation": "location",
    "hasLocationVisit": "location", "hasCommute": "location",
    "hasCommuteRoute": "location", "locationType": "location", "visitPurpose": "location",
    # communication
    "hasEmailThread": "communication", "hasCall": "communication",
    "emailCategory": "communication", "sender": "communication",
}

_PRED_RE = re.compile(r"\b(?:synthpkg|schema|fhir|foaf|dpv|llmp|rel):([A-Za-z]+)")


def domains_touched(sparql: str) -> set[str]:
    """Set of domains whose anchor predicates appear in the query."""
    return {
        _PREDICATE_DOMAIN[ln]
        for ln in _PRED_RE.findall(sparql)
        if ln in _PREDICATE_DOMAIN
    }


def classify(sparql: str) -> str:
    """'cross_domain_join' if >=2 domains are touched, else 'single_domain'."""
    return "cross_domain_join" if len(domains_touched(sparql)) >= 2 else "single_domain"


def extract_qa(graph: Graph) -> list[dict]:
    """Extract benchmark questions from a benchmark_annotations graph."""
    out = []
    for q in graph.subjects(RDF.type, PRIVPKG.BenchmarkQuestion):
        nl = graph.value(q, PRIVPKG.nlQuestion)
        sparql = graph.value(q, PRIVPKG.sparqlQuery)
        domain = graph.value(q, PRIVPKG.domain)
        atype = graph.value(q, PRIVPKG.answerType)
        if sparql is None:
            continue
        out.append({
            "qid": str(q).rsplit("/", 1)[-1],
            "nl": str(nl) if nl else "",
            "sparql": str(sparql),
            "domain": str(domain) if domain else "",
            "answer_type": str(atype) if atype else "",
            "label": ("behaviour" if str(domain) == "behaviour"
                      else classify(str(sparql))),
        })
    return out


def behaviour_kind(nl: str) -> str:
    """why / which / never, from the fixed wording of a behaviour question."""
    if nl.startswith("Why does"):
        return "why"
    if nl.startswith("Which activities"):
        return "which"
    return "never"


def question_key(q: dict) -> str:
    """Cross-persona key of a question.

    Template questions share an index across personas (``qid`` suffix). Behaviour
    questions are generated per persona and their count varies, so they are keyed
    by kind plus the full qid (which carries the persona id).
    """
    if q["domain"] == "behaviour":
        return f"behaviour_{behaviour_kind(q['nl'])}_{q['qid']}"
    return q["qid"].split("_qa_")[-1]


def index_questions(qa: list[dict], persona_name: str, meta: dict) -> dict:
    """Canonical map key -> question for one persona; fills ``meta`` (key -> label, nl).

    ``meta`` is shared across personas: template keys are recorded once (first
    persona wins, as before), behaviour keys are persona-specific.
    """
    canon = {}
    for q in qa:
        k = question_key(q)
        canon[k] = q
        if k not in meta:
            meta[k] = {"label": q["label"],
                       "nl": q["nl"].replace(persona_name or "", "the person")}
    return canon


def normalize_answer(result) -> object:
    """Normalise an rdflib query result to a comparable, hashable form.

    ASK -> bool; SELECT -> frozenset of value tuples (order-independent).
    """
    if result.type == "ASK":
        return bool(result.askAnswer)
    rows = set()
    for row in result:
        rows.add(tuple("" if v is None else str(v) for v in row))
    return frozenset(rows)


class _QueryTimeout(Exception):
    pass


def execute(sparql: str, data: Graph, timeout_s: int = 10):
    """Execute a SPARQL query against `data`; return (normalized_answer, ok).

    A hard wall-clock timeout (SIGALRM, main thread) guards against pathological
    queries — notably unbounded/cartesian joins an LLM system-under-test may emit,
    which can otherwise run effectively forever in rdflib. A query that does not
    return within `timeout_s` is treated as a failure (ok=False), which is the
    correct outcome for scoring (an answer you cannot compute is not an answer).
    """
    import signal

    def _handler(signum, frame):
        raise _QueryTimeout()

    old = None
    try:
        old = signal.signal(signal.SIGALRM, _handler)
        signal.alarm(timeout_s)
    except (ValueError, AttributeError):
        old = None  # not in main thread / no SIGALRM — run without the guard
    try:
        res = data.query(sparql)
        return normalize_answer(res), True
    except Exception:
        return None, False
    finally:
        if old is not None:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)


def answer_f1(gen, canon) -> float:
    """Set-overlap F1 between a generated and canonical answer (partial credit).

    Booleans: 1.0 if equal else 0.0. Result sets: F1 of the row sets (1.0 for two
    empty sets — both correctly found nothing). None (failed exec) -> 0.0.
    """
    if gen is None or canon is None:
        return 0.0
    if isinstance(canon, bool) or isinstance(gen, bool):
        return 1.0 if gen == canon else 0.0
    g, c = set(gen), set(canon)
    if not g and not c:
        return 1.0
    if not g or not c:
        return 0.0
    tp = len(g & c)
    if tp == 0:
        return 0.0
    prec = tp / len(g)
    rec = tp / len(c)
    return 2 * prec * rec / (prec + rec)


def is_empty_answer(ans) -> bool:
    """True if an answer carries no information (False ASK / empty result set)."""
    if isinstance(ans, bool):
        return ans is False
    if ans is None:
        return True
    return len(ans) == 0
