import hashlib
import re
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace, RDF, RDFS, OWL

EXT = Path(__file__).resolve().parent.parent / "ontology" / "external"
LLMP_DIR = EXT / "llmp"
LLMP_FILES = [
    "llmp-ontology.ttl",
    "llmp-identity-skos.ttl",
    "llmp-behavior-skos.ttl",
    "llmp-cognitive-skos.ttl",
    "llmp-common-skos.ttl",
    "llmp-communication-skos.ttl",
]
LLMP = Namespace("https://w3id.org/llm-persona#")
BIO = Namespace("http://purl.org/vocab/bio/0.1/")
REL = Namespace("http://purl.org/vocab/relationship/")


@pytest.mark.parametrize("name", LLMP_FILES)
def test_vendored_files_parse(name):
    g = Graph().parse(LLMP_DIR / name, format="turtle")
    assert len(g) > 0


def test_ontology_version():
    g = Graph().parse(LLMP_DIR / "llmp-ontology.ttl", format="turtle")
    assert Literal("0.1.1") in set(g.objects(None, OWL.versionInfo))


def test_source_md_pins_commit():
    text = (LLMP_DIR / "SOURCE.md").read_text()
    assert re.search(r"\b[0-9a-f]{40}\b", text)
    assert "CC BY 4.0" in text


def test_vendored_files_match_recorded_hashes():
    """SOURCE.md records a SHA-256 per vendored file; any drift fails here."""
    recorded = dict(re.findall(r"\|\s*`([\w.-]+\.ttl)`\s*\|\s*`([0-9a-f]{64})`",
                               (LLMP_DIR / "SOURCE.md").read_text()))
    assert sorted(recorded) == sorted(LLMP_FILES)
    for name in LLMP_FILES:
        actual = hashlib.sha256((LLMP_DIR / name).read_bytes()).hexdigest()
        assert actual == recorded[name], f"{name} differs from the recorded upstream copy"


def test_bio_rel_terms_declare_used_terms():
    g = Graph().parse(EXT / "bio-rel-terms.ttl", format="turtle")
    classes = {BIO.Event, BIO.Birth, BIO.Position}
    props = {BIO.event, BIO.organization, BIO.date, REL.spouseOf, REL.childOf,
             REL.parentOf, REL.siblingOf, REL.friendOf, REL.mentorOf,
             REL.collaboratesWith, REL.lifePartnerOf, REL.lostContactWith}
    declared_classes = set(g.subjects(RDF.type, OWL.Class)) | set(g.subjects(RDF.type, RDFS.Class))
    declared_props = {s for t in (RDF.Property, OWL.ObjectProperty, OWL.DatatypeProperty)
                      for s in g.subjects(RDF.type, t)}
    assert classes <= declared_classes
    assert props <= declared_props
    assert (REL.lifePartnerOf, RDFS.subPropertyOf, LLMP.hasRelationship) in g
    for term in classes | props:
        assert list(g.objects(term, RDFS.isDefinedBy)), term
