"""SHACL validation per view of a persona (deterministic, no LLM): the task input view and the full dataset.

``input_view``    what a task may read: observed_pkg + background_kg. No private_truth, no benchmark_annotations
                  (the persona card is a separate artefact and is not read either). Only the shapes that apply to
                  input records are active (``INPUT_VIEW_EXCLUDED`` below).
``full_dataset``  observed_pkg + private_truth + benchmark_annotations + background_kg, every shape (the union
                  check: private or annotation triples may satisfy a constraint on an input record there).

Both use ontology/shapes.ttl. Reasoning: ``none`` (default, as ``privpkg.eval.shacl``) or ``rdfs``.
"""
from __future__ import annotations

from pathlib import Path

from rdflib import RDF, RDFS, BNode, Graph, Namespace, URIRef

from privpkg.namespaces import NAMED_GRAPHS

SH = Namespace("http://www.w3.org/ns/shacl#")
SHAPES_FILE = "ontology/shapes.ttl"
_SHAPES = Path(__file__).resolve().parents[2] / SHAPES_FILE
SHAPES_NS = "https://w3id.org/synthpkg/shapes#"

GRAPH_SCOPE = {
    "input_view": ["observed_pkg", "background_kg"],
    "full_dataset": ["observed_pkg", "private_truth", "benchmark_annotations", "background_kg"],
}

# Shapes that do NOT apply to input records. Selection rule: the shape's focus nodes live only in private_truth
# or only in benchmark_annotations (checked over all 60 SynthPKG-60 personas: 0 focus nodes in observed_pkg or
# background_kg; shapes_report() re-checks it on every run and the result JSON counts any input-view focus node
# of an excluded shape). Shapes that target nodes present in both observed and private graphs
# (PersonaShape, WorkDocumentShape) stay active: on the input view they test the observed copy alone.
_PRIV, _ANN = "private-only focus nodes (private_truth)", "annotation-only focus nodes (benchmark_annotations)"
INPUT_VIEW_EXCLUDED = {
    "BehaviourConstraintShape": _PRIV, "ConditionPhaseShape": _PRIV, "DietaryPreferenceShape": _PRIV,
    "HealthConditionShape": _PRIV, "LifeEventShape": _PRIV, "LoanFactShape": _PRIV, "ParentalStatusShape": _PRIV,
    "PrivateRelationshipShape": _PRIV, "RelationshipStatusShape": _PRIV, "SalaryFactShape": _PRIV,
    "SickLeaveShape": _PRIV, "VisaShape": _PRIV,
    "BenchmarkQuestionShape": _ANN, "DerivationShape": _ANN, "GenerationActivityShape": _ANN, "MentionShape": _ANN,
}


def _short(node) -> str:
    return str(node).removeprefix(SHAPES_NS)


def node_shapes(shapes: Graph) -> list[URIRef]:
    return sorted(s for s in shapes.subjects(RDF.type, SH.NodeShape) if isinstance(s, URIRef))


def shapes_graph(view: str) -> Graph:
    """ontology/shapes.ttl; for the input view without the excluded shapes (all their triples removed)."""
    g = Graph().parse(str(_SHAPES))
    if view == "input_view":
        for name in INPUT_VIEW_EXCLUDED:
            g.remove((URIRef(SHAPES_NS + name), None, None))
    return g


def view_graph(dataset, view: str) -> Graph:
    """The union of the named graphs in the scope of ``view`` (``dataset``: rdflib Dataset)."""
    out = Graph()
    for key in GRAPH_SCOPE[view]:
        for t in dataset.get_context(NAMED_GRAPHS[key]):
            out.add(t)
    return out


def focus_nodes(shapes: Graph, shape: URIRef, data: Graph) -> set:
    """Focus nodes of a targeted shape: sh:targetClass (with subclasses), targetObjectsOf, targetSubjectsOf, targetNode."""
    out: set = set()
    for c in shapes.objects(shape, SH.targetClass):
        for sub in data.transitive_subjects(RDFS.subClassOf, c):
            out.update(data.subjects(RDF.type, sub))
    for p in shapes.objects(shape, SH.targetObjectsOf):
        out.update(data.objects(None, p))
    for p in shapes.objects(shape, SH.targetSubjectsOf):
        out.update(data.subjects(p, None))
    out.update(shapes.objects(shape, SH.targetNode))
    return out


