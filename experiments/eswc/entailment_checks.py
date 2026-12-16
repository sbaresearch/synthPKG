"""Ontology-level checks on persona graphs: LLMP usage, deprecated terms, unintended OWL-RL entailments."""
from __future__ import annotations

import logging
import multiprocessing
import re
import warnings
from pathlib import Path

from rdflib import OWL, RDF, RDFS, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection

REPO = Path(__file__).resolve().parents[2]
LLMP_NS = "https://w3id.org/llm-persona#"
XSD = "http://www.w3.org/2001/XMLSchema#"
OWL_TIMEOUT_S = 900.0
ERR_ERROR = URIRef("http://www.daml.org/2002/03/agents/agent-ont#error")
_DISJOINT_MSG = re.compile(r"Disjoint classes .* and .* have a common individual (\S+)$")


def _subclasses_of(g: Graph, cls: URIRef) -> set:
    out, todo = {cls}, [cls]
    while todo:
        for sub in g.subjects(RDFS.subClassOf, todo.pop()):
            if sub not in out:
                out.add(sub)
                todo.append(sub)
    return out


def _bench() -> Graph:
    g = Graph()
    g.parse(str(REPO / "ontology" / "synthpkg.ttl"), format="turtle")
    return g


def _deprecated_terms(bench: Graph) -> set:
    return {s for s in bench.subjects(OWL.deprecated, Literal(True)) if isinstance(s, URIRef)}


def check_llmp_usage(data: Graph, llmp: Graph) -> list[str]:
    """Problems: an LLMP property whose subject/object is typed only outside its declared
    domain/range (untyped nodes are not judged), or an owl:deprecated synthpkg term in `data`."""
    problems: list[str] = []
    bench = _bench()
    hierarchy = llmp + bench  # bench classes specialise LLMP ones (e.g. EntertainmentPreference)
    types: dict = {}
    for s, t in data.subject_objects(RDF.type):
        types.setdefault(s, set()).add(t)
    ok_cache: dict = {}

    def admits(cls: URIRef, node) -> bool:
        if node not in types:
            return True
        key = cls
        if key not in ok_cache:
            ok_cache[key] = _subclasses_of(hierarchy, cls)
        return bool(types[node] & ok_cache[key])

    for p in set(data.predicates()):
        if not isinstance(p, URIRef):
            continue
        domains = [d for d in llmp.objects(p, RDFS.domain) if isinstance(d, URIRef)]
        ranges = [r for r in llmp.objects(p, RDFS.range) if isinstance(r, URIRef)]
        if not (domains or ranges):
            continue
        for s, _, o in data.triples((None, p, None)):
            for d in domains:
                if not admits(d, s):
                    problems.append(f"domain: {s} {p} outside {d}")
            for r in ranges:
                is_dt = str(r).startswith(XSD) or r in (RDFS.Literal, RDF.langString)
                if is_dt and not isinstance(o, Literal):
                    problems.append(f"range: {s} {p} {o} is not a literal ({r})")
                elif not is_dt and isinstance(o, Literal):
                    problems.append(f"range: {s} {p} literal {o!r} where class {r} expected")
                elif not is_dt and not admits(r, o):
                    problems.append(f"range: {s} {p} {o} outside {r}")
    deprecated = _deprecated_terms(bench)
    used = {p for p in data.predicates() if p in deprecated} | {o for o in data.objects(None, RDF.type) if o in deprecated}
    problems += [f"deprecated term in data: {t}" for t in sorted(used)]
    return problems


def declared_disjoint_pairs(ontologies: Graph) -> set[tuple]:
    """Class pairs declared disjoint (owl:disjointWith and owl:AllDisjointClasses), as sorted tuples."""
    pairs = {tuple(sorted((a, b))) for a, b in ontologies.subject_objects(OWL.disjointWith)
             if isinstance(a, URIRef) and isinstance(b, URIRef)}
    for node in ontologies.subjects(RDF.type, OWL.AllDisjointClasses):
        members = [m for m in Collection(ontologies, ontologies.value(node, OWL.members)) if isinstance(m, URIRef)]
        pairs |= {tuple(sorted((a, b))) for i, a in enumerate(members) for b in members[i + 1:]}
    return pairs


