from contextlib import contextmanager
from contextvars import ContextVar

from rdflib import Namespace

PRIVPKG = Namespace("https://w3id.org/synthpkg/")

# Instance IRIs. Every persona has its own namespace, DATA_ROOT + "<CC>_<archetype>/" (for example
# https://w3id.org/synthpkg/data/AT_student/persona_001), so the IRIs of two personas never collide when
# their graphs are loaded into one store. The shared background knowledge graph (drugs, conditions)
# lives under BACKGROUND. Code that mints IRIs uses DATA, which resolves to the namespace of the
# persona being generated (``persona_scope``); outside a scope it is DATA_ROOT itself.
DATA_ROOT = "https://w3id.org/synthpkg/data/"
BACKGROUND = Namespace(DATA_ROOT + "background/")
_CURRENT_DATA: ContextVar[Namespace] = ContextVar("synthpkg_data_ns", default=Namespace(DATA_ROOT))


def persona_key(country_code: str, archetype: str) -> str:
    """The persona's namespace segment, "<CC>_<archetype>" (the collection group name)."""
    return f"{country_code.upper()}_{archetype}"


def persona_namespace(key: str) -> Namespace:
    return Namespace(f"{DATA_ROOT}{key}/")


def ns_for(persona) -> Namespace:
    """The instance namespace of a persona object (what DATA resolves to inside its ``persona_scope``)."""
    return persona_namespace(persona_key(persona.country_code, persona.archetype))


def namespace_of(persona_iri) -> Namespace:
    """The instance namespace of a persona IRI (everything up to its last '/')."""
    s = str(persona_iri)
    return Namespace(s[: s.rindex("/") + 1])


def persona_iri_in(graph, local: str):
    """The IRI in ``graph`` of the persona with local name ``local`` (e.g. "persona_001"), whatever its
    namespace; None if absent."""
    from rdflib import RDF, URIRef
    suffix = "/" + local
    return next((s for s in graph.subjects(RDF.type, LLMP["LLMPersona"])
                 if isinstance(s, URIRef) and str(s).endswith(suffix)), None)


@contextmanager
def persona_scope(persona):
    """Mint DATA IRIs in ``persona``'s namespace inside the block."""
    token = _CURRENT_DATA.set(persona_namespace(persona_key(persona.country_code, persona.archetype)))
    try:
        yield
    finally:
        _CURRENT_DATA.reset(token)


class _ScopedNamespace:
    """DATA: behaves like an rdflib Namespace bound to the current persona's namespace."""

    def __getitem__(self, key):
        return _CURRENT_DATA.get()[key]

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(_CURRENT_DATA.get(), name)

    def __str__(self):
        return str(_CURRENT_DATA.get())

    def __repr__(self):
        return f"DATA({_CURRENT_DATA.get()})"


DATA = _ScopedNamespace()
GRAPH   = Namespace("https://w3id.org/synthpkg/graph/")

PKG    = Namespace("http://w3id.org/pkg/")
DPV    = Namespace("https://w3id.org/dpv#")
FHIR   = Namespace("http://hl7.org/fhir/")
SCHEMA = Namespace("https://schema.org/")
PROV   = Namespace("http://www.w3.org/ns/prov#")
TIME   = Namespace("http://www.w3.org/2006/time#")
SOSA   = Namespace("http://www.w3.org/ns/sosa/")
LLMP   = Namespace("https://w3id.org/llm-persona#")
LLMPV  = Namespace("https://w3id.org/llm-persona/vocab/")
BIO    = Namespace("http://purl.org/vocab/bio/0.1/")
REL    = Namespace("http://purl.org/vocab/relationship/")

#: Medical specialties without a schema.org MedicalSpecialty member: minted in privpkg, with the same
#: local name (the specialty key), so ``iri.rsplit("/", 1)[-1]`` gives the key for both namespaces.
PRIVPKG_SPECIALTIES = frozenset({"SleepMedicine"})


def specialty_iri(key: str):
    """The IRI of a medical specialty key: ``schema:<key>``, or ``synthpkg:<key>`` when schema.org has none."""
    return (PRIVPKG if key in PRIVPKG_SPECIALTIES else SCHEMA)[key]


NAMED_GRAPHS = {
    "private_truth":         GRAPH["private_truth"],
    "observed_pkg":          GRAPH["observed_pkg"],
    "background_kg":         GRAPH["background_kg"],
    "benchmark_annotations": GRAPH["benchmark_annotations"],
    "sanitized_view":        GRAPH["sanitized_view"],
    "evaluation_results":    GRAPH["evaluation_results"],
}
