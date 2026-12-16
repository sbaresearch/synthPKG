"""In-memory store over the three generated graphs, with persona-centred neighbourhood queries."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from rdflib import RDF, Graph, Literal, URIRef
from rdflib.term import Node

from privpkg.namespaces import LLMP, NAMED_GRAPHS, PRIVPKG, SCHEMA
from privpkg.provenance import ALL_LABELS, SIDECAR_NAME, Provenance

SOURCES: tuple[str, ...] = ("observed", "private", "background")
FILES: dict[str, str] = {
    "observed": "observed_pkg.ttl",
    "private": "private_truth.ttl",
    "background": "background_kg.ttl",
}
ANNOTATIONS_FILE = "dataset.nq"   # optional; only its benchmark_annotations graph is read (GET /exposure)
MAX_DEPTH = 3
DPV = "https://w3id.org/dpv#"   # DPV objects are attributes (props), never nodes
_FOAF_NAME = URIRef("http://xmlns.com/foaf/0.1/name")
_LLMP_FULL_NAME = LLMP.hasFullName
_SCHEMA_NAME = URIRef("https://schema.org/name")
_RDFS_LABEL = URIRef("http://www.w3.org/2000/01/rdf-schema#label")


_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}")


def iso_day(value) -> str | None:
    """The YYYY-MM-DD prefix of a date or dateTime literal; None for None or anything else (e.g. --08-19)."""
    text = None if value is None else str(value)
    if not text or not _ISO_DAY.match(text):
        return None
    try:
        date.fromisoformat(text[:10])
    except ValueError:   # e.g. 2024-02-30
        return None
    return text[:10]


def load_annotations(path: Path) -> Graph | None:
    """The benchmark_annotations named graph of ``path`` (N-Quads), or None when the file does not exist.

    dataset.nq is ~40 MB; only the lines ending in that graph's IRI are parsed, as N-Triples.
    """
    if not path.is_file():
        return None
    tail = f"<{NAMED_GRAPHS['benchmark_annotations']}> ."
    with open(path, encoding="utf-8") as fh:
        lines = [line.rstrip()[: -len(tail)] + "." for line in fh if line.rstrip().endswith(tail)]
    g = Graph()
    g.parse(data="\n".join(lines), format="nt")
    return g


class UnknownPersona(KeyError):
    """Raised when a requested persona id is not in any loaded graph."""


def _local(iri: str) -> str:
    return iri.rstrip("/#").rsplit("/", 1)[-1].rsplit("#", 1)[-1]


def is_attribute(o: Node) -> bool:
    """True for literals and DPV IRIs: both are shown as properties, not as nodes."""
    return isinstance(o, Literal) or str(o).startswith(DPV)


@dataclass(frozen=True)
class StorePaths:
    """Where each input lives. ``None`` marks an optional file as absent; a given path must exist."""
    observed: Path
    private: Path
    background: Path | None = None
    sidecar: Path | None = None
    annotations: Path | None = None
    portrait_root: Path | None = None   # base holding <pid>/persona_portrait.*
    portrait_dir: Path | None = None    # collection layout: the persona's own folder (overrides portrait_root/<pid>)
    persona_alias: tuple[str, str] | None = None   # collection layout: (IRI local name persona_NNN, id it goes by)



def group_facts(graph: Graph, subject: Node | None = None) -> tuple[str | None, str | None]:
    """``(country, archetype)`` of ``subject`` (None: anything in the graph) as stated in ``graph``.

    Country is llmp:hasNationality (country_XX) else schema:addressCountry on the subject or one hop away
    (its address node); archetype is synthpkg:archetype with "_" shown as a space."""
    country = None
    nat = next(iter(graph.objects(subject, LLMP.hasNationality)), None)
    m = re.search(r"country_([A-Za-z]{2})$", str(nat)) if nat is not None else None
    if m:
        country = m[1]
    if country is None:
        near = [subject] + [o for o in graph.objects(subject, None) if not isinstance(o, Literal)] if subject is not None else [None]
        country = next((str(o) for s in near for o in graph.objects(s, SCHEMA.addressCountry) if isinstance(o, Literal)), None)
    arch = next(iter(graph.objects(subject, PRIVPKG.archetype)), None)
    return (country.upper() if country else None), (str(arch).replace("_", " ") if arch is not None else None)


class GraphStore:
    def __init__(self, out_dir: Path) -> None:
        out_dir = Path(out_dir)
        sidecar, nquads = out_dir / SIDECAR_NAME, out_dir / ANNOTATIONS_FILE
        self._init(StorePaths(
            observed=out_dir / FILES["observed"], private=out_dir / FILES["private"],
            background=out_dir / FILES["background"],
            sidecar=sidecar if sidecar.is_file() else None,
            annotations=nquads if nquads.is_file() else None,
            portrait_root=out_dir))

    @classmethod
    def from_paths(cls, paths: StorePaths) -> "GraphStore":
        store = cls.__new__(cls)
        store._init(paths)
        return store

    def _init(self, paths: StorePaths) -> None:
        self.paths = paths
        self.out_dir: Path | None = paths.portrait_root
        self.graphs: dict[str, Graph] = {}
        self.provenance = Provenance(None)
        self.annotations: Graph | None = None
        self.warnings: list[str] = []
        self._iri_by_id: dict[str, URIRef] = {}
        self.cache: dict[tuple, object] = {}
        self.load()

    # ---- loading -------------------------------------------------------
    def load(self) -> None:
        warnings: list[str] = []
        graphs: dict[str, Graph] = {}
        for source in SOURCES:
            path = getattr(self.paths, source)
            g = Graph()
            if path is None:
                warnings.append(f"no {source} graph")
            else:
                if not path.is_file():
                    raise FileNotFoundError(f"viewer: missing input file {path}")
                try:
                    g.parse(path, format="turtle")
                except Exception as exc:  # rdflib raises many parser types
                    raise ValueError(f"viewer: cannot parse {path}: {exc}") from exc
            graphs[source] = g
        sidecar = self.paths.sidecar
        try:
            provenance = Provenance(None) if sidecar is None else Provenance.load(sidecar)
        except Exception as exc:
            raise ValueError(f"viewer: cannot parse {sidecar}: {exc}") from exc
        if sidecar is None:
            warnings.append("no source projection")
        nquads = self.paths.annotations
        try:
            annotations = None if nquads is None else load_annotations(nquads)
        except Exception as exc:
            raise ValueError(f"viewer: cannot parse {nquads}: {exc}") from exc
        if nquads is None:
            warnings.append("no annotations")
        self.graphs = graphs
        self.provenance = provenance
        self.annotations = annotations
        self.warnings = warnings
        iris = {s for g in graphs.values() for s in g.subjects(RDF.type, LLMP.LLMPersona)}
        self._iri_by_id = {_local(str(i)): i for i in sorted(iris, key=str)}
        if self.paths.persona_alias is not None:   # every group names its persona persona_001: expose it by group
            local, alias = self.paths.persona_alias
            if local in self._iri_by_id:
                self._iri_by_id = {alias: self._iri_by_id[local]}
        self.cache = {}

    def _iri(self, persona_id: str) -> URIRef:
        try:
            return self._iri_by_id[persona_id]
        except KeyError:
            raise UnknownPersona(persona_id) from None

    def persona_of(self, node: Node) -> str | None:
        """Persona id when ``node`` is a persona IRI, else None."""
        for pid, iri in self._iri_by_id.items():
            if iri == node:
                return pid
        return None

    def source_of(self, node: Node, sources: list[str]) -> str | None:
        """First of ``sources`` whose graph has ``node`` as a subject (observed before private), else None."""
        return next((src for src in sources if (node, None, None) in self.graphs[src]), None)

    def _label(self, node: Node) -> str | None:
        for g in self.graphs.values():
            for pred in (_LLMP_FULL_NAME, _FOAF_NAME, _SCHEMA_NAME, _RDFS_LABEL):
                value = g.value(node, pred)
                if value is not None:
                    return str(value)
        return None

    def _type_of(self, node: Node, graphs: dict[str, Graph]) -> str | None:
        """Persona if present; else the alphabetically first class local name (deterministic)."""
        classes: set[str] = set()
        for g in graphs.values():
            for cls in g.objects(node, RDF.type):
                if cls == LLMP.LLMPersona:
                    return "Persona"
                classes.add(_local(str(cls)))
        return min(classes) if classes else None

    # ---- traversal -----------------------------------------------------
    @staticmethod
    def _reach(graphs: dict[str, Graph], start: Node, depth: int) -> list[tuple[str, Node, Node, Node]]:
        """Outgoing BFS from ``start`` up to ``depth`` hops over the UNION of ``graphs``.

        Returns ``(source, s, p, o)`` tuples. Walking the union matters: a background
        fact about a contact is only reachable through the observed edge to that contact.
        Literals are collected, not expanded.
        """
        seen = {start}
        frontier = [start]
        out: list[tuple[str, Node, Node, Node]] = []
        for _ in range(depth):
            nxt = []
            for s in frontier:
                for src, g in graphs.items():
                    for p, o in g.predicate_objects(s):
                        out.append((src, s, p, o))
                        if not is_attribute(o) and o not in seen:
                            seen.add(o)
                            nxt.append(o)
            frontier = nxt
        return out

    def _reach_tagged(self, iri: URIRef, sources: list[str], depth: int) -> list[tuple[str, Node, Node, Node]]:
        """Like ``_reach`` over the union of ``sources``, but never expands other personas.

        The edge INTO another persona is recorded; that persona's own triples are not.
        """
        others = {i for i in self._iri_by_id.values() if i != iri}
        seen = {iri}
        frontier = [iri]
        out: list[tuple[str, Node, Node, Node]] = []
        for _ in range(depth):
            nxt = []
            for s in frontier:
                for src in sources:
                    for p, o in self.graphs[src].predicate_objects(s):
                        out.append((src, s, p, o))
                        if not is_attribute(o) and o not in seen and o not in others:
                            seen.add(o)
                            nxt.append(o)
            frontier = nxt
        return out

    # ---- public API ----------------------------------------------------
    def _group(self, iri: URIRef) -> tuple[str | None, str | None]:
        """Country and archetype of a persona from whichever loaded graph states them."""
        country = archetype = None
        for g in self.graphs.values():
            c, a = group_facts(g, iri)
            country, archetype = country or c, archetype or a
        return country, archetype

    def personas(self) -> list[dict]:
        out = []
        for pid, iri in self._iri_by_id.items():
            counts = {src: 0 for src in self.graphs}
            for src, *_ in self._reach_tagged(iri, list(self.graphs), MAX_DEPTH):
                counts[src] += 1
            country, archetype = self._group(iri)
            out.append({"id": pid, "iri": str(iri), "label": self._label(iri) or pid, "counts": counts,
                        "country": country, "archetype": archetype})
        return out

    def neighbourhood(self, personas: list[str], sources: list[str],
                      domains: list[str] | None, depth: int) -> dict:
        if not 1 <= depth <= MAX_DEPTH:
            raise ValueError(f"depth must be between 1 and {MAX_DEPTH}")
        wanted = set(domains) if domains is not None else None
        nodes: dict[str, dict] = {}
        links: dict[tuple[str, str, str], dict] = {}
        selected_graphs = {src: self.graphs[src] for src in sources}

        def node_for(n: Node, pid: str, src: str | None, domain: str) -> dict:
            key = str(n)
            rec = nodes.get(key)
            if rec is None:
                rec = nodes[key] = {
                    "id": key, "label": self._label(n) or _local(key), "type": self._type_of(n, selected_graphs),
                    "domain": self.provenance.node_domain(n, domain), "source": [], "personas": [], "props": {},
                }
            if src is not None and src not in rec["source"]:
                rec["source"].append(src)
            if pid not in rec["personas"]:
                rec["personas"].append(pid)
            return rec

        for pid in personas:
            iri = self._iri(pid)
            # The selected persona is always a node, even with zero triples in the chosen sources.
            node_for(iri, pid, None, "core")["domain"] = "core"
            for src, s, p, o in self._reach(selected_graphs, iri, depth):
                dom = self.provenance.attribute(s, p)
                sn = node_for(s, pid, src, dom)
                if is_attribute(o):
                    sn["props"].setdefault(_local(str(p)), str(o) if isinstance(o, Literal) else _local(str(o)))
                    continue
                if p == RDF.type:
                    sn["type"] = sn["type"] or _local(str(o))
                    if str(o) == str(LLMP.LLMPersona):
                        sn["type"] = "Persona"
                    continue
                if wanted is not None and dom not in wanted:
                    continue
                node_for(o, pid, src, dom)
                key = (str(s), str(p), str(o))
                link = links.get(key)
                if link is None:
                    links[key] = {"source": str(s), "target": str(o), "predicate": _local(str(p)),
                                  "domain": dom, "source_graph": [src]}
                elif src not in link["source_graph"]:
                    link["source_graph"].append(src)

        # Keep only what is still connected to a selected persona after filtering.
        selected = {str(self._iri(pid)) for pid in personas}
        adjacency: dict[str, set[str]] = {}
        for l in links.values():
            adjacency.setdefault(l["source"], set()).add(l["target"])
            adjacency.setdefault(l["target"], set()).add(l["source"])
        reachable = set(selected)
        frontier = list(selected)
        while frontier:
            n = frontier.pop()
            for m in adjacency.get(n, ()):
                if m not in reachable:
                    reachable.add(m)
                    frontier.append(m)
        kept_nodes = [n for n in nodes.values() if n["id"] in reachable]
        kept_links = [l for l in links.values() if l["source"] in reachable and l["target"] in reachable]
        return {"nodes": kept_nodes, "links": kept_links}

    def stats(self, personas: list[str], depth: int) -> dict:
        if not 1 <= depth <= MAX_DEPTH:
            raise ValueError(f"depth must be between 1 and {MAX_DEPTH}")
        labels = list(ALL_LABELS)
        result: dict[str, dict] = {}
        for pid in personas:
            iri = self._iri(pid)
            per_source = {src: {d: 0 for d in labels} for src in self.graphs}
            for src, s, p, o in self._reach_tagged(iri, list(self.graphs), depth):
                per_source[src][self.provenance.attribute(s, p)] += 1
            result[pid] = per_source
        return {"domains": labels, "personas": result}

    # ---- persona subgraph (cached until load) ---------------------------
    def persona_subjects(self, pid: str) -> frozenset[URIRef]:
        """The persona IRI plus every IRI subject starting with ``<persona IRI>_``."""
        key = ("subjects", pid)
        if key not in self.cache:
            iri = self._iri(pid)
            prefix = str(iri) + "_"
            found = {iri}
            for g in self.graphs.values():
                found.update(s for s in g.subjects(unique=True) if isinstance(s, URIRef) and str(s).startswith(prefix))
            self.cache[key] = frozenset(found)
        return self.cache[key]

    def persona_triples(self, pid: str, sources: list[str]) -> Iterator[tuple[str, Node, Node, Node]]:
        for src in sources:
            g = self.graphs[src]
            for s in self.persona_subjects(pid):
                for p, o in g.predicate_objects(s):
                    yield src, s, p, o

    def persona_graph(self, pid: str, sources: list[str]) -> Graph:
        g = Graph()
        for _, s, p, o in self.persona_triples(pid, sources):
            g.add((s, p, o))
        return g

    def persona_domain_counts(self, pid: str) -> dict[str, int]:
        """Triples of the persona subgraph (all sources) per Provenance.attribute label."""
        key = ("domains", pid)
        if key not in self.cache:
            self.cache[key] = dict(Counter(self.provenance.attribute(s, p)
                                           for _, s, p, _ in self.persona_triples(pid, list(self.graphs))))
        return self.cache[key]
