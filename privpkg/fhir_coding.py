"""The one writer and the one reader of the FHIR R5 CodeableConcept/Coding pattern.

Kept free of generator and configuration imports: the generator emits the pattern, and the configuration loader
(``config/background_facts.py``) and every report script read codes back through :func:`coding_code`.
"""
from __future__ import annotations

import hashlib

from rdflib import BNode, Graph, Literal, RDF, XSD

from privpkg.namespaces import FHIR


def _v(value: str, datatype=None) -> Literal:
    return Literal(value, datatype=datatype)


def fhir_coding(g: Graph, node, system: str, code: str, display: str | None = None) -> BNode:
    """Write ``node fhir:code [ fhir:coding ( [ fhir:system; fhir:code; fhir:display ] ) ]`` (FHIR RDF R5).

    The single writer of the CodeableConcept/Coding pattern. Primitives sit behind ``fhir:v`` and the repeating
    ``fhir:coding`` is an rdf:List, as in R5. Blank-node labels derive from the node IRI so a rerun serialises
    identically. Returns the CodeableConcept node. A repeat call for the same node, system and code is idempotent;
    one that gives a different display raises rather than adding a second display value.
    """
    tag = hashlib.sha1(f"{node}|{system}|{code}".encode()).hexdigest()[:16]
    cc, lst, coding = BNode(f"cc{tag}"), BNode(f"cl{tag}"), BNode(f"cd{tag}")
    shown = {str(v) for w in g.objects(coding, FHIR["display"]) for v in g.objects(w, FHIR["v"])}
    if shown and display not in shown:
        raise ValueError(f"{node}: {system}|{code} already has display {sorted(shown)}, not {display!r}")
    g.add((node, FHIR["code"], cc))
    g.add((cc, RDF.type, FHIR["CodeableConcept"]))
    g.add((cc, FHIR["coding"], lst))
    g.add((lst, RDF.first, coding))
    g.add((lst, RDF.rest, RDF.nil))
    g.add((coding, RDF.type, FHIR["Coding"]))
    for prop, val in (("system", _v(system, XSD.anyURI)), ("code", _v(code))) + (
            (("display", _v(display)),) if display else ()):
        wrapper = BNode(f"{prop[:2]}{tag}")
        g.add((coding, FHIR[prop], wrapper))
        g.add((wrapper, FHIR["v"], val))
    return cc


def coding_code(g: Graph, node, system: str | None = None) -> str | None:
    """The code of the first Coding under ``node fhir:code``, or None. The single reader of fhir_coding's pattern.

    With ``system`` the Coding must also carry that ``fhir:system`` (a code is only meaningful within its system)."""
    for cc in g.objects(node, FHIR["code"]):
        for lst in g.objects(cc, FHIR["coding"]):
            for coding in g.objects(lst, RDF.first):
                if system is not None and not any(
                        str(v) == system for w in g.objects(coding, FHIR["system"]) for v in g.objects(w, FHIR["v"])):
                    continue
                for wrapper in g.objects(coding, FHIR["code"]):
                    for v in g.objects(wrapper, FHIR["v"]):
                        return str(v)
    return None


def _closure(g: Graph, bnode: BNode) -> set:
    """``bnode`` and every blank node reachable from it."""
    seen, todo = set(), [bnode]
    while todo:
        b = todo.pop()
        if b not in seen:
            seen.add(b)
            todo += [o for o in g.objects(b, None) if isinstance(o, BNode)]
    return seen


def relabel_codings(g: Graph) -> None:
    """Rewrite every parsed ``fhir:code`` blank-node closure in ``g`` through :func:`fhir_coding`.

    A Turtle file's anonymous blank nodes get fresh random labels on every parse; routing them through the one
    writer gives them the deterministic labels of generated data. Single-coding concepts only; any other blank node
    left in ``g`` raises, since it would make the serialisation differ between runs."""
    def field(coding, prop):
        return next((str(v) for w in g.objects(coding, FHIR[prop]) for v in g.objects(w, FHIR["v"])), None)

    for node, cc in list(g.subject_objects(FHIR["code"])):
        if isinstance(node, BNode) or not isinstance(cc, BNode):   # a Coding's own fhir:code is a primitive
            continue
        cells = [c for lst in g.objects(cc, FHIR["coding"]) for c in g.objects(lst, RDF.first)]
        if len(cells) != 1:
            raise ValueError(f"{node}: expected exactly one Coding, found {len(cells)}")
        coding = cells[0]
        system, code, display = field(coding, "system"), field(coding, "code"), field(coding, "display")
        for b in _closure(g, cc):
            g.remove((b, None, None))
        g.remove((node, FHIR["code"], cc))
        fhir_coding(g, node, system, code, display)
    owned = {b for node, cc in g.subject_objects(FHIR["code"]) if not isinstance(node, BNode) and isinstance(cc, BNode)
             for b in _closure(g, cc)}
    stray = {t for t in g if any(isinstance(x, BNode) and x not in owned for x in t)}
    if stray:
        raise ValueError(f"{len(stray)} triples still carry blank nodes with random labels, e.g. {next(iter(stray))}")
