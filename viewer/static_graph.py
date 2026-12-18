"""Per-persona graph export for the static viewer: everything /focus and /path need, with classification precomputed.

The result is plain JSON-able data. ``viewer/static/static_graph.js`` walks it exactly like ``viewer.detail.DetailView``
does over rdflib, so no privpkg logic (labels, domains, source membership) is re-implemented in the browser.

Layout (SOURCES order = observed, private, background; ``s`` below is a source index; strings are interned):
  graph = {persona, sources, root, domains, classes, preds, predLocal, geoPred, nodes}
  nodes[i] = [iri, label, srcMask, personaId|null, nodeDomain, personaClassMask, classes, ll, out, inc]
    classes[s] = class local names; ll[s] = [latitude, longitude] of a GeoCoordinates node (None when absent)
    out[s]  = the node's outgoing items in rdflib order: [pred, other, domain] (relation) or [key, value] (property)
    inc[s]  = incoming relations [pred, other, domain] in rdflib order
"""
from __future__ import annotations

from rdflib import RDF, BNode, Literal, URIRef

from viewer.detail import SCHEMA
from viewer.graph import SOURCES, GraphStore, _local, is_attribute
from privpkg.namespaces import LLMP


class _Interner:
    def __init__(self) -> None:
        self.items: list[str] = []
        self._index: dict[str, int] = {}

    def __call__(self, value: str) -> int:
        i = self._index.get(value)
        if i is None:
            i = self._index[value] = len(self.items)
            self.items.append(value)
        return i


def export_graph(store: GraphStore, persona: str) -> dict:
    """The part of ``store`` reachable from ``persona`` (edges in both directions), ready for the browser."""
    root = store._iri(persona)
    graphs = [store.graphs[s] for s in SOURCES]
    prov = store.provenance
    domains, preds, classes = _Interner(), _Interner(), _Interner()
    pred_local: dict[int, str] = {}

    def pred(p: URIRef) -> int:
        i = preds(str(p))
        pred_local[i] = _local(str(p))
        return i

    records: dict[URIRef, dict] = {}
    todo = [root]
    while todo:
        node = todo.pop()
        if node in records:
            continue
        out, inc, cls, ll = [], [], [], []
        mask = pers_mask = 0
        for s, g in enumerate(graphs):
            items, back, names = [], [], set()
            for p, o in g.predicate_objects(node):
                if is_attribute(o):
                    items.append([_local(str(p)), str(o) if isinstance(o, Literal) else _local(str(o))])
                elif p != RDF.type:
                    items.append([pred(p), o, domains(prov.attribute(node, p))])
            for sub, p in g.subject_predicates(node):
                if sub == node or is_attribute(sub) or p == RDF.type:
                    continue
                back.append([pred(p), sub, domains(prov.attribute(sub, p))])
            for o in g.objects(node, RDF.type):
                if o == LLMP.LLMPersona:
                    pers_mask |= 1 << s
                else:
                    names.add(_local(str(o)))
            if (node, None, None) in g or (None, None, node) in g:
                mask |= 1 << s
            coords = [next(iter(g.objects(node, SCHEMA[k])), None) for k in ("latitude", "longitude")]
            ll.append([None if c is None else str(c) for c in coords] if any(c is not None for c in coords) else None)
            out.append(items)
            inc.append(back)
            cls.append(sorted(classes(n) for n in sorted(names)))
        records[node] = {"mask": mask, "pers": pers_mask, "cls": cls, "ll": ll, "out": out, "inc": inc}
        for edges in (*out, *inc):
            todo.extend(e[1] for e in edges if len(e) == 3)
    # Blank-node ids are random per parse: name them by discovery order so two exports are byte-identical.
    blank = {n: k for k, n in enumerate(n for n in records if isinstance(n, BNode))}
    name = lambda n: f"_:b{blank[n]}" if n in blank else str(n)  # noqa: E731
    ordered = sorted(records, key=lambda n: (n in blank, blank.get(n, 0), str(n)))
    index = {n: i for i, n in enumerate(ordered)}

    def edge(e: list) -> list:
        return [e[0], index[e[1]], e[2]]

    rows = []
    for node in ordered:
        r = records[node]
        pid = store.persona_of(node)
        rows.append([
            name(node), store._label(node) or _local(name(node)), r["mask"], pid,
            domains("core" if pid else prov.node_domain(node, "unknown")), r["pers"], r["cls"],
            r["ll"] if any(r["ll"]) else None,
            [[edge(e) if len(e) == 3 else e for e in items] for items in r["out"]],
            [[edge(e) for e in items] for items in r["inc"]],
        ])
    return {
        "persona": persona, "sources": list(SOURCES), "root": index[root],
        "domains": domains.items, "classes": classes.items,
        "preds": preds.items, "predLocal": [pred_local[i] for i in range(len(preds.items))],
        "geoPred": preds._index.get(str(SCHEMA.geo), -1), "nodes": rows,
    }
