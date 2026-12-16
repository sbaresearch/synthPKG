#!/usr/bin/env python3
"""Ontology quality checks: consistency, typed references, and OOPS! pitfalls.

Three things a reviewer will run, run here instead.

1. **Consistency under OWL 2 RL** (offline, pure Python via owlrl). Computes the
   deductive closure of the three modules and fails if anything is inferred to
   be `owl:Nothing`. This is not a DL reasoner — a full HermiT run needs a JVM
   the project does not require — but it catches the contradictions that
   domain/range axioms actually produce.

2. **Typed references** (offline). Every IRI used as the object of
   `rdfs:domain`, `rdfs:range`, `rdfs:subClassOf`, `rdfs:subPropertyOf`,
   `owl:equivalentClass`, `owl:equivalentProperty` or `dcterms:isReplacedBy`
   must be typed somewhere in the loaded modules. This is OOPS! P34/P35
   (untyped class, untyped property) as a local test, and it exists because
   adding `rdfs:subPropertyOf schema:startDate` on 2026-09-20 without also
   declaring `schema:startDate` introduced exactly that pitfall.

3. **OOPS! pitfall scan** (network, `--oops`). Posts the ontology to the OOPS!
   REST service and reports pitfalls by importance.

Usage:
    .venv/bin/python scripts/ontology_quality.py
    .venv/bin/python scripts/ontology_quality.py --oops --out-dir results/paper
"""
from __future__ import annotations

import argparse
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

from rdflib import Graph, OWL, RDF, RDFS, URIRef
from rdflib.collection import Collection
from rdflib.namespace import DCTERMS, SKOS

REPO = Path(__file__).resolve().parent.parent
MODULES = ("ontology/synthpkg.ttl", "ontology/privpkg-config.ttl",
           "ontology/calibration.ttl")

#: Axioms whose object must name a term the ontology knows the type of.
REFERENCING = (RDFS.domain, RDFS.range, RDFS.subClassOf, RDFS.subPropertyOf,
               OWL.equivalentClass, OWL.equivalentProperty, DCTERMS.isReplacedBy)

#: Datatypes and built-ins that need no local declaration.
EXEMPT_PREFIXES = ("http://www.w3.org/2001/XMLSchema#",
                   "http://www.w3.org/2000/01/rdf-schema#",
                   "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
                   "http://www.w3.org/2002/07/owl#")

#: Module IRI -> local file, so an owl:imports can be resolved offline.
IMPORTABLE = {
    "https://w3id.org/synthpkg/": "ontology/synthpkg.ttl",
    "https://w3id.org/synthpkg/config/": "ontology/privpkg-config.ttl",
}

OOPS_ENDPOINT = "https://oops.linkeddata.es/rest"
OOPS_REQUEST = ('<?xml version="1.0" encoding="UTF-8"?>\n<OOPSRequest>'
                "<OntologyURI></OntologyURI><OntologyContent><![CDATA[{rdf}]]>"
                "</OntologyContent><Pitfalls></Pitfalls>"
                "<OutputFormat>XML</OutputFormat></OOPSRequest>")


#: Vendored declarations of external terms the modules reference (not modules: no version, not scanned by OOPS!).
EXTERNAL_DECLARATIONS = ("ontology/external/fhir-r5-terms.ttl",
                         "ontology/external/sosa-terms.ttl")


def load() -> Graph:
    g = Graph()
    for rel in MODULES + EXTERNAL_DECLARATIONS:
        g.parse(str(REPO / rel), format="turtle")
    return g


#: owlrl does not type a contradiction as owl:Nothing: a clash (cax-dw,
#: prp-irp, dt-not-type, ...) is recorded as an ``err:ErrorMessage`` node in
#: the closure. Reading only owl:Nothing made every consistency check below
#: report "OK" on a graph with a disjoint-class conflict (tests/test_ontology_quality.py).
_ERR_NS = "http://www.daml.org/2002/03/agents/agent-ont#"
_ERR_TEXT = URIRef(_ERR_NS + "error")


def _closure_problems(g: Graph, label: str) -> list[str]:
    """OWL 2 RL closure of ``g`` in place; every clash owlrl found, as text."""
    import owlrl

    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics, axiomatic_triples=False,
                           datatype_axioms=False).expand(g)
    out = [f"{label}: {o}" for _, _, o in g.triples((None, _ERR_TEXT, None))]
    out += [f"{label} inferred owl:Nothing: {s}"
            for s in sorted({str(s) for s, _, _ in g.triples((None, RDF.type, OWL.Nothing))})]
    return sorted(set(out))


def check_consistency(g: Graph) -> list[str]:
    """OWL 2 RL closure; every clash owlrl reports (error message or owl:Nothing) is a contradiction."""
    try:
        import owlrl
    except ImportError:
        return ["owlrl not installed — consistency not checked"]
    closed = Graph()
    for triple in g:
        closed.add(triple)
    return _closure_problems(closed, "ontology")


