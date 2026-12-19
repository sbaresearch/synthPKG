"""Dataset description of an ESWC collection: stats, VoID/DCAT, LaTeX table."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import yaml
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS, XSD

from experiments.eswc.lib.layout import persona_dirs, load_persona_dataset  # noqa: F401  (persona_dirs re-exported)
from privpkg.namespaces import NAMED_GRAPHS

SPEC_PATH = Path(__file__).with_name("collections.yaml")
VOID = Namespace("http://rdfs.org/ns/void#")
DCAT = Namespace("http://www.w3.org/ns/dcat#")
SD = Namespace("http://www.w3.org/ns/sparql-service-description#")
BASE = "https://w3id.org/synthpkg/dataset/"
GRAPH_ORDER = ["observed_pkg", "private_truth", "benchmark_annotations", "background_kg"]
# Per-persona files that are not named graphs (answer key; described as subsets without sd:name)
FILE_SUBSETS = {"persona_card": "persona_card.ttl", "source_projection": "source_projection.ttl"}
PUBLISHER = "SBA Research"
ISSUED = "2026-12-14"
_DATA_NS = "https://w3id.org/synthpkg/data/"
ZENODO_FILES_URL = "https://zenodo.org/records/25186126/files"  # <tarball>?download=1
LANDING_PAGE = "https://doi.org/10.5281/zenodo.25186126"
TITLES = {"synthpkg-60": "SynthPKG-60", "synthpkg-2": "SynthPKG-2", "synthpkg-60-alias": "SynthPKG-60 (per-domain alias view)"}
KEYWORDS = ("personal knowledge graph", "synthetic data", "RDF", "benchmark", "privacy")

# Subject class -> domain; first match wins. Clinic facilities (MedicalClinic) and medical appointments
# (Event with medicalSpecialty, see _scan_cached) are health.
_DOMAIN_CLASSES = [
    ("health", ["http://hl7.org/fhir/Condition", "http://hl7.org/fhir/Medication",
                "https://schema.org/MedicalClinic"]),
    ("finance", ["https://w3id.org/synthpkg/Transaction"]),
    ("sensor", ["http://www.w3.org/ns/sosa/Observation"]),
    ("travel", ["https://w3id.org/synthpkg/Trip",
                "https://w3id.org/synthpkg/CommuteRoute"]),
    ("communication", ["http://rdfs.org/sioc/ns#Thread", "http://rdfs.org/sioc/ns#Post"]),
    ("calendar", ["https://schema.org/Event"]),
    ("documents", ["https://schema.org/DigitalDocument"]),
    ("contacts", ["http://xmlns.com/foaf/0.1/Person"]),
]
SCHEMA_EVENT = URIRef("https://schema.org/Event")
SCHEMA_MEDICAL_SPECIALTY = URIRef("https://schema.org/medicalSpecialty")
DOMAINS = [d for d, _ in _DOMAIN_CLASSES] + ["other"]


def split_group(group: str) -> tuple[str, str]:
    loc, _, arch = group.partition("_")
    return loc, arch


def manifest(collection_dir: Path) -> dict:
    f = Path(collection_dir) / "manifest.json"
    return json.loads(f.read_text()) if f.is_file() else {}


def _ns(iri: str) -> str:
    cut = max(iri.rfind("#"), iri.rfind("/"))
    return iri[:cut + 1]


def _scan(collection_dir: Path):
    """Per-graph triple counts, domains, namespaces, personas (parsed once per path, cached)."""
    return _scan_cached(str(Path(collection_dir).resolve()))


@functools.lru_cache(maxsize=None)
def _scan_cached(collection_dir: str):
    collection_dir = Path(collection_dir)
    graphs = dict.fromkeys(GRAPH_ORDER, 0)
    domains = dict.fromkeys(DOMAINS, 0)
    ns: set[str] = set()
    personas = []
    files = dict.fromkeys(FILE_SUBSETS, 0)
    cls_domain = {c: d for d, cs in _DOMAIN_CLASSES for c in cs}
    for variant, group, p in persona_dirs(collection_dir):
        ds = load_persona_dataset(p, background=False)
        n_obs = 0
        for name in GRAPH_ORDER[:3]:
            g = ds.graph(NAMED_GRAPHS[name])
            graphs[name] += len(g)
            if name == "observed_pkg":
                n_obs = len(g)
            for _, pred, o in g:
                ns.add(_ns(str(pred)))
                if isinstance(o, URIRef) and not str(o).startswith(_DATA_NS):
                    ns.add(_ns(str(o)))   # classes and controlled-vocabulary values (e.g. llmpv:)
        obs = ds.graph(NAMED_GRAPHS["observed_pkg"])
        subj_dom: dict = {}
        for s, _, o in obs.triples((None, RDF.type, None)):
            d = cls_domain.get(str(o))
            if d and (s not in subj_dom or DOMAINS.index(d) < DOMAINS.index(subj_dom[s])):
                subj_dom[s] = d
        for s in obs.subjects(SCHEMA_MEDICAL_SPECIALTY, None):   # a medical appointment (schema:Event) is health
            if (s, RDF.type, SCHEMA_EVENT) in obs:
                subj_dom[s] = "health"
        for s, _, _ in obs:
            domains[subj_dom.get(s, "other")] += 1
        for name, fname in FILE_SUBSETS.items():
            if (p / fname).is_file():
                files[name] += len(Graph().parse(p / fname, format="turtle"))
        personas.append((variant, group, n_obs))
    # background_kg is per group, not per persona: count each group file once.
    for f in sorted([*Path(collection_dir).glob("*/background_kg.ttl"),
                     *Path(collection_dir).glob("*/*/background_kg.ttl")]):
        g = Graph().parse(f)
        graphs["background_kg"] += len(g)
        for _, pred, _o in g:
            ns.add(_ns(str(pred)))
    return graphs, domains, frozenset(ns), tuple(personas), tuple(files.items())


def _years(collection_id: str, variants: set[str]) -> list[float]:
    spec = yaml.safe_load(SPEC_PATH.read_text())["collections"].get(collection_id)
    return [spec["years"]] if spec else []


def collection_stats(collection_dir: Path) -> dict:
    """Stats from files actually built (never planned counts) plus manifest llm_fallback."""
    collection_dir = Path(collection_dir)
    graphs, domains, _ns_set, personas, _files = _scan(collection_dir)
    n = len(personas)
    obs_total = graphs["observed_pkg"]
    return {
        "personas": n,
        "locales": sorted({split_group(g)[0] for _, g, _ in personas}),
        "archetypes": sorted({split_group(g)[1] for _, g, _ in personas}),
        "span_years": _years(collection_dir.name, {v for v, _, _ in personas}),
        "triples_per_graph": graphs,
        "triples_per_domain": domains,
        "observed_triples_total": obs_total,
        "observed_triples_mean": round(obs_total / n, 1) if n else 0.0,
        "llm_fallback": manifest(collection_dir).get("llm_fallback", 0),
        "version": manifest(collection_dir).get("version"),
    }


def archive_name(cid: str, archive_version: str) -> str:
    """The single tarball of a collection: <cid>-<version>.tar.gz (e.g. synthpkg-60-v1.0.tar.gz)."""
    return f"{cid}-{archive_version}.tar.gz"


def void_dcat(collection_dir: Path, version: str, license_iri: str, archive_version: str = "v1.0") -> Graph:
    """VoID/DCAT description: one void:Dataset per collection, a subset per named graph."""
    collection_dir = Path(collection_dir)
    graphs, _d, ns, _p, files = _scan(collection_dir)
    files = dict(files)
    g = Graph()
    for prefix, n in (("void", VOID), ("dcat", DCAT), ("dct", DCTERMS), ("sd", SD)):
        g.bind(prefix, n)
    ds = URIRef(BASE + collection_dir.name)
    g.add((ds, RDF.type, VOID.Dataset))
    g.add((ds, RDF.type, DCAT.Dataset))
    g.add((ds, DCTERMS.title, Literal(TITLES.get(collection_dir.name, f"SynthPKG collection {collection_dir.name}"))))
    g.add((ds, DCTERMS.description, Literal(
        "Synthetic personal knowledge graphs, one persona per <LOC>_<archetype> group: the named graphs observed_pkg, "
        "private_truth and benchmark_annotations per persona and a background_kg per group, plus a persona card and "
        "a source projection file per persona (English free text; one year). Each persona's instance IRIs are in "
        "its own namespace https://w3id.org/synthpkg/data/<LOC>_<archetype>/. In the release archive every graph is "
        "a Turtle file named after the graph (observed_pkg.ttl, ...); the named-graph IRIs (sd:name) are the "
        "names the loader gives them.")))
    g.add((ds, DCTERMS.publisher, Literal(PUBLISHER)))
    g.add((ds, DCTERMS.issued, Literal(ISSUED, datatype=XSD.date)))
    g.add((ds, DCAT.landingPage, URIRef(LANDING_PAGE)))
    for kw in KEYWORDS:
        g.add((ds, DCAT.keyword, Literal(kw)))
    g.add((ds, DCTERMS.license, URIRef(license_iri)))
    g.add((ds, DCTERMS.hasVersion, Literal(version)))
    g.add((ds, VOID.triples, Literal(sum(graphs.values()))))  # the four named graphs
    for n in sorted(ns):
        g.add((ds, VOID.vocabulary, URIRef(n)))
    for name in GRAPH_ORDER:
        sub = URIRef(f"{BASE}{collection_dir.name}/{name}")
        g.add((ds, VOID.subset, sub))
        g.add((sub, RDF.type, VOID.Dataset))
        g.add((sub, SD.name, NAMED_GRAPHS[name]))
        g.add((sub, VOID.triples, Literal(graphs[name])))
        g.add((sub, RDFS.label, Literal(name)))
    for name, fname in FILE_SUBSETS.items():
        if not files.get(name):
            continue
        sub = URIRef(f"{BASE}{collection_dir.name}/{name}")
        g.add((ds, VOID.subset, sub))
        g.add((sub, RDF.type, VOID.Dataset))
        g.add((sub, VOID.triples, Literal(files[name])))
        g.add((sub, RDFS.label, Literal(name)))
        g.add((sub, DCTERMS.description, Literal(f"{fname} per persona (a file, not a named graph; answer key)")))
    dist = URIRef(f"{BASE}{collection_dir.name}/distribution")
    g.add((ds, DCAT.distribution, dist))
    g.add((dist, RDF.type, DCAT.Distribution))
    g.add((dist, DCTERMS.title, Literal(f"{TITLES.get(collection_dir.name, collection_dir.name)} release")))
    g.add((dist, DCTERMS.license, URIRef(license_iri)))
    if collection_dir.name != "synthpkg-60":  # Mini is in the source archive (Turtle and N-Quads files)
        g.add((dist, DCAT.accessURL, URIRef(LANDING_PAGE)))
        g.add((dist, DCAT.mediaType, URIRef("https://www.iana.org/assignments/media-types/text/turtle")))
    if collection_dir.name == "synthpkg-60":  # Core is a file of the Zenodo record
        g.add((dist, DCAT.mediaType, URIRef("https://www.iana.org/assignments/media-types/application/gzip")))
        tar = archive_name(collection_dir.name, archive_version)
        g.add((dist, DCAT.downloadURL, URIRef(f"{ZENODO_FILES_URL}/{tar}?download=1")))
        g.add((ds, VOID.dataDump, URIRef(f"{ZENODO_FILES_URL}/{tar}?download=1")))
        g.add((dist, DCTERMS.description, Literal(
            "All graphs per persona (observed_pkg, private_truth, benchmark_annotations, persona card, source "
            "projection), shared background_kg, benchmark metadata (QA with gold/alt/evidence, ER reference "
            "identities, splits, incomplete variants, domain subsets) and the LLM narrative cache. private_truth "
            "and benchmark_annotations are the withheld answers: a system under test may only see "
            "observed_pkg and background_kg. Format: Turtle, one file per graph.")))
    return g


def merge_stats(path: Path, collection_id: str, stats: dict) -> dict:
    path = Path(path)
    data = json.loads(path.read_text()) if path.is_file() else {}
    data[collection_id] = stats
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    return data


def _fmt_span(ys: list) -> str:
    return ", ".join(f"{y:g}" for y in ys) if ys else "--"


def collections_tex(stats: dict) -> str:
    """Bare tabular (no float) over every collection in stats."""
    rows = [r"\begin{tabular}{lrrrrrr}", r"\toprule",
            r"Collection & Personas & Locales & Archetypes & Span (years) & "
            r"Observed triples & Triples/persona \\", r"\midrule"]
    for cid in sorted(stats):
        s = stats[cid]
        rows.append(" & ".join([
            cid.replace("_", r"\_"), str(s["personas"]), str(len(s["locales"])),
            str(len(s["archetypes"])), _fmt_span(s["span_years"]),
            f"{s['observed_triples_total']:,}".replace(",", r"\,"),
            f"{s['observed_triples_mean']:,.1f}".replace(",", r"\,")]) + r" \\")
    rows += [r"\bottomrule", r"\end{tabular}", ""]
    return "\n".join(rows)