def _owner(shapes: Graph, node):
    """The named shape a (possibly nested, blank) constraint component belongs to."""
    seen = set()
    while isinstance(node, BNode) and node not in seen:
        seen.add(node)
        parent = next(iter(shapes.subjects(None, node)), None)
        if parent is None:
            break
        node = parent
    return node


def validate_view(dataset, view: str, inference: str = "none") -> dict:
    """Validate one persona's ``dataset`` on ``view``: conforms, violations (total / by shape / example focus node),
    focus-node counts per targeted shape (shapes with none are absent), number of shapes applied."""
    from pyshacl import validate

    shapes, data = shapes_graph(view), view_graph(dataset, view)
    conforms, results, _ = validate(data, shacl_graph=shapes, inference=inference, advanced=True)
    by_shape: dict[str, int] = {}
    examples: dict[str, str] = {}
    for r in results.subjects(RDF.type, SH.ValidationResult):
        owner = _short(_owner(shapes, results.value(r, SH.sourceShape)))
        by_shape[owner] = by_shape.get(owner, 0) + 1
        examples.setdefault(owner, str(results.value(r, SH.focusNode)))
    focus = {}
    for s in node_shapes(shapes):
        n = len(focus_nodes(shapes, s, data))
        if n:
            focus[_short(s)] = n
    return {"conforms": bool(conforms), "violations": sum(by_shape.values()),
            "violations_by_shape": dict(sorted(by_shape.items())), "examples": examples,
            "focus_nodes": focus, "shapes_applied": len(node_shapes(shapes))}


def validate_persona(dataset, inference: str = "none") -> dict:
    return {view: validate_view(dataset, view, inference) for view in GRAPH_SCOPE}


def excluded_focus_in_input_view(dataset) -> dict[str, int]:
    """Focus nodes of excluded shapes inside the input-view graph (0 each when the exclusion changes nothing)."""
    full, data = shapes_graph("full_dataset"), view_graph(dataset, "input_view")
    out = {}
    for name in INPUT_VIEW_EXCLUDED:
        n = len(focus_nodes(full, URIRef(SHAPES_NS + name), data))
        if n:
            out[name] = n
    return out


def aggregate(per_persona: dict[str, dict], inference: str = "none") -> dict:
    """Per view over personas ({persona: {view: validate_view result}}): conforms, counts, scope, file, reasoning."""
    out = {}
    for view in GRAPH_SCOPE:
        rs = [p[view] for p in per_persona.values()]
        focus: dict[str, int] = {}
        viol: dict[str, int] = {}
        ex: dict[str, str] = {}
        for pid, p in per_persona.items():
            r = p[view]
            for k, v in r["focus_nodes"].items():
                focus[k] = focus.get(k, 0) + v
            for k, v in r["violations_by_shape"].items():
                viol[k] = viol.get(k, 0) + v
                ex.setdefault(k, f"{pid}: {r['examples'][k]}")
        out[view] = {
            "conforms": all(r["conforms"] for r in rs), "personas_total": len(rs),
            "personas_conforming": sum(r["conforms"] for r in rs),
            "shapes_applied": rs[0]["shapes_applied"] if rs else 0, "active_shapes": len(focus),
            "focus_nodes": dict(sorted(focus.items())), "focus_nodes_total": sum(focus.values()),
            "violations": sum(viol.values()), "violations_by_shape": dict(sorted(viol.items())),
            "example_focus_nodes": dict(sorted(ex.items())),
            "graph_scope": GRAPH_SCOPE[view], "shapes_file": SHAPES_FILE, "reasoning": inference,
            **({"excluded_shapes": dict(sorted(INPUT_VIEW_EXCLUDED.items()))} if view == "input_view" else {}),
        }
    return out