def check_data_consistency(dataset: Path, modules: Graph | None = None) -> list[str]:
    """Is a released dataset consistent with the ontology under OWL 2 RL?

    This is where the disjointness axioms earn their place. Declaring that a
    node cannot be both a Transaction and a CallEvent is only worth asserting
    if something checks it against data an eleven-projection generator
    actually produced. Closing ontology plus the released sample takes a few
    seconds, so it runs in the suite rather than on demand.
    """
    from rdflib import Dataset

    ds = Dataset()
    ds.parse(str(dataset), format="nquads")
    data = Graph()
    for quad in ds.quads((None, None, None, None)):
        data.add(quad[:3])
    return check_graph_consistency(data, modules)


def check_graph_consistency(data: Graph, modules: Graph | None = None) -> list[str]:
    """OWL 2 RL closure of ontology plus `data`; one message per owlrl clash, owl:Nothing node and sameAs/differentFrom clash."""
    try:
        import owlrl
    except ImportError:
        return ["owlrl not installed — data consistency not checked"]
    import logging

    # owlrl's xsd:gMonthDay converter prepends a year to the lexical form,
    # turning the correct "--08-19" into "2008---08-19" and logging a
    # traceback. The literal is valid; the converter is not. Silenced so a
    # real problem is not lost in the noise.
    logging.getLogger("rdflib.term").setLevel(logging.CRITICAL)

    g = Graph()
    for triple in (modules if modules is not None else load()):
        g.add(triple)
    for triple in data:
        g.add(triple)
    problems = _closure_problems(g, "dataset")
    clashes = sorted({tuple(sorted((str(a), str(b)))) for a, _, b in g.triples((None, OWL.differentFrom, None))
                      if (a, OWL.sameAs, b) in g and a != b})
    return problems + [f"sameAs/differentFrom clash: {a} / {b}" for a, b in clashes]


def reuse_entailment(dataset: Path, modules: Graph | None = None) -> dict[str, dict]:
    """What a reasoner adds in reused vocabularies, from a released dataset.

    The honest objection to a "reuse-first" claim is the term count: this
    vocabulary emits more custom properties than schema.org ones. The answer is
    not to duplicate triples in the data but to align the custom terms, so a
    consumer running a reasoner gets the standard statements for free. That is
    only worth claiming if it is measured, which is what this does: close
    ontology plus data, then count the triples in reused namespaces that were
    *not* asserted.
    """
    try:
        import owlrl
    except ImportError:
        return {}
    import logging

    from rdflib import Dataset

    logging.getLogger("rdflib.term").setLevel(logging.CRITICAL)
    g = Graph()
    for triple in (modules if modules is not None else load()):
        g.add(triple)
    ds = Dataset()
    ds.parse(str(dataset), format="nquads")
    for quad in ds.quads((None, None, None, None)):
        g.add(quad[:3])
    asserted = set(g)
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics, axiomatic_triples=False,
                           datatype_axioms=False).expand(g)

    namespaces = {"https://schema.org/": "schema",
                  "http://rdfs.org/sioc/ns#": "sioc",
                  "http://www.w3.org/2006/time#": "time",
                  "http://xmlns.com/foaf/0.1/": "foaf",
                  "http://purl.org/dc/terms/": "dcterms",
                  "http://www.w3.org/ns/prov#": "prov",
                  "http://www.w3.org/ns/sosa/": "sosa",
                  "http://hl7.org/fhir/": "fhir"}

    def which(node) -> str | None:
        s = str(node)
        for iri, pfx in namespaces.items():
            if s.startswith(iri):
                return pfx
        return None

    out: dict[str, dict] = {p: {"properties": 0, "classes": 0}
                            for p in namespaces.values()}
    for triple in g:
        if triple in asserted:
            continue
        s, pred, o = triple
        pfx = which(pred)
        if pfx:
            out[pfx]["properties"] += 1
        if pred == RDF.type and isinstance(o, URIRef):
            pfx2 = which(o)
            if pfx2:
                out[pfx2]["classes"] += 1
    return {k: v for k, v in out.items() if v["properties"] or v["classes"]}


#: Properties of an anonymous class expression whose values are further
#: terms or expressions the checker must follow.
_EXPRESSION_LINKS = (OWL.unionOf, OWL.intersectionOf, OWL.complementOf,
                     OWL.onProperty, OWL.someValuesFrom, OWL.allValuesFrom,
                     OWL.onClass, OWL.onDataRange)


