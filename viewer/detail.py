"""Direct relations of one node, paged for focus mode (GET /focus)."""
from __future__ import annotations

from rdflib import RDF, Graph, Literal, Namespace, URIRef
from rdflib.term import Node

from viewer.graph import GraphStore, _local, is_attribute

FOCUS_LIMIT = 50
MAX_FOCUS_LIMIT = 200
PATH_MAX_DEPTH = 6
SCHEMA = Namespace("https://schema.org/")


class DetailView:
    def __init__(self, store: GraphStore) -> None:
        self.store = store

    def _graphs(self, sources: list[str]) -> dict[str, Graph]:
        return {s: self.store.graphs[s] for s in sources}

    def _relations(self, node: Node, graphs: dict[str, Graph], wanted: set[str] | None):
        """Object relations of ``node`` (both directions) after the domain filter, plus its literal props.

        Returns (rels, props) where rels maps (predicate_iri, other_iri, incoming) ->
        {"p": URIRef, "o": the other node, "incoming": bool, "domain": str, "sources": [..]}
        in first-seen order. An incoming relation is a triple (o, p, node).
        """
        rels: dict[tuple[str, str], dict] = {}
        props: dict[str, str] = {}
        for src, g in graphs.items():
            for p, o in g.predicate_objects(node):
                if is_attribute(o):
                    props.setdefault(_local(str(p)), str(o) if isinstance(o, Literal) else _local(str(o)))
                    continue
                if p == RDF.type:
                    continue
                if p == SCHEMA.geo and self._inline_coordinates(o, graphs, props):
                    continue
                dom = self.store.provenance.attribute(node, p)
                if wanted is not None and dom not in wanted:
                    continue
                self._add(rels, p, o, False, dom, src)
            for s, p in g.subject_predicates(node):
                if s == node or is_attribute(s) or p == RDF.type:
                    continue   # a self-loop is already listed as outgoing
                dom = self.store.provenance.attribute(s, p)
                if wanted is not None and dom not in wanted:
                    continue
                self._add(rels, p, s, True, dom, src)
        return rels, props

    @staticmethod
    def _add(rels: dict, p: Node, other: Node, incoming: bool, dom: str, src: str) -> None:
        rec = rels.get((str(p), str(other), incoming))
        if rec is None:
            rec = rels[(str(p), str(other), incoming)] = {
                "p": p, "o": other, "incoming": incoming, "domain": dom, "sources": []}
        if src not in rec["sources"]:
            rec["sources"].append(src)

    @staticmethod
    def _inline_coordinates(geo: Node, graphs: dict[str, Graph], props: dict[str, str]) -> bool:
        """Fold a schema:geo GeoCoordinates node into the place's props (latitude, longitude); True if it had both."""
        found: dict[str, str] = {}
        for g in graphs.values():
            for key in ("latitude", "longitude"):
                for o in g.objects(geo, SCHEMA[key]):
                    found.setdefault(key, str(o))
        if len(found) < 2:
            return False
        props.update(found)
        return True

    def _sources_of(self, node: Node, graphs: dict[str, Graph]) -> list[str]:
        return [s for s, g in graphs.items() if (node, None, None) in g or (None, None, node) in g]

    def _node_record(self, node: Node, graphs: dict[str, Graph], domain: str, wanted: set[str] | None,
                     relations: tuple[dict, dict] | None = None) -> dict:
        rels, props = relations or self._relations(node, graphs, wanted)
        return {
            "id": str(node), "kind": "node",
            "label": self.store._label(node) or _local(str(node)),
            "type": self.store._type_of(node, graphs),
            "domain": domain, "source": self._sources_of(node, graphs),
            "props": props, "degree": len(rels),
        }

    @staticmethod
    def _link(parent: str, rel: dict) -> dict:
        ends = (str(rel["o"]), parent) if rel["incoming"] else (parent, str(rel["o"]))
        return {"source": ends[0], "target": ends[1], "predicate": _local(str(rel["p"])),
                "domain": rel["domain"], "source_graph": list(rel["sources"]), "count": 1}

    def focus(self, node_id: str, sources: list[str], domain: str | None,
              offset: int = 0, limit: int = FOCUS_LIMIT) -> dict:
        """One page of a node's direct relations (outgoing and incoming), ordered by (predicate, object label, object id)."""
        limit = max(1, min(limit, MAX_FOCUS_LIMIT))
        graphs = self._graphs(sources)
        wanted = {domain} if domain is not None else None
        node = URIRef(node_id)
        rels, props = self._relations(node, graphs, wanted)
        ordered = sorted(rels.values(), key=lambda r: (
            _local(str(r["p"])), self.store._label(r["o"]) or _local(str(r["o"])), str(r["o"])))
        page = ordered[offset:offset + limit]
        pid = self.store.persona_of(node)
        head_domain = "core" if pid else self.store.provenance.node_domain(node, "unknown")
        head = self._node_record(node, graphs, head_domain, wanted, (rels, props))
        if pid:
            head.update({"type": "Persona", "persona": pid})
        return {
            "node": head,
            "nodes": [self._node_record(r["o"], graphs, r["domain"], wanted) for r in page],
            "links": [self._link(node_id, r) for r in page],
            "total": len(ordered), "offset": offset, "limit": limit,
        }

    def path_to(self, pid: str, iri: str, sources: list[str], max_depth: int = PATH_MAX_DEPTH) -> dict | None:
        """Shortest chain persona -> ... -> ``iri`` over the relations ``focus`` walks (edge direction ignored).

        Breadth-first, neighbours in sorted IRI order so ties resolve the same way every time. Returns
        ``{"nodes": [...], "links": [...]}`` ordered from the persona, or None when nothing is found within ``max_depth``.
        """
        graphs = self._graphs(sources)
        start, goal = self.store._iri(pid), URIRef(iri)
        # node -> (previous node, the relation that reached it, seen from the previous node)
        prev: dict[Node, tuple[Node, dict] | None] = {start: None}
        frontier = [start]
        for _ in range(max_depth):
            if goal in prev:
                break
            nxt: list[Node] = []
            for node in frontier:
                rels, _props = self._relations(node, graphs, None)
                for rel in sorted(rels.values(), key=lambda r: str(r["o"])):
                    if rel["o"] not in prev:
                        prev[rel["o"]] = (node, rel)
                        nxt.append(rel["o"])
            frontier = nxt
        if goal not in prev:
            return None
        chain: list[tuple[Node, dict | None]] = []
        cur: Node = goal
        while True:
            step = prev[cur]
            chain.append((cur, step[1] if step else None))
            if step is None:
                break
            cur = step[0]
        chain.reverse()
        nodes, links = [], []
        for i, (node, rel) in enumerate(chain):
            if rel is None:
                rec = self._node_record(node, graphs, "core", None)
                rec.update({"type": "Persona", "persona": pid})
            else:
                rec = self._node_record(node, graphs, rel["domain"], None)
                links.append(self._link(str(chain[i - 1][0]), rel))
            nodes.append(rec)
        return {"nodes": nodes, "links": links}


def path_to(store: GraphStore, pid: str, iri: str, sources: list[str] | None = None,
            max_depth: int = PATH_MAX_DEPTH) -> dict | None:
    """Module-level form of ``DetailView.path_to`` (sources default to every loaded graph)."""
    return DetailView(store).path_to(pid, iri, sources or list(store.graphs), max_depth)
