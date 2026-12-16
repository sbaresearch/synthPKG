"""ESWC ontology loader: the released module set plus the relationship terms, without touching artifact code."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import rdflib

REPO = Path(__file__).resolve().parents[2]
REL_TERMS = REPO / "ontology/external/bio-rel-terms.ttl"
LLMP_ONTOLOGY = "ontology/external/llmp/llmp-ontology.ttl"
_CACHE: rdflib.Graph | None = None


def _ontology_quality():
    """scripts/ is not a package: load ontology_quality by path."""
    spec = importlib.util.spec_from_file_location("ontology_quality", REPO / "scripts" / "ontology_quality.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ontology_modules() -> rdflib.Graph:
    """Bench, config, calibration and LLMP ontologies (read via the artifact's own loader) plus rel: terms.
    Loaded once; callers must not mutate it."""
    global _CACHE
    if _CACHE is None:
        g = _ontology_quality().load()
        g.parse(str(REPO / LLMP_ONTOLOGY), format="turtle")
        g.parse(str(REL_TERMS), format="turtle")
        _CACHE = g
    return _CACHE