def _expression_iris(g: Graph, node, seen: set | None = None):
    """Every IRI named by ``node``, descending into anonymous class
    expressions (unionOf / intersectionOf lists, complements, restrictions)."""
    if isinstance(node, URIRef):
        yield node
        return
    seen = set() if seen is None else seen
    if node in seen:
        return
    seen.add(node)
    for link in _EXPRESSION_LINKS:
        for value in g.objects(node, link):
            if link in (OWL.unionOf, OWL.intersectionOf):
                for member in Collection(g, value):
                    yield from _expression_iris(g, member, seen)
            else:
                yield from _expression_iris(g, value, seen)


def check_typed_references(g: Graph) -> list[str]:
    """Every term an axiom points at must have a type in the ontology.

    Anonymous class expressions are followed: a ``owl:unionOf`` domain or an
    ``owl:someValuesFrom`` filler names terms exactly as a plain IRI does.
    """
    typed = {str(s) for s in g.subjects(RDF.type, None)}
    problems = []
    for pred in REFERENCING:
        for s, _, o in g.triples((None, pred, None)):
            for target in _expression_iris(g, o):
                iri = str(target)
                if iri.startswith(EXEMPT_PREFIXES) or iri in typed:
                    continue
                problems.append(f"{_short(s)} {pred.split('#')[-1].split('/')[-1]} "
                                f"{_short(iri)} — target has no type (OOPS! P34/P35)")
    return sorted(set(problems))


def _short(iri) -> str:
    s = str(iri)
    for ns, pfx in (("https://w3id.org/synthpkg/config/", "pkgc:"),
                    ("https://w3id.org/synthpkg/", "synthpkg:"),
                    ("https://schema.org/", "schema:"),
                    ("http://hl7.org/fhir/", "fhir:"),
                    ("http://www.w3.org/ns/sosa/", "sosa:"),
                    ("http://xmlns.com/foaf/0.1/", "foaf:"),
                    ("http://purl.org/dc/terms/", "dcterms:")):
        if s.startswith(ns):
            return pfx + s[len(ns):]
    return s


def resolve_imports(g: Graph) -> Graph:
    """Merge `owl:imports` from local files and drop the import triples.

    OOPS! fetches an ontology's imports, and `https://w3id.org/synthpkg/`
    does not resolve yet — so the service answered with an error envelope for
    both modules that import it, and neither could be scanned at all. That is a
    concrete cost of the unregistered namespace, not a cosmetic one. Resolving
    the imports from disk lets the scan see the same axioms a consumer would
    see once the PURL is live.
    """
    merged = Graph()
    for triple in g:
        merged.add(triple)
    for s, _p, o in list(g.triples((None, OWL.imports, None))):
        rel = IMPORTABLE.get(str(o))
        if rel:
            merged.parse(str(REPO / rel), format="turtle")
        merged.remove((s, OWL.imports, o))
    return merged


