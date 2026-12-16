"""Standalone LLMP persona card: export from the private graph and SHACL check.

The card is a self-contained Turtle file (``persona_card.ttl``) that describes
one persona with LLM Persona Ontology (LLMP) terms only. It is extracted from the
private-truth graph (plus, from the observed graph, the persona's
``llmp:hasInterest`` items, where entertainment interests live, and its current
``llmp:hasCareerPosition`` role node): no ``synthpkg:``, ``dpv:`` or named-graph
IRI appears in it, and ``synthpkg:`` classes and relationship properties are
replaced by their nearest LLMP / BIO / FOAF / SCHEMA / REL super-term from the
bench ontology. The ``synthpkg:`` literal features (archetype, workMode,
heightCm, weightKg, bodyMassIndex) and the DPV sensitivity annotations are dropped from
the card by design.

``check_card`` validates a card against ``ontology/shapes-llmp-card.ttl`` only.
``ontology/shapes.ttl`` is deliberately not applied: its ``PersonaShape`` requires
``synthpkg:archetype`` and ``synthpkg:workMode``, which the card drops by design
(the card is pure LLMP).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path

from rdflib import Graph, RDF, RDFS, URIRef, XSD
from rdflib.namespace import FOAF, SKOS

from privpkg.namespaces import BIO, DATA, DATA_ROOT, DPV, GRAPH, LLMP, LLMPV, PRIVPKG, REL, SCHEMA

CARD_NAME = "persona_card.ttl"

_ROOT = Path(__file__).resolve().parents[1]
_ONTOLOGY = _ROOT / "ontology" / "synthpkg.ttl"
_CARD_SHAPES = _ROOT / "ontology" / "shapes-llmp-card.ttl"

_COPY_NS = tuple(str(n) for n in (LLMP, LLMPV, FOAF, REL, BIO, SCHEMA, SKOS, RDF, RDFS, XSD))
_FOLLOW_NS = tuple(str(n) for n in (LLMP, REL, BIO))
# Individual predicates followed outside _FOLLOW_NS (the portrait image node).
_FOLLOW_PREDS = (str(FOAF.img),)
_SUPER_TYPE_NS = tuple(str(n) for n in (LLMP, BIO, FOAF, SCHEMA))
# Vocabulary terms banned from the card. Data IRIs (personas, items) also live under the
# synthpkg namespace (DATA_ROOT) and are kept; named-graph IRIs are banned.
_BANNED_NS = tuple(str(n) for n in (PRIVPKG, DPV, GRAPH))
_PREFIXES = {
    "llmp": LLMP, "llmpv": LLMPV, "foaf": FOAF, "rel": REL, "bio": BIO,
    "schema": SCHEMA, "skos": SKOS, "xsd": XSD, "rdf": RDF, "rdfs": RDFS,
    "data": DATA,
}

_ontology_cache: Graph | None = None


def load_ontology() -> Graph:
    """The bench ontology, parsed once per process."""
    global _ontology_cache
    if _ontology_cache is None:
        g = Graph()
        g.parse(str(_ONTOLOGY), format="turtle")
        _ontology_cache = g
    return _ontology_cache


def _in(term, namespaces: tuple[str, ...]) -> bool:
    return isinstance(term, URIRef) and str(term).startswith(namespaces)


def _banned(term) -> bool:
    """True for a ``synthpkg:`` / ``dpv:`` vocabulary term or a named-graph IRI, not a data IRI."""
    return _in(term, _BANNED_NS) and not str(term).startswith(DATA_ROOT)


def _nearest_super(ontology: Graph, start: URIRef, link, wanted: tuple[str, ...],
                   prefer: tuple[str, ...] = ()) -> URIRef | None:
    """Breadth-first walk of ``link`` edges from ``start``; first ancestor in ``wanted``.

    Within one level, ancestors in ``prefer`` namespaces win, then IRI order.
    """
    seen = {start}
    level = [start]
    while level:
        nxt: list[URIRef] = []
        for node in level:
            for sup in ontology.objects(node, link):
                if isinstance(sup, URIRef) and sup not in seen:
                    seen.add(sup)
                    nxt.append(sup)
        hits = sorted((n for n in nxt if _in(n, wanted)),
                      key=lambda n: (not _in(n, prefer), str(n)))
        if hits:
            return hits[0]
        level = sorted(nxt, key=str)
    return None


#: LLMP roots a ``synthpkg:`` property may descend from to be lifted into the card.
_LLMP_ROOTS = (LLMP.hasRelationship, LLMP.hasPreference, LLMP.hasLifeEvent)
#: Period classes the card never carries (no phase node, no relationship-status node).
_PHASE_CLASSES = frozenset(PRIVPKG[c] for c in
                           ("LifePhase", "HousingPhase", "EducationPhase", "RelationshipStatus"))


def _relationship_parent(ontology: Graph, pred: URIRef) -> URIRef | None:
    """Nearest LLMP/REL super-property (REL preferred) of a ``synthpkg:`` property.

    None unless ``pred`` descends from one of ``_LLMP_ROOTS``; other ``synthpkg:``
    sub-properties (literal features such as height) must not leak into the card.
    """
    if not _in(pred, (str(PRIVPKG),)) or not any(_reaches(ontology, pred, r) for r in _LLMP_ROOTS):
        return None
    return _nearest_super(ontology, pred, RDFS.subPropertyOf,
                          (str(LLMP), str(REL)), prefer=(str(REL),))


def _reaches(ontology: Graph, pred: URIRef, target: URIRef) -> bool:
    return target in set(ontology.transitive_objects(pred, RDFS.subPropertyOf))


def extract_card(private: Graph, persona: URIRef, ontology: Graph,
                 observed: Graph | None = None) -> Graph:
    """Extract the LLMP-only card of ``persona`` from the private graph.

    ``observed`` (optional) contributes the persona's ``llmp:hasInterest`` items
    and ``llmp:hasCareerPosition`` role node, which the generator keeps in the
    observed graph.
    """
    follow_cache: dict[URIRef, bool] = {}

    def follows(pred: URIRef) -> bool:
        if pred not in follow_cache:
            follow_cache[pred] = (_in(pred, _FOLLOW_NS) or str(pred) in _FOLLOW_PREDS
                                  or _relationship_parent(ontology, pred) is not None)
        return follow_cache[pred]

    def card_type(t):
        if isinstance(t, URIRef) and t.startswith(str(PRIVPKG)):
            return _nearest_super(ontology, t, RDFS.subClassOf, _SUPER_TYPE_NS)
        return t

    def card_pred(p: URIRef):
        return _relationship_parent(ontology, p) or p

    out: set[tuple] = set()
    visited: set = set()

    def walk(starts, graphs):
        queue = deque(starts)
        while queue:
            node = queue.popleft()
            if node in visited:
                continue
            visited.add(node)
            triples = sorted(
                {(p, o) for g in graphs for p, o in g.predicate_objects(node)},
                key=lambda po: (po[0].n3(), po[1].n3()))
            types = {card_type(o) for p, o in triples if p == RDF.type}
            minimal = node != persona and FOAF.Person in types
            for p, o in triples:
                if p == RDF.type:
                    o2 = card_type(o)
                    if o2 is not None:
                        out.add((node, RDF.type, o2))
                    continue
                if minimal:
                    if p == FOAF.name:
                        out.add((node, p, o))
                    continue
                if follows(p):
                    if isinstance(o, URIRef) and any(
                            (o, RDF.type, c) in g for g in graphs for c in _PHASE_CLASSES):
                        continue
                    out.add((node, card_pred(p), o))
                    if isinstance(o, URIRef):
                        queue.append(o)
                elif _in(p, _COPY_NS):
                    out.add((node, p, o))

    # Observed-graph items first: the walk visits each node once, and these
    # nodes (also linked from the private graph) need both graphs.
    if observed is not None:
        for pred in (LLMP.hasInterest, LLMP.hasCareerPosition):
            items = sorted(set(observed.objects(persona, pred)), key=str)
            for item in items:
                out.add((persona, pred, item))
            walk(items, [observed, private])
    walk([persona], [private])

    # schema:image points at the portrait file by a relative IRI (resolved against the card's
    # own location, so it survives moving the dataset folder); the file name comes from the
    # linked image node's schema:contentUrl.
    for img in [o for s, p, o in out if s == persona and p == FOAF.img]:
        for _, _, name in [t for t in out if t[0] == img and t[1] == SCHEMA.contentUrl]:
            out.add((persona, SCHEMA.image, URIRef(str(name))))

    card = Graph(bind_namespaces="none")
    for prefix, ns in _PREFIXES.items():
        card.bind(prefix, ns)
    for s, p, o in sorted(out, key=lambda t: tuple(x.n3() for x in t)):
        if any(_banned(x) for x in (s, p, o)):
            continue
        card.add((s, p, o))
    return card


def write_card(p_dir: Path, private: Graph, persona: URIRef,
               observed: Graph | None = None) -> Path:
    """Write ``persona_card.ttl`` into ``p_dir`` (byte-stable across runs).

    Triples are inserted into a fresh graph in sorted order so Turtle output does
    not depend on store iteration order. Overwrites an existing card. The directory
    must already exist; the caller decides whether a card is wanted.
    """
    card = extract_card(private, persona, load_ontology(), observed=observed)
    path = Path(p_dir) / CARD_NAME
    from privpkg.turtle import serialize_turtle
    path.write_bytes(serialize_turtle(card).encode("utf-8"))
    return path


@dataclass(frozen=True)
class CardReport:
    conforms: bool
    text: str


def check_card(path: Path) -> CardReport:
    """Validate a card file against ``ontology/shapes-llmp-card.ttl`` (no inference).

    A card without an ``llmp:LLMPersona`` node (e.g. an empty file) fails.
    """
    from pyshacl import validate

    data = Graph()
    data.parse(str(path), format="turtle")
    # SHACL targets llmp:LLMPersona, so a card without one would conform vacuously.
    if next(data.subjects(RDF.type, LLMP.LLMPersona), None) is None:
        return CardReport(False, f"no llmp:LLMPersona node in {path} ({len(data)} triples): empty card")
    shapes = Graph()
    shapes.parse(str(_CARD_SHAPES), format="turtle")
    conforms, _, text = validate(data, shacl_graph=shapes, inference="none")
    return CardReport(bool(conforms), str(text))
