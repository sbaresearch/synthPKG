"""What the observed data gives away (GET /exposure): each benchmark question run on observed vs observed + private."""
from __future__ import annotations

import threading

from rdflib import RDF, Graph, URIRef

from privpkg.namespaces import PROV, PRIVPKG
from privpkg.provenance import SOURCE_PROJECTION
from viewer.graph import GraphStore, _local

_LOCK = threading.Lock()   # rdflib's SPARQL parser (pyparsing) is not thread-safe; the server runs sync routes in a pool
VERDICTS: tuple[str, ...] = ("exposed", "partial", "hidden", "empty", "error")


def run(g: Graph, query: str) -> tuple[list[list[str | None]], list[str]]:
    """Rows as sorted lists of strings (ASK: [["true"]] or []) and the IRIs bound in them."""
    result = g.query(query)
    if result.type == "ASK":
        return ([["true"]] if result.askAnswer else []), []
    rows, iris = [], set()
    for row in result:
        rows.append([None if v is None else str(v) for v in row])
        iris.update(str(v) for v in row if isinstance(v, URIRef))
    return sorted(rows, key=lambda r: [x or "" for x in r]), sorted(iris)


def verdict(observed: list[list], full: list[list]) -> str:
    """exposed: same non-empty answer; partial: a non-empty observed answer that differs from the full one
    (a strict subset, or a different aggregate); hidden: only the full run answers; empty: neither does."""
    obs, whole = {tuple(r) for r in observed}, {tuple(r) for r in full}
    if not obs:
        return "hidden" if whole else "empty"
    return "exposed" if obs == whole else "partial"


def _question(ann: Graph, q: URIRef, observed: Graph, full: Graph) -> dict:
    text = lambda p: str(ann.value(q, p) or "")
    rec = {"id": str(q), "question": text(PRIVPKG.nlQuestion), "domain": text(PRIVPKG.domain),
           "answer_type": text(PRIVPKG.answerType), "observed": [], "full": [], "entities": []}
    try:
        rec["observed"], rec["entities"] = run(observed, text(PRIVPKG.sparqlQuery))
        rec["full"], _ = run(full, text(PRIVPKG.sparqlQuery))
        rec["verdict"] = verdict(rec["observed"], rec["full"])
    except Exception as exc:   # rdflib raises parser and evaluation errors of many types
        rec.update(observed=[], full=[], entities=[], verdict="error", message=str(exc))
    return rec


def _derived(store: GraphStore, ann: Graph, pid: str) -> list[dict]:
    mine = store.persona_subjects(pid)
    by: dict[URIRef, list[URIRef]] = {}
    for derived, private in ann.subject_objects(PROV.wasDerivedFrom):
        if derived in mine or private in mine:
            by.setdefault(private, []).append(derived)
    label = lambda n: store._label(n) or _local(str(n))
    return [{"private": str(p), "label": label(p),
             "observed": [{"id": str(d), "label": label(d), "projection": str(ann.value(d, SOURCE_PROJECTION) or "") or None}
                          for d in sorted(ds, key=str)]}
            for p, ds in sorted(by.items(), key=lambda kv: str(kv[0]))]


def _compute(store: GraphStore, pid: str) -> dict:
    iri = store._iri(pid)   # UnknownPersona before anything else
    ann = store.annotations
    if ann is None:
        return {"available": False, "questions": [], "derived": [], "counts": dict.fromkeys(VERDICTS, 0)}
    observed, full = store.persona_graph(pid, ["observed"]), store.persona_graph(pid, ["observed", "private"])
    asked = sorted((q for q in ann.subjects(PRIVPKG.forPersona, iri) if (q, RDF.type, PRIVPKG.BenchmarkQuestion) in ann), key=str)
    questions = [_question(ann, q, observed, full) for q in asked]
    counts = dict.fromkeys(VERDICTS, 0)
    for q in questions:
        counts[q["verdict"]] += 1
    return {"available": True, "questions": questions, "derived": _derived(store, ann, pid), "counts": counts}


def exposure(store: GraphStore, pid: str) -> dict:
    """Computed on first request under the SPARQL lock; cached until store.load()."""
    key = ("exposure", pid)
    with _LOCK:
        if key not in store.cache:
            store.cache[key] = _compute(store, pid)
        return store.cache[key]