def _entail(observed: Graph, background: Graph, ontologies: Graph, private_only: set,
            private_truth: Graph, card: Graph | None = None) -> dict:
    import owlrl
    logging.getLogger("rdflib.term").setLevel(logging.CRITICAL)
    data_nodes = {n for g in (observed, background) for t in g for n in (t[0], t[2]) if isinstance(n, URIRef)}
    g = Graph()
    for src in (ontologies, background, observed):
        for t in src:
            g.add(t)
    before = set(g)
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics, axiomatic_triples=False, datatype_axioms=False).expand(g)
    new_private = {t for t in g if t[1] in private_only and t not in before}
    per_predicate: dict[str, int] = {}
    for _, p, _ in new_private:
        per_predicate[str(p)] = per_predicate.get(str(p), 0) + 1
    withheld = sum(t in g and t not in before for t in private_truth)
    asserted = sum(t[1] in private_only for t in observed)
    in_card = sum(t[1] in private_only for t in card) if card is not None else 0
    pairs = {frozenset((a, b)) for a, b in g.subject_objects(OWL.sameAs)
             if a != b and a in data_nodes and b in data_nodes}
    # owlrl records cax-dw/cax-adc violations as error-message nodes, not as owl:Nothing typings
    names = {str(n) for n in data_nodes}
    conflicted = set()
    for msg in g.objects(None, ERR_ERROR):
        m = _DISJOINT_MSG.match(str(msg))
        if m and m.group(1) in names:
            conflicted.add(m.group(1))
    nothing = conflicted | {str(s) for s in g.subjects(RDF.type, OWL.Nothing) if s in data_nodes}
    return {"inferred_private_triples": len(new_private), "inferred_withheld_values": withheld,
            "per_predicate": dict(sorted(per_predicate.items())), "asserted_private_triples": asserted,
            "asserted_private_in_card": in_card, "sameas_collapse": len(pairs),
            "disjoint_type_conflicts": len(nothing)}


def _worker(conn, args) -> None:
    try:
        conn.send(("ok", _entail(*args)))
    except BaseException as exc:
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def unintended_entailments(observed: Graph, background: Graph, ontologies: Graph,
                           private_only: set, private_truth: Graph, card: Graph | None = None,
                           timeout: float = OWL_TIMEOUT_S) -> dict:
    """OWL 2 RL closure of ontologies + background + observed, run in a forked process with a timeout.

    A measurement of what the public part (ontologies + background + observed) derives, not a guarantee.
    inferred_private_triples: new triples with a private-only predicate (per_predicate: their count by
    predicate); inferred_withheld_values: new triples that also occur in `private_truth`;
    asserted_private_triples / asserted_private_in_card: private-only triples written in observed / in
    the persona card (if given). sameas_collapse: sameAs pairs between distinct IRIs of the data;
    disjoint_type_conflicts: data nodes inferred owl:Nothing. Raises TimeoutError on timeout,
    RuntimeError when the worker fails or dies.
    """
    ctx = multiprocessing.get_context("fork")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_worker, args=(child, (observed, background, ontologies, set(private_only), private_truth, card)), daemon=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        proc.start()
    child.close()
    try:
        if not parent.poll(timeout):
            raise TimeoutError(f"OWL RL closure exceeded {timeout}s")
        status, value = parent.recv()
    except EOFError:
        raise RuntimeError("OWL RL worker died without a result") from None
    finally:
        if proc.is_alive():
            proc.terminate()
        proc.join()
        parent.close()
    if status != "ok":
        raise RuntimeError(value)
    return value
