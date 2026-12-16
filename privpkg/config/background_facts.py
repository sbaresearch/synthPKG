"""Read world facts about conditions from the background knowledge graph.

Deliberately free of any dependency on the generation configuration: the
configuration resolves its condition profiles through this module, so importing
the config from here would create a cycle. Keeping it standalone is also the
honest structure --- these facts do not depend on how the generator is
parameterised.
"""
from __future__ import annotations

import os
from pathlib import Path

from rdflib import Graph, RDF, RDFS, SKOS

from privpkg.fhir_coding import coding_code
from privpkg.namespaces import PRIVPKG, SCHEMA

REPO = Path(__file__).resolve().parents[2]
DEFAULT_BACKGROUND_TTL = REPO / "ontology" / "background_kg.ttl"


def background_source() -> Path | None:
    """The RDF background file to use."""
    env = os.environ.get("SYNTHPKG_BACKGROUND_KG")
    if env:
        return Path(env)
    return DEFAULT_BACKGROUND_TTL if DEFAULT_BACKGROUND_TTL.exists() else None


def condition_facts(source: Path | None = None) -> dict[str, dict]:
    """``{snomed: {label, rx_code, rx_label, drugs, specialty}}`` from the graph.

    ``drugs`` maps the code of every medication that indicates the condition to its label; ``rx_code`` and
    ``rx_label`` name that medication when it is the only one (else they are empty and the configuration
    names the drug it prescribes).

    These are assertions about the world -- a SNOMED code, the medication that
    indicates a condition, the treating specialty -- so the RDF file is their
    single source. ``generation.yaml`` references a condition by SNOMED code
    and supplies only sampling parameters. Before 2026-09-17 both files stated
    them: two places to edit, two places to be wrong.
    """
    src = source or background_source()
    if src is None or not Path(src).exists():
        raise FileNotFoundError(
            "background knowledge file not found; it is a required input "
            "(ontology/background_kg.ttl or $SYNTHPKG_BACKGROUND_KG)")
    g = Graph()
    g.parse(str(src), format="turtle")

    out: dict[str, dict] = {}
    for cond in g.subjects(RDF.type, SKOS.Concept):
        code = coding_code(g, cond)
        if code is None:
            continue
        labels = [str(o) for o in g.objects(cond, RDFS.label)]
        entry = {"label": labels[0] if labels else "",
                 "rx_code": "", "rx_label": "", "drugs": {}, "specialty": ""}
        for rx in g.subjects(PRIVPKG["indicatesCondition"], cond):
            full = [str(o) for o in g.objects(rx, SCHEMA["name"])]
            short = [str(o) for o in g.objects(rx, RDFS.label)]
            entry["drugs"][str(rx).rsplit("/", 1)[-1]] = full[0] if full else (short[0] if short else "")
        if len(entry["drugs"]) == 1:
            entry["rx_code"], entry["rx_label"] = next(iter(entry["drugs"].items()))
        for spec in g.subjects(PRIVPKG["associatedConditionCategory"], cond):
            entry["specialty"] = str(spec).rsplit("/", 1)[-1]
        out[code] = entry
    return out