def run_oops(g: Graph, raw_out: Path | None = None) -> list[tuple[str, str, str, str]]:
    """(importance, code, name, affected) from the OOPS! REST service.

    ``raw_out``: where to write the service's raw XML answer, so a reviewer can
    read the per-element detail. An error envelope is never written.
    """
    body = OOPS_REQUEST.format(rdf=resolve_imports(g).serialize(format="xml"))
    req = urllib.request.Request(
        OOPS_ENDPOINT, data=body.encode("utf-8"),
        headers={"Content-Type": "application/xml"}, method="POST")
    with urllib.request.urlopen(req, timeout=180) as resp:
        xml = resp.read().decode("utf-8", errors="replace")
    # The service answers HTTP 200 with an error envelope when it cannot
    # process the ontology. Returning an empty pitfall list for that is a
    # false green of exactly the kind this script exists to prevent.
    if "unexpected_error" in xml or "OOPSResponse" not in xml:
        raise OSError("OOPS! returned an error envelope rather than a report: "
                      + re.sub(r"\s+", " ", xml)[:200])
    if raw_out is not None:
        raw_out.parent.mkdir(parents=True, exist_ok=True)
        raw_out.write_text(xml, encoding="utf-8")
    out = []
    for block in re.findall(r"<oops:Pitfall>(.*?)</oops:Pitfall>", xml, re.S):
        def field(tag: str) -> str:
            m = re.search(rf"<oops:{tag}>(.*?)</oops:{tag}>", block, re.S)
            return m.group(1).strip() if m else ""
        out.append((field("Importance"), field("Code"), field("Name"),
                    field("NumberAffectedElements")))
    order = {"Critical": 0, "Important": 1, "Minor": 2}
    return sorted(out, key=lambda r: (order.get(r[0], 9), r[1]))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--oops", action="store_true", help="also run the OOPS! scan")
    ap.add_argument("--entailment", action="store_true",
                    help="report what a reasoner adds in reused vocabularies")
    ap.add_argument("--dataset", type=Path,
                    default=REPO / "examples" / "dataset.nq",
                    help="dataset to check for consistency with the ontology")
    ap.add_argument("--out-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    g = load()
    print(f"loaded {len(g)} triples from {len(MODULES)} modules")

    failures = []
    incons = check_consistency(g)
    print(f"  consistency (OWL 2 RL): {'OK' if not incons else 'FAILED'}")
    failures += incons
    untyped = check_typed_references(g)
    print(f"  typed references      : {'OK' if not untyped else str(len(untyped)) + ' untyped'}")
    failures += untyped
    if args.dataset and args.dataset.exists():
        data = check_data_consistency(args.dataset, g)
        print(f"  data consistency      : {'OK' if not data else 'FAILED'} "
              f"({args.dataset.name})")
        failures += data
    for f in failures:
        print("    " + f)

    if args.entailment and args.dataset and args.dataset.exists():
        ent = reuse_entailment(args.dataset, g)
        print("  reuse by entailment (triples a reasoner adds, not asserted):")
        for pfx, counts in sorted(ent.items(), key=lambda kv: -kv[1]["properties"]):
            print(f"    {pfx + ':':<9} {counts['properties']:6d} property assertions, "
                  f"{counts['classes']:6d} class memberships")
        if args.out_dir:
            import csv as _csv
            args.out_dir.mkdir(parents=True, exist_ok=True)
            path = args.out_dir / "reuse_entailment.csv"
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = _csv.writer(f)
                w.writerow(["vocabulary", "entailed_property_assertions",
                            "entailed_class_memberships", "dataset"])
                for pfx, counts in sorted(ent.items()):
                    w.writerow([pfx, counts["properties"], counts["classes"],
                                args.dataset.name])
            print(f"  Wrote {path}")

    rows = []
    if args.oops:
        for rel in MODULES:
            module = Graph()
            module.parse(str(REPO / rel), format="turtle")
            try:
                stamp = date.today().isoformat()
                raw = (args.out_dir or REPO / "out" / "ontology-checks") / (
                    f"oops-{Path(rel).stem}-{stamp}.xml")
                found = run_oops(module, raw_out=raw)
            except OSError as exc:
                print(f"  OOPS! {Path(rel).name}: {exc}")
                failures.append(f"OOPS! scan failed for {rel}")
                continue
            print(f"  OOPS! {Path(rel).name}: {len(found)} pitfall types")
            for imp, code, name, n in found:
                print(f"    {imp:<10} {code:<5} {name[:60]:<60} {n}")
            rows += [(Path(rel).name, *r) for r in found]
            if any(r[0] == "Critical" for r in found):
                failures.append(f"OOPS! reports a Critical pitfall in {rel}")

    if args.out_dir and rows:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        path = args.out_dir / "ontology_quality.md"
        lines = ["# Ontology quality report", "",
                 f"- Modules: {', '.join(MODULES)}",
                 f"- Triples: {len(g)}",
                 f"- OWL 2 RL consistency: {'consistent' if not incons else 'INCONSISTENT'}",
                 f"- Untyped axiom targets: {len(untyped)}", "",
                 "## OOPS! pitfalls", "",
                 "| Module | Importance | Code | Pitfall | Affected |",
                 "|---|---|---|---|---:|"]
        lines += [f"| {m} | {i} | {c} | {n} | {a} |" for m, i, c, n, a in rows]
        lines += ["", "## Reading these counts", "",
                  "- **P11 (missing domain or range)** is inflated by design. This",
                  "  vocabulary declares every reused external term locally so the",
                  "  modules stay profile-checkable without importing eight upstream",
                  "  ontologies; those stubs carry no domain or range because their real",
                  "  definitions are upstream. Our own properties are covered.",
                  "- **P08 (missing annotations)** counts terms with no `rdfs:comment`.",
                  "  The remainder are extension points, which carry a `skos:note`",
                  "  saying what a downstream study would use them for, and the external",
                  "  stubs above.",
                  "- **P13 (inverse relationships)** is not pursued: the benchmark's",
                  "  queries traverse one direction, and asserting unused inverses would",
                  "  double the property count for no consumer.",
                  "- **`calibration.ttl` cannot be scanned.** OOPS! answers with an error",
                  "  envelope even for the module's header alone. It is a register of",
                  "  instance data over the `pkgc:` vocabulary rather than a vocabulary",
                  "  itself, which the service appears not to accept; its content is",
                  "  checked instead by `tests/test_calibration_register.py` and by",
                  "  SHACL.",
                  "- **Imports are resolved from disk before scanning.** OOPS! fetches an",
                  "  ontology's imports, and `https://w3id.org/synthpkg/` does not",
                  "  resolve yet, so both importing modules previously failed outright.",
                  "  That is a concrete cost of the unregistered namespace: without the",
                  "  workaround, two of three modules cannot be validated by standard",
                  "  tooling at all, and FOOPS! cannot score the vocabulary because it",
                  "  fetches by IRI."]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Wrote {path}")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
