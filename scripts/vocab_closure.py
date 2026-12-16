#!/usr/bin/env python3
"""Closure check between the ontology and everything that uses it.

An ontology published alongside a generator makes two claims a reader should
be able to verify mechanically:

1. **Nothing is emitted that the ontology does not define.** A triple whose
   predicate lives in the `synthpkg:` namespace but is declared nowhere is a
   term with no label, no domain, no range and no meaning outside the Python
   that wrote it. SHACL will not catch it (shapes constrain what they target),
   and an OWL reasoner will not either (undeclared IRIs are simply individuals).
2. **Nothing is defined that nothing uses — unless that is a stated decision.**
   A vocabulary that declares an attacker-model layer the artifact never
   produces is making a promise the release does not keep. Such terms are
   legitimate as *extension points* for downstream studies, but then the
   ontology has to say so, in the ontology.

This script enforces both. A term counts as **exercised** when the generator,
a shipped SPARQL query, or a competency question references it, or when it
occurs in a released dataset. Anything else must carry
``synthpkg:termStatus "extension-point"``.

Usage:
    .venv/bin/python scripts/vocab_closure.py                     # code + queries
    .venv/bin/python scripts/vocab_closure.py --dataset examples/dataset.nq
    .venv/bin/python scripts/vocab_closure.py --out-dir results/paper
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

from rdflib import Graph, RDF, URIRef
from rdflib.namespace import SH

REPO = Path(__file__).resolve().parent.parent

PRIVPKG_NS = "https://w3id.org/synthpkg/"
CONFIG_NS = "https://w3id.org/synthpkg/config/"

#: The ontology files that may declare a term.
ONTOLOGIES = ("ontology/synthpkg.ttl", "ontology/privpkg-config.ttl")

#: Vendored external vocabularies whose terms the benchmark reuses. Only their
#: *declaration* is checked (every external term in use must exist upstream);
#: exercised/extension/deprecated status stays privpkg-only.
EXTERNAL_ONTOLOGIES = ("ontology/external/llmp/*.ttl",
                       "ontology/external/bio-rel-terms.ttl",
                       "ontology/external/fhir-r5-terms.ttl",
                       "ontology/external/sosa-terms.ttl")

#: Python constant / CURIE prefix -> namespace, for the external vocabularies.
EXTERNAL_NS = {
    "LLMP": "https://w3id.org/llm-persona#",
    "LLMPV": "https://w3id.org/llm-persona/vocab/",
    "BIO": "http://purl.org/vocab/bio/0.1/",
    "REL": "http://purl.org/vocab/relationship/",
    "FHIR": "http://hl7.org/fhir/",
    "SOSA": "http://www.w3.org/ns/sosa/",
}

#: Where a term is *exercised*: the generator, the evaluation harness, a
#: shipped query, a competency question, a SHACL shape, or a published world
#: -fact file. Something here runs, so a term named here is a term in use.
EXERCISING_GLOBS = (
    ("privpkg", "**/*.py"),
    ("experiments", "**/*.py"),
    ("scripts", "**/*.py"),
    ("eval", "**/*"),
    ("queries", "**/*"),
    ("ontology", "competency_questions.md"),
    ("ontology", "config_competency_questions.md"),
    ("ontology", "shapes*.ttl"),
    ("ontology", "locales/*.ttl"),
    ("ontology", "background_kg.ttl"),
    ("ontology", "calibration.ttl"),
)

#: The external-term check also covers the bench ontology itself: its axioms
#: are where external terms are referenced as superclasses and mapping targets.
EXTERNAL_SCAN_GLOBS = EXERCISING_GLOBS + (("ontology", "synthpkg.ttl"),)

#: Prose about the vocabulary. Naming a term here does NOT exercise it — that
#: is precisely how a mapping document comes to describe a vocabulary the
#: implementation no longer has — but it must still name terms that exist.
DOC_GLOBS = (
    ("ontology", "README.md"),
    ("ontology", "mappings.md"),
    ("ontology", "profile.md"),
    ("docs", "*.md"),
)

#: The released sample counts as evidence: a term can be emitted only on a
#: probabilistic path (a union membership, a co-authored document) and still be
#: a term the generator produces.
_SAMPLE = REPO / "examples" / "dataset.nq"
DEFAULT_DATASET = _SAMPLE if _SAMPLE.exists() else None

#: Exact OWL property types. A substring test on "Property" also matches
#: sosa:ObservableProperty, which made the ten observable-property individuals
#: report as properties missing a domain and a range.
OWL_PROPERTY_TYPES = {"ObjectProperty", "DatatypeProperty", "AnnotationProperty",
                      "FunctionalProperty", "InverseFunctionalProperty",
                      "SymmetricProperty", "TransitiveProperty", "Property"}

TERM_STATUS = URIRef(PRIVPKG_NS + "termStatus")
EXTENSION_POINT = "extension-point"

_PY_PATTERNS = (
    re.compile(r'PRIVPKG\["([A-Za-z0-9_]+)"\]'),
    re.compile(r'PRIVPKG\.([A-Za-z0-9_]+)'),
)
_PY_CONFIG_PATTERNS = (
    re.compile(r'PKGC\["([A-Za-z0-9_]+)"\]'),
    re.compile(r'PKGC\.([A-Za-z0-9_]+)'),
)
# '-' is legal inside a term (GAD-7_Score); a trailing '-' is prose, stripped in record().
_TTL_PATTERN = re.compile(r'\bsynthpkg:([A-Za-z0-9_-]+)')
_TTL_CONFIG_PATTERN = re.compile(r'\bpkgc:([A-Za-z0-9_-]+)')

#: A vocabulary term is a local name directly under one of the two namespaces.
#: Instance IRIs live in sub-namespaces (…/instantiation/config-abc123,
#: …/locale/AT) and are data, not vocabulary; a dotted name is a document the
#: data points at (…/calibration.ttl), not a term either.
_TERM_IRI = re.compile(
    r"^https://w3id\.org/synthpkg/(?:config/)?[A-Za-z0-9_-]+$")


_EXT_PY_PATTERNS = tuple(
    re.compile(rf'\b{const}(?:\["([A-Za-z0-9_]+)"\]|\.([A-Za-z0-9_]+))')
    for const in EXTERNAL_NS)
# Word boundary on the left, and no '/', ':', '#', '.', '<' or '-' before the
# prefix, so a CURIE inside a URL ("http://x/rel:y") or prose is not a term.
_EXT_CURIE = re.compile(
    r'(?<![\w/:#.<-])(llmpv|llmp|bio|rel|fhir|sosa):([A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*)')


def is_term(iri: str) -> bool:
    return bool(_TERM_IRI.match(iri)) and iri not in (PRIVPKG_NS, CONFIG_NS)


#: Attribute names on the rdflib Namespace object itself, not vocabulary terms.
_NAMESPACE_ATTRS = {"term", "defined_namespaces", "title"}


def declared_terms(repo: Path = REPO) -> tuple[dict[str, set[str]], Graph]:
    """``{full IRI: {type local names}}`` for every declared privpkg/pkgc term.

    A SHACL shape declares its own IRI: ``pkgc:LocaleShape`` is a node shape,
    not a vocabulary term with a missing definition.
    """
    g = Graph()
    for rel in ONTOLOGIES:
        g.parse(str(repo / rel), format="turtle")
    for shapes in sorted((repo / "ontology").glob("shapes*.ttl")):
        sg = Graph()
        sg.parse(str(shapes), format="turtle")
        for s in sg.subjects(RDF.type, SH.NodeShape):
            if isinstance(s, URIRef):
                g.add((s, RDF.type, SH.NodeShape))
    out: dict[str, set[str]] = {}
    for s, _, o in g.triples((None, RDF.type, None)):
        if not isinstance(s, URIRef) or not is_term(str(s)):
            continue
        out.setdefault(str(s), set()).add(str(o).rsplit("#", 1)[-1])
    return out, g


#: Generated run output and test fixtures are neither vocabulary use nor prose.
#: ``eval/experiments`` holds experiment configs and committed run output
#: written by earlier generator versions (terms since renamed or dropped);
#: like ``eval/results`` it is a record of a run, not current vocabulary use.
#: Historical 0.4.x queries, retained for provenance.
#: ``gen_ontology_diagram.py`` renders the ontology (it names a deprecated
#: legacy class as the persona node); drawing a term is not emitting it.
_EXCLUDED_PARTS = (("eval", "results"), ("eval", "experiments"),
                   ("queries", "competency", "legacy_14"),
                   ("scripts", "gen_ontology_diagram.py"))


def _excluded(rel: Path) -> bool:
    parts = rel.parts
    if any(parts[:len(x)] == x for x in _EXCLUDED_PARTS):
        return True
    return any(parts[i:i + 2] == ("tests", "fixtures") for i in range(len(parts) - 1))


def _exercising_files(repo: Path, globs):
    """Yield ``(path, text)`` for every readable, non-excluded file in ``globs``.

    Backup directories (any path part containing ``.bak-``) are snapshots of
    old runs, not live usage, and are skipped. Comment lines in ``.rq``/``.ttl``
    are dropped: a comment is commentary, not use.
    """
    for sub, pattern in globs:
        root = repo / sub
        if not root.exists():
            continue
        for f in sorted(root.glob(pattern)):
            if not f.is_file() or "__pycache__" in f.parts:
                continue
            rel = f.relative_to(repo)
            if _excluded(rel) or any(".bak-" in part for part in rel.parts):
                continue
            if sub == "docs" and f.name.startswith(("plan-", "handoff-")):
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if f.suffix in (".rq", ".ttl"):
                # A '#' comment is commentary about the vocabulary — including
                # a note recording that a term does NOT exist. Not usage.
                text = "\n".join(line.split(" #")[0] for line in text.splitlines()
                                  if not line.lstrip().startswith("#"))
            yield f, text


def referenced_terms(repo: Path = REPO, globs=EXERCISING_GLOBS) -> dict[str, set[str]]:
    """``{full IRI: {relative paths that reference it}}`` over ``globs``."""
    hits: dict[str, set[str]] = {}

    def record(ns: str, local: str, path: Path) -> None:
        local = local.rstrip("-")
        if not local or local in _NAMESPACE_ATTRS:
            return
        hits.setdefault(ns + local, set()).add(str(path.relative_to(repo)))

    for f, text in _exercising_files(repo, globs):
        if f.suffix == ".py":
            for pat in _PY_PATTERNS:
                for m in pat.findall(text):
                    record(PRIVPKG_NS, m, f)
            for pat in _PY_CONFIG_PATTERNS:
                for m in pat.findall(text):
                    record(CONFIG_NS, m, f)
        for m in _TTL_PATTERN.findall(text):
            record(PRIVPKG_NS, m, f)
        for m in _TTL_CONFIG_PATTERN.findall(text):
            record(CONFIG_NS, m, f)
    return hits


def lab_schedule_terms(repo: Path = REPO) -> dict[str, set[str]]:
    """Observable properties the generator mints from its lab schedule.

    ``health.py`` builds ``PRIVPKG[test["name"].replace(" ", "_")]`` from
    ``_LAB_SCHEDULE``, so no source file spells these IRIs out; read the
    schedule itself instead of waiting for a dataset that happens to use each.
    """
    import ast

    path = repo / "privpkg" / "generator" / "health.py"
    if not path.exists():
        return {}
    rel = str(path.relative_to(repo))
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        target = node.target if isinstance(node, ast.AnnAssign) else None
        if getattr(target, "id", None) == "_LAB_SCHEDULE":
            schedule = ast.literal_eval(node.value)
            return {PRIVPKG_NS + t["name"].replace(" ", "_"): {rel}
                    for labs in schedule.values() for t in labs}
    return {}


def external_declared_terms(repo: Path = REPO) -> set[URIRef]:
    """Every subject declared in the vendored LLMP files or bio-rel-terms.ttl."""
    g = Graph()
    for pattern in EXTERNAL_ONTOLOGIES:
        for f in sorted(repo.glob(pattern)):
            g.parse(str(f), format="turtle")
    return {s for s in g.subjects() if isinstance(s, URIRef)}


def referenced_external_terms(repo: Path = REPO,
                              globs=EXTERNAL_SCAN_GLOBS) -> dict[URIRef, set[str]]:
    """``{external term IRI: {relative paths}}`` for LLMP/LLMPV/BIO/REL use."""
    hits: dict[URIRef, set[str]] = {}

    def record(ns: str, local: str, path: Path) -> None:
        if local and local not in _NAMESPACE_ATTRS:
            hits.setdefault(URIRef(ns + local), set()).add(
                str(path.relative_to(repo)))

    for f, text in _exercising_files(repo, globs):
        if f.suffix == ".py":
            for const, pat in zip(EXTERNAL_NS, _EXT_PY_PATTERNS):
                for a, b in pat.findall(text):
                    record(EXTERNAL_NS[const], a or b, f)
        for prefix, local in _EXT_CURIE.findall(text):
            record(EXTERNAL_NS[prefix.upper()], local, f)
    return hits


def dataset_terms(dataset) -> set[str]:
    """Every privpkg/pkgc IRI occurring as a predicate or a class in the data (an N-Quads path or a loaded Dataset)."""
    from rdflib import Dataset

    if isinstance(dataset, Dataset):
        ds = dataset
    else:
        ds = Dataset()
        ds.parse(str(dataset), format="nquads")
    used: set[str] = set()
    for s, p, o, _g in ds.quads((None, None, None, None)):
        for node in (s, p, o):
            if isinstance(node, URIRef) and is_term(str(node)):
                used.add(str(node))
    return used


def used_within_ontology(g: Graph) -> set[str]:
    """Terms the vocabulary itself uses — as a predicate, or as the type of an
    individual it defines. ``pkgc:severs`` relating two declared operators is
    as much use as a generator emitting it."""
    used: set[str] = set()
    for s, p, o in g:
        if is_term(str(p)):
            used.add(str(p))
        if p == RDF.type and isinstance(o, URIRef) and is_term(str(o)):
            used.add(str(o))
    return used


def deprecated_terms(g: Graph) -> set[str]:
    from rdflib import OWL, Literal

    return {str(s) for s, _, o in g.triples((None, OWL.deprecated, None))
            if o == Literal(True)}


def extension_points(g: Graph) -> set[str]:
    return {str(s) for s, _, o in g.triples((None, TERM_STATUS, None))
            if str(o) == EXTENSION_POINT}


def close_over_hierarchy(terms: set[str], onto: Graph) -> set[str]:
    """``terms`` plus every declared ancestor reachable by rdfs:subClassOf or
    rdfs:subPropertyOf. An instance of a subclass is an instance of its
    superclass under RDFS, so a superclass of an emitted class is in use even
    when no source file names it."""
    from rdflib import RDFS

    closed = set(terms)
    frontier = list(terms)
    while frontier:
        term = URIRef(frontier.pop())
        for pred in (RDFS.subClassOf, RDFS.subPropertyOf):
            for parent in onto.objects(term, pred):
                if isinstance(parent, URIRef) and str(parent) not in closed:
                    closed.add(str(parent))
                    frontier.append(str(parent))
    return closed


def check(repo: Path = REPO, dataset: Path | None = None) -> tuple[list[str], dict]:
    """Returns ``(errors, summary)``. An empty error list means closure holds."""
    declared, onto = declared_terms(repo)
    referenced = referenced_terms(repo)
    for term, srcs in lab_schedule_terms(repo).items():
        referenced.setdefault(term, set()).update(srcs)
    documented = referenced_terms(repo, DOC_GLOBS)
    in_data = dataset_terms(dataset) if dataset else set()
    ext = extension_points(onto)
    deprecated = deprecated_terms(onto)
    internal = used_within_ontology(onto)

    errors: list[str] = []

    undeclared = {t: sorted(src) for t, src in referenced.items()
                  if t not in declared}
    for term, srcs in sorted(undeclared.items()):
        errors.append(f"used but not declared: {_short(term)}  "
                      f"({', '.join(srcs[:3])}{'…' if len(srcs) > 3 else ''})")

    undocumented = {t: sorted(src) for t, src in documented.items()
                    if t not in declared and t not in undeclared}
    for term, srcs in sorted(undocumented.items()):
        errors.append(f"documented but not declared: {_short(term)}  "
                      f"({', '.join(srcs[:3])})")

    undeclared_in_data = in_data - set(declared) - set(referenced)
    for term in sorted(undeclared_in_data):
        errors.append(f"in the released data but not declared: {_short(term)}")

    exercised = close_over_hierarchy(
        (set(referenced) | in_data | internal) & set(declared), onto) & set(declared)
    unexercised = set(declared) - exercised
    for term in sorted(unexercised - ext - deprecated):
        errors.append(f"declared, never exercised, and marked neither "
                      f'synthpkg:termStatus "{EXTENSION_POINT}" nor '
                      f"owl:deprecated: {_short(term)}")

    for term in sorted((ext | deprecated) & exercised):
        mark = EXTENSION_POINT if term in ext else "owl:deprecated"
        errors.append(f'marked "{mark}" but actually exercised: {_short(term)}')

    ext_declared = external_declared_terms(repo)
    for term, srcs in sorted(referenced_external_terms(repo).items()):
        if term not in ext_declared:
            errors.append(f"external term used but not declared upstream: "
                          f"{term}  ({', '.join(sorted(srcs)[:3])})")

    summary = {
        "declared": len(declared),
        "exercised": len(exercised),
        "extension_points": len(ext),
        "deprecated": len(deprecated),
        "undeclared": len(undeclared) + len(undocumented) + len(undeclared_in_data),
        "in_released_data": len(in_data & set(declared)),
    }
    return errors, summary


def emitted_term_problems(data, repo: Path = REPO) -> list[str]:
    """Closure over *generated data*: every privpkg/pkgc/LLMP/LLMPV/BIO/REL
    predicate or class in ``data`` (an rdflib Graph or Dataset) must be declared,
    and a privpkg/pkgc one must carry an rdfs:label (plus rdfs:domain and
    rdfs:range when it is used as a predicate). Terms are collected from
    subject, predicate and object position, as in :func:`dataset_terms`. Third-party vocabularies that are not
    vendored (schema.org, FOAF, ...) are out of scope here."""
    from rdflib import RDFS

    declared, onto = declared_terms(repo)
    external = external_declared_terms(repo)
    ext_prefixes = tuple(EXTERNAL_NS.values())
    # Same rule as dataset_terms: a term counts in subject, predicate or object
    # position (observable properties occur only as objects of sosa:observedProperty).
    used_p: set[URIRef] = set()
    used: set[URIRef] = set()
    quads = data.quads((None, None, None, None)) if hasattr(data, "quads") \
        else ((s, p, o, None) for s, p, o in data)
    for s, p, o, _g in quads:
        used_p.add(p)
        used.update(n for n in (s, p, o) if isinstance(n, URIRef))

    problems: list[str] = []
    for term in sorted(used, key=str):
        iri = str(term)
        if iri.startswith(ext_prefixes):
            if term not in external:
                problems.append(f"external term emitted but not declared upstream: {iri}")
        elif is_term(iri):
            if iri not in declared:
                problems.append(f"emitted but not declared: {_short(iri)}")
                continue
            missing = []
            if not list(onto.objects(term, RDFS.label)):
                missing.append("rdfs:label")
            if term in used_p:
                if not list(onto.objects(term, RDFS.domain)):
                    missing.append("rdfs:domain")
                if not list(onto.objects(term, RDFS.range)):
                    missing.append("rdfs:range")
            if missing:
                problems.append(f"emitted but missing {', '.join(missing)}: {_short(iri)}")
    return problems


def _short(iri: str) -> str:
    return iri.replace(CONFIG_NS, "pkgc:").replace(PRIVPKG_NS, "synthpkg:")


def write_report(repo: Path, out_dir: Path, dataset: Path | None) -> None:
    """Per-term inventory: declaration, status, and where it is exercised."""
    declared, onto = declared_terms(repo)
    referenced = referenced_terms(repo)
    in_data = dataset_terms(dataset) if dataset else set()
    ext = extension_points(onto)
    deprecated = deprecated_terms(onto)

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "vocabulary_closure.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["term", "kind", "status", "in_released_sample",
                    "reference_count", "first_reference"])
        for iri in sorted(declared):
            srcs = sorted(referenced.get(iri, ()))
            kind = ("class" if "Class" in declared[iri]
                    else "property" if declared[iri] & OWL_PROPERTY_TYPES
                    else "individual")
            status = (EXTENSION_POINT if iri in ext else
                      "deprecated" if iri in deprecated else "exercised")
            w.writerow([_short(iri), kind, status,
                        "true" if iri in in_data else "false",
                        len(srcs), srcs[0] if srcs else ""])
    print(f"Wrote {path}")


def vocab_summary(repo: Path = REPO) -> dict:
    """Counts of declared classes and properties by status and kind.

    Status comes from the ontology alone (``owl:deprecated`` and
    ``synthpkg:termStatus "extension-point"``); every other term is "emitted".
    Extension-point wins over deprecated, as in :func:`write_report`. Properties are split
    into object and datatype; annotation/untyped-only properties count as
    "other". Individuals and node shapes are tallied separately.
    """
    declared, onto = declared_terms(repo)
    ext = extension_points(onto)
    deprecated = deprecated_terms(onto)

    def status(iri: str) -> str:
        return ("extension_point" if iri in ext else
                "deprecated" if iri in deprecated else "emitted")

    out = {"classes": {"emitted": 0, "extension_point": 0, "deprecated": 0},
           "properties": {"emitted": 0, "extension_point": 0, "deprecated": 0},
           "object_properties": 0, "datatype_properties": 0, "other_properties": 0,
           "individuals": 0, "node_shapes": {}}
    for iri, types in declared.items():
        if "NodeShape" in types:
            continue                      # shapes are counted per file below
        elif "Class" in types:
            out["classes"][status(iri)] += 1
        elif types & OWL_PROPERTY_TYPES:
            out["properties"][status(iri)] += 1
            if "ObjectProperty" in types:
                out["object_properties"] += 1
            elif "DatatypeProperty" in types:
                out["datatype_properties"] += 1
            else:
                out["other_properties"] += 1
        else:
            out["individuals"] += 1
    for shapes in sorted((repo / "ontology").glob("shapes*.ttl")):
        sg = Graph()
        sg.parse(str(shapes), format="turtle")
        out["node_shapes"][shapes.name] = len(set(sg.subjects(RDF.type, SH.NodeShape)))
    out["total_terms"] = (sum(out["classes"].values()) + sum(out["properties"].values())
                          + out["individuals"])
    return out


def format_summary(s: dict) -> str:
    c, p = s["classes"], s["properties"]
    return (
        f"classes: {sum(c.values())} ({c['emitted']} emitted, "
        f"{c['extension_point']} extension point, {c['deprecated']} deprecated)\n"
        f"properties: {sum(p.values())} ({p['emitted']} emitted, "
        f"{p['extension_point']} extension point, {p['deprecated']} deprecated; "
        f"{s['object_properties']} object, {s['datatype_properties']} datatype, "
        f"{s['other_properties']} other)\n"
        f"individuals: {s['individuals']}; "
        f"total terms: {s['total_terms']}\n"
        "node shapes: " + ", ".join(f"{n} in {f}" for f, n in s["node_shapes"].items()))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATASET,
                    help="N-Quads dataset to include as evidence of use "
                         "(default: the released sample, when present)")
    ap.add_argument("--out-dir", type=Path, default=None,
                    help="also write vocabulary_closure.csv here")
    ap.add_argument("--summary", action="store_true",
                    help="print declared classes/properties by status "
                         "(emitted / extension point / deprecated) and exit")
    args = ap.parse_args(argv)

    if args.summary:
        print(format_summary(vocab_summary(REPO)))
        return 0

    errors, summary = check(REPO, args.dataset)
    print(f"declared {summary['declared']} terms: "
          f"{summary['exercised']} exercised, "
          f"{summary['extension_points']} extension points, "
          f"{summary['deprecated']} deprecated, "
          f"{summary['undeclared']} used but undeclared")
    if args.dataset:
        print(f"released sample exercises {summary['in_released_data']} of them")
    if args.out_dir:
        write_report(REPO, args.out_dir, args.dataset)
    if errors:
        print(f"\n{len(errors)} closure violation(s):")
        for e in errors:
            print("  " + e)
        return 1
    print("closure holds")
    return 0


if __name__ == "__main__":
    sys.exit(main())
