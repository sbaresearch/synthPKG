#!/usr/bin/env python3
"""Copy the ontologies to the directory that w3id.org will serve.

`https://w3id.org/synthpkg/` is the IRI in every generated triple, so the
file served there is the definition a third party actually reads. It is a copy,
and a copy drifts: before 2026-09-20 `docs/w3id/synthpkg.ttl` was an older
ontology than `ontology/synthpkg.ttl`, which would have served a consumer
a vocabulary the data does not use.

Run this after changing an ontology; `tests/test_w3id_publication.py` fails
when the copies differ.

Usage:
    .venv/bin/python scripts/sync_w3id.py [--check] [--docs] [--widoco [--widoco-jar PATH]]
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DEFAULT_WIDOCO_JAR = REPO / "tools" / "widoco-1.4.26-jar-with-dependencies_JDK-17.jar"

#: source -> path under docs/w3id/ that w3id.org resolves to.
PUBLISHED = {
    "ontology/synthpkg.ttl": "synthpkg.ttl",
    "ontology/privpkg-config.ttl": "privpkg-config.ttl",
    "ontology/calibration.ttl": "calibration.ttl",
    "ontology/shapes.ttl": "shapes.ttl",
    "ontology/shapes-config.ttl": "shapes-config.ttl",
    "ontology/shapes-llmp-card.ttl": "shapes-llmp-card.ttl",
}


#: Human-readable documentation generated from a module by pyLODE.
GENERATED_DOCS = {
    "ontology/synthpkg.ttl": "index.html",
    "ontology/privpkg-config.ttl": "config.html",
}


def _pylode_source(src: Path, tmp: Path) -> Path:
    """Copy of `src` in which the archetype scheme is not typed skos:ConceptScheme.

    pyLODE (profile ontpub) merges the titles of every owl:Ontology and every
    skos:ConceptScheme in the file, so the scheme's rdfs:label was appended to the
    ontology title (`<h1>...OntologyPersona Archetype Scheme</h1>`). Only this
    temporary copy is altered; the published ontology keeps the ConceptScheme.
    """
    from rdflib import Graph, RDF
    from rdflib.namespace import SKOS
    g = Graph().parse(src)
    g.remove((None, RDF.type, SKOS.ConceptScheme))
    out = tmp / src.name
    g.serialize(out, format="turtle")
    return out


#: owl:imports target that upstream never published (404); keep it in the ontology
#: but show it as plain text in the generated docs.
UNPUBLISHED_IMPORT = "https://w3id.org/llm-persona/0.1.1"


def _unlink_import(html_path: Path) -> None:
    """Replace <a href=UNPUBLISHED_IMPORT>text</a> by <code>text</code> (not clickable)."""
    html = html_path.read_text(encoding="utf-8")
    html = re.sub(r'<a\s[^>]*href="%s"[^>]*>(.*?)</a>' % re.escape(UNPUBLISHED_IMPORT),
                  r"<code>\1</code>", html, flags=re.S)
    html_path.write_text(html, encoding="utf-8")


#: Reuse note shown in the WIDOCO description (not stored as a triple in synthpkg.ttl).
EXTERNAL_PROPERTIES_NOTE = (
    "External properties (FOAF, schema.org, SKOS, PROV, LLMP) are reused as published, "
    "without adding domain or range axioms, to avoid ontology hijacking. Their usage within "
    "SynthPKG is constrained by SHACL shapes (<code>shapes.ttl</code>). Visualisations such as "
    "WebVOWL therefore show them attached to owl:Thing.")


def _add_external_note(html_path: Path) -> None:
    """Append EXTERNAL_PROPERTIES_NOTE to the WIDOCO description section."""
    html = html_path.read_text(encoding="utf-8")
    m = re.search(r'(<div id="description".*?</span>)(</div>)', html, flags=re.S)
    if m is None:
        raise SystemExit("WIDOCO description section not found")
    html = (html[:m.end(1)] + f"\n<p>{EXTERNAL_PROPERTIES_NOTE}</p>" + html[m.start(2):])
    html_path.write_text(html, encoding="utf-8")


def _link_widoco(html_path: Path) -> None:
    """Insert a relative link to the WIDOCO docs right after the pyLODE <h1>."""
    html = html_path.read_text(encoding="utf-8")
    link = ('<p class="widoco-link"><a href="widoco/index-en.html">'
            'Alternative documentation (WIDOCO)</a></p>')
    html = re.sub(r"(</h1>)", r"\1" + link, html, count=1)
    html_path.write_text(html, encoding="utf-8")


def build_docs() -> list[str]:
    """Regenerate the pyLODE documentation. Requires `pip install pylode`."""
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for src, dst in GENERATED_DOCS.items():
            target = REPO / "docs" / "w3id" / dst
            r = subprocess.run([sys.executable, "-m", "pylode",
                                str(_pylode_source(REPO / src, Path(tmp))),
                                "-p", "ontpub", "-o", str(target)],
                               capture_output=True, text=True)
            if r.returncode != 0:
                out.append(f"pylode failed for {src}: {r.stderr.strip()[:200]}")
                continue
            _unlink_import(target)
            if dst == "index.html":
                _link_widoco(target)
            out.append(f"  {src} -> docs/w3id/{dst}")
    return out


def build_widoco(jar: Path) -> list[str]:
    """Regenerate the WIDOCO documentation in docs/w3id/widoco/ (needs Java 17+)."""
    if not jar.is_file():
        return [f"WIDOCO jar not found: {jar} (see docs/MAINTENANCE.md)"]
    outdir = REPO / "docs" / "w3id" / "widoco"
    work = REPO / "tools" / "widoco-out"  # WIDOCO nests its output in <outFolder>/doc
    shutil.rmtree(work, ignore_errors=True)
    r = subprocess.run(["java", "-Xmx2g", "-jar", str(jar),
                        "-ontFile", str(REPO / "ontology/synthpkg.ttl"),
                        "-outFolder", str(work), "-rewriteAll",
                        "-getOntologyMetadata", "-webVowl", "-uniteSections",
                        "-lang", "en"], capture_output=True, text=True)
    if r.returncode != 0:
        return [f"widoco failed: {(r.stderr or r.stdout).strip()[-300:]}"]
    shutil.rmtree(outdir, ignore_errors=True)
    shutil.copytree(work / "doc", outdir)
    shutil.rmtree(work)
    _unlink_import(outdir / "index-en.html")
    _add_external_note(outdir / "index-en.html")
    return ["  ontology/synthpkg.ttl -> docs/w3id/widoco/index-en.html"]


def differences() -> list[str]:
    out = []
    for src, dst in PUBLISHED.items():
        s, d = REPO / src, REPO / "docs" / "w3id" / dst
        if not d.exists():
            out.append(f"{dst}: not published")
        elif s.read_bytes() != d.read_bytes():
            out.append(f"{dst}: differs from {src}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true",
                    help="report drift without copying")
    ap.add_argument("--docs", action="store_true",
                    help="also regenerate the pyLODE HTML documentation")
    ap.add_argument("--widoco", action="store_true",
                    help="also regenerate the WIDOCO documentation (needs a WIDOCO jar)")
    ap.add_argument("--widoco-jar", default=os.environ.get("WIDOCO_JAR", str(DEFAULT_WIDOCO_JAR)),
                    help="path to the WIDOCO jar-with-dependencies (default: $WIDOCO_JAR or tools/)")
    args = ap.parse_args(argv)

    diffs = differences()
    if args.check:
        for d in diffs:
            print("  " + d)
        print("w3id copies are current" if not diffs
              else f"{len(diffs)} file(s) out of date - run without --check")
        return 1 if diffs else 0

    (REPO / "docs" / "w3id").mkdir(parents=True, exist_ok=True)
    for src, dst in PUBLISHED.items():
        shutil.copyfile(REPO / src, REPO / "docs" / "w3id" / dst)
        print(f"  {src} -> docs/w3id/{dst}")
    if args.docs:
        for line in build_docs():
            print(line)
    if args.widoco:
        for line in build_widoco(Path(args.widoco_jar)):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
