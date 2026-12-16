"""Generator-derived projection attribution, persisted as source_projection.ttl.

The merge loop in privpkg.projections.run_projections calls record() once per
projection; consumers use Provenance.attribute() instead of any hand-written
predicate table.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from rdflib import BNode, Graph, Literal, URIRef, XSD

from privpkg.namespaces import PRIVPKG

DOMAINS: tuple[str, ...] = (
    "health", "contacts", "calendar", "work", "finance",
    "sensors", "travel", "commute", "communication", "lifestyle",
    "network",  # cross-persona social-graph step, not a projection
)
EXTRA_LABELS: tuple[str, ...] = ("core", "cross_domain", "unknown")
ALL_LABELS: tuple[str, ...] = DOMAINS + EXTRA_LABELS
SIDECAR_NAME = "source_projection.ttl"
SOURCE_PROJECTION: URIRef = PRIVPKG["sourceProjection"]
EMITTED_BY: URIRef = PRIVPKG["emittedBy"]


def _lit(name: str) -> Literal:
    return Literal(name, datatype=XSD.string)


def record(prov: Graph, name: str, *graphs: Graph) -> None:
    """Tag every IRI subject and every predicate of *graphs* with projection *name*."""
    lit = _lit(name)
    for g in graphs:
        for s, p, _ in g:
            if not isinstance(s, BNode):
                prov.add((s, SOURCE_PROJECTION, lit))
            prov.add((p, EMITTED_BY, lit))


class Provenance:
    """Index over a source_projection graph implementing the attribution rule."""

    def __init__(self, g: Graph | None) -> None:
        self.available = g is not None
        self._by_subject: dict[str, set[str]] = defaultdict(set)
        self._by_predicate: dict[str, set[str]] = defaultdict(set)
        if g is not None:
            for s, o in g.subject_objects(SOURCE_PROJECTION):
                self._by_subject[str(s)].add(str(o))
            for p, o in g.subject_objects(EMITTED_BY):
                self._by_predicate[str(p)].add(str(o))

    @classmethod
    def load(cls, path: Path) -> "Provenance":
        path = Path(path)
        if not path.is_file():
            return cls(None)
        g = Graph()
        g.parse(path, format="turtle")
        return cls(g)

    def attribute(self, s, p) -> str:
        by_p = self._by_predicate.get(str(p), set())
        if len(by_p) == 1:
            return next(iter(by_p))
        by_s = self._by_subject.get(str(s), set())
        if len(by_s) == 1:
            return next(iter(by_s))
        if by_p or by_s:
            return "cross_domain"
        return "unknown"

    def node_domain(self, node, fallback: str) -> str:
        """Domain of a node by its own projection; *fallback* unless exactly one."""
        by_s = self._by_subject.get(str(node), set())
        if len(by_s) == 1:
            return next(iter(by_s))
        return fallback
