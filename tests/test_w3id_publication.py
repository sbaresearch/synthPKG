"""What the namespace IRI would serve must be what the data uses.

Every generated triple names https://w3id.org/synthpkg/. The file served
there is a copy in docs/w3id/, and a copy drifts silently: it was an older
ontology than ontology/synthpkg.ttl until 2026-09-20. A consumer
dereferencing the namespace would have received a vocabulary missing the terms
the dataset actually uses.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import sync_w3id  # noqa: E402


def test_published_copies_match_the_ontologies():
    diffs = sync_w3id.differences()
    assert diffs == [], (
        "docs/w3id/ is out of date - run .venv/bin/python scripts/sync_w3id.py\n  "
        + "\n  ".join(diffs))


def documents_ontology(html: str) -> bool:
    """A page that documents the ontology has a classes section and a known term."""
    return 'id="classes"' in html and "hasTransaction" in html


def test_index_html_documents_classes_and_properties():
    """The page served at the namespace IRI documents the ontology, not just the SKOS scheme."""
    assert documents_ontology((REPO / "docs" / "w3id" / "index.html").read_text(encoding="utf-8"))


def test_index_html_lists_every_declared_class_and_property():
    """F1: the generated page names every class and property the core module declares."""
    import vocab_closure
    html = (REPO / "docs" / "w3id" / "index.html").read_text(encoding="utf-8")
    declared, _ = vocab_closure.declared_terms(REPO)
    core = vocab_closure.PRIVPKG_NS
    wanted = sorted(
        iri[len(core):] for iri, types in declared.items()
        if iri.startswith(core) and not iri.startswith(vocab_closure.CONFIG_NS)
        and ("Class" in types or types & vocab_closure.OWL_PROPERTY_TYPES))
    assert len(wanted) > 250
    missing = [t for t in wanted if t not in html]
    assert missing == [], f"index.html does not list {len(missing)} declared terms, e.g. {missing[:5]}; run sync_w3id.py --docs"


def test_documents_ontology_rejects_a_skos_only_page_and_accepts_an_owl_page():
    assert not documents_ontology('<section id="concepts"></section>')
    assert documents_ontology('<section id="classes"><a>hasTransaction</a></section>')
