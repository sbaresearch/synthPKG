"""Shared fixture: a tiny synthetic collection in the build_collections layout."""
from __future__ import annotations

import json

import pytest
from rdflib import RDF, Dataset, Literal, URIRef
from rdflib.namespace import XSD

from privpkg.namespaces import NAMED_GRAPHS

SCHEMA = "https://schema.org/"
PRIV = "https://w3id.org/synthpkg/"
DATA = "https://w3id.org/synthpkg/data/AT_student/"


def _persona(group_dir, pid: str, n_obs: int):
    ds = Dataset()
    obs = ds.graph(NAMED_GRAPHS["observed_pkg"])
    prv = ds.graph(NAMED_GRAPHS["private_truth"])
    ann = ds.graph(NAMED_GRAPHS["benchmark_annotations"])
    for i in range(n_obs):
        s = URIRef(f"{DATA}{pid}_tx_{i}")
        obs.add((s, RDF.type, URIRef(PRIV + "Transaction")))
        obs.add((s, URIRef(SCHEMA + "price"), Literal(i, datatype=XSD.integer)))
    prv.add((URIRef(DATA + pid), URIRef(SCHEMA + "streetAddress"), Literal("Secret 1")))
    ann.add((URIRef(DATA + "q1"), RDF.type, URIRef(PRIV + "BenchmarkQuestion")))
    p_dir = group_dir / pid
    p_dir.mkdir(parents=True)
    ds.serialize(p_dir / "persona.nq", format="nquads")
    obs.serialize(p_dir / "observed_pkg.ttl", format="turtle")
    prv.serialize(p_dir / "private_truth.ttl", format="turtle")
    (p_dir / "persona_card.ttl").write_text(
        f"<{DATA}{pid}> <https://w3id.org/llm-persona#hasBackstory> \"Secret story\" .\n")
    (p_dir / "source_projection.ttl").write_text("")
    return len(obs), len(prv), len(ann)


@pytest.fixture
def collection(tmp_path):
    root = tmp_path / "CT"
    counts = {}
    for grp, n in (("AT_retiree", 3), ("DE_student", 5)):
        g = root / "smoke" / grp
        counts[grp] = _persona(g, "persona_001", n)
        # the builder's QA gate report (the fixture has no questions)
        (g / "persona_001" / "qa_gate.json").write_text(json.dumps(
            {"asked": 0, "kept": 0, "dropped": [], "timeouts": []}))
        (g / "background_kg.ttl").write_text(
            f"<{DATA}org> <{SCHEMA}name> \"Org\" .\n")
    (root / "manifest.json").write_text(json.dumps({
        "collection": "CT", "version": "1.0", "llm_fallback": 1,
        "groups": {"smoke/AT_retiree": {"planned": 2, "built": 1, "llm_fallback": 1},
                   "smoke/DE_student": {"planned": 1, "built": 1, "llm_fallback": 0}},
    }))
    return root, counts
