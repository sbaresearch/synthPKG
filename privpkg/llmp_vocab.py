"""Lookup of LLM Persona Ontology (LLMP) SKOS concepts by label.

Parses the vendored SKOS files in ``ontology/external/llmp/`` once and resolves
``(scheme local name, label)`` to the ``llmpv:`` concept IRI.

Scheme names are the upstream ``llmpv:`` ConceptScheme local names (for example
``GenderScheme``, ``BigFiveTraitScheme``, ``AgentTypeScheme``); no aliases are
needed. Upstream concept local names are lower camelCase (``naturalPerson``)
and Big Five prefLabels are the lower-case trait names (``openness``,
``conscientiousness``, ``extraversion``, ``agreeableness``, ``neuroticism``).

A label matches case-insensitively against any ``skos:prefLabel``,
``skos:altLabel`` (any language) or the IRI local name. Underscores, hyphens
and spaces are ignored, so ``risk_averse``, ``risk-averse`` and ``RiskAverse``
resolve to the same concept.
"""
from functools import lru_cache
from pathlib import Path

from rdflib import Graph, URIRef
from rdflib.namespace import SKOS

from privpkg.namespaces import LLMPV

LLMP_DIR = Path(__file__).resolve().parents[1] / "ontology" / "external" / "llmp"


def _norm(text: str) -> str:
    return "".join(c for c in text.lower() if c not in "_- \t")


@lru_cache(maxsize=1)
def _index() -> dict[str, dict[str, URIRef]]:
    """scheme local name -> {normalised label -> concept IRI}."""
    if not LLMP_DIR.is_dir():
        raise FileNotFoundError(f"LLMP vocabulary directory not found: {LLMP_DIR}")
    files = sorted(LLMP_DIR.glob("*skos*.ttl"))
    if not files:
        raise FileNotFoundError(f"No LLMP SKOS files in {LLMP_DIR}")
    g = Graph()
    for f in files:
        g.parse(f, format="turtle")
    index: dict[str, dict[str, URIRef]] = {}
    for concept_iri, scheme in g.subject_objects(SKOS.inScheme):
        if not str(scheme).startswith(str(LLMPV)):
            continue
        keys = index.setdefault(str(scheme)[len(str(LLMPV)):], {})
        names = [str(concept_iri)[len(str(LLMPV)):]]
        for pred in (SKOS.prefLabel, SKOS.altLabel):
            names += [str(o) for o in g.objects(concept_iri, pred)]
        for name in names:
            keys[_norm(name)] = concept_iri
    return index


def concept(scheme: str, label: str) -> URIRef:
    """Return the concept IRI for ``label`` in ``scheme``; KeyError if unknown."""
    index = _index()
    if scheme not in index:
        raise KeyError(f"Unknown LLMP scheme {scheme!r}")
    try:
        return index[scheme][_norm(label)]
    except KeyError:
        raise KeyError(f"Unknown label {label!r} in LLMP scheme {scheme!r}") from None


def labels(scheme: str) -> tuple[str, ...]:
    """Concept local names of ``scheme``, sorted."""
    index = _index()
    if scheme not in index:
        raise KeyError(f"Unknown LLMP scheme {scheme!r}")
    return tuple(sorted({str(iri)[len(str(LLMPV)):] for iri in index[scheme].values()}))
