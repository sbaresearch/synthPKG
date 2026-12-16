"""Every path the paper promises must exist in the release tree."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent

PROMISED = [
    "Makefile", "scripts/download_core.py", "scripts/reproduce.py", "scripts/combine_personas.py",
    "docs/EXTENDING.md", "docs/eval-reporting.md", "docs/w3id/index.html",
    "ontology/synthpkg.ttl", "ontology/background_kg.ttl", "ontology/calibration.ttl",
    "NOTICE", "LICENSE", "LICENSE-DATA", "CITATION.cff", "viewer", "queries/competency", "results/eval-r3",
]


@pytest.mark.parametrize("rel", PROMISED)
def test_paper_promised_path_exists(rel):
    assert (ROOT / rel).exists(), f"paper promises {rel}"


def test_makefile_has_reproduce_target():
    assert any(l.startswith("reproduce:") for l in (ROOT / "Makefile").read_text().splitlines())


def test_eight_competency_queries():
    names = {p.name for p in (ROOT / "queries/competency").glob("cq[1-8].rq")}
    assert names == {f"cq{i}.rq" for i in range(1, 9)}


def test_declared_vocabulary_counts_match_paper():
    pytest.importorskip("rdflib")
    from rdflib import OWL, RDF, RDFS, Graph
    g = Graph().parse(str(ROOT / "ontology/synthpkg.ttl"))
    ns = "https://w3id.org/synthpkg/"
    own = lambda ts: {s for t in ts for s in g.subjects(RDF.type, t) if str(s).startswith(ns)}
    assert len(own([OWL.Class, RDFS.Class])) == 62
    assert len(own([OWL.ObjectProperty]) | own([OWL.DatatypeProperty])) == 209


def test_archetypes_locales_private_predicates_match_paper():
    cfg = yaml.safe_load((ROOT / "privpkg/config/generation.yaml").read_text())
    assert len(cfg["archetypes"]) == 12
    assert len(list((ROOT / "privpkg/config/locales").glob("*.yaml"))) == 5
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES
    assert len(PRIVATE_ONLY_PREDICATES) == 52
