"""Public background knowledge graph: medication → condition, specialty → condition.

The background graph is the one input that asserts things about the *world*
rather than parameterising the generator: a medication indicates a condition, a
specialty treats it, a condition has a SNOMED code. So it is RDF, it is a
required input (``ontology/background_kg.ttl``, or the path in
``SYNTHPKG_BACKGROUND_KG``), and it can be replaced by a real SNOMED/RxNorm
fragment without touching the configuration.

``generation.yaml`` names a condition by its SNOMED code and supplies sampling
parameters only; the label, the medication and the treating specialty are
resolved from this graph at configuration load (``config/background_facts.py``).
There is therefore no "derive it from the configuration" path: the
configuration has nothing to derive it from. Until 2026-09-20 one existed and
was unreachable -- config loading already failed without the file -- and it
reconstructed the graph from values that had themselves been read out of it.

:func:`check_background_coverage` verifies that every configured condition is
actually present, so a partial replacement file fails loudly rather than
producing personas with an empty medication label and an unanswerable CQ6.
"""
import os
from pathlib import Path

from rdflib import Graph, RDF, SKOS

from privpkg.namespaces import BACKGROUND, PRIVPKG
from privpkg.fhir_coding import relabel_codings
from privpkg.config.background_facts import condition_facts  # re-export
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG

DEFAULT_BACKGROUND_TTL = (Path(__file__).resolve().parents[2]
                          / "ontology" / "background_kg.ttl")

__all__ = ["condition_facts", "background_source", "check_background_coverage",
           "add_background_knowledge", "DEFAULT_BACKGROUND_TTL"]


def background_source() -> Path | None:
    """The RDF background file to use, or None if none is configured."""
    env = os.environ.get("SYNTHPKG_BACKGROUND_KG")
    if env:
        return Path(env)
    return DEFAULT_BACKGROUND_TTL if DEFAULT_BACKGROUND_TTL.exists() else None


def check_background_coverage(g: Graph) -> list[str]:
    """Conditions declared in generation.yaml but absent from the graph."""
    missing = []
    for name, profile in DEFAULT_GEN_CONFIG.health.get("conditions", {}).items():
        cond = BACKGROUND[f"condition_{profile['snomed']}"]
        rx = BACKGROUND[profile["rx_code"]]
        if (cond, RDF.type, SKOS.Concept) not in g:
            missing.append(f"{name}: condition_{profile['snomed']} absent")
        elif (rx, PRIVPKG["indicatesCondition"], cond) not in g:
            missing.append(f"{name}: {profile['rx_code']} has no indicatesCondition link")
    return missing


def add_background_knowledge(g: Graph, *, source: Path | None = None) -> str:
    """Populate the background graph; returns a label naming the source used.

    Raises if the file is absent or does not cover every configured condition:
    a silent gap here would quietly weaken CQ6 and every inference path that
    runs through a medication.
    """
    src = source or background_source()
    if src is None or not Path(src).exists():
        raise FileNotFoundError(
            "background knowledge file not found; it is a required input "
            "(ontology/background_kg.ttl or $SYNTHPKG_BACKGROUND_KG)")
    g.parse(str(src), format="turtle")
    relabel_codings(g)          # the file's anonymous blank nodes would otherwise be relabelled at random per run
    missing = check_background_coverage(g)
    if missing:
        raise ValueError(
            f"background KG {src} does not cover every configured condition:\n  "
            + "\n  ".join(missing))
    return f"file:{Path(src).name}"
