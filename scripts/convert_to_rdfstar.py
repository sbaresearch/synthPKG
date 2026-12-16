#!/usr/bin/env python3
"""Convert N-ary temporal nodes in a SynthPKG dataset.nq to RDF* (Turtle-star).

Reads a generated dataset.nq (or observed_pkg.ttl + private_truth.ttl) and emits
a companion .ttls file where N-ary intermediate nodes are replaced by embedded
triple annotations using the RDF* << >> syntax.

Patterns converted
------------------
  schema:EmployeeRole   :: person → worksFor → org
      annotations: roleName, startDate, endDate, phaseOrdinal

  synthpkg:HousingPhase  :: person → schema:addressLocality → city_literal
      annotations: housingTenure, startDate, endDate

  synthpkg:EducationPhase :: person → synthpkg:enrolledAt → institution_literal
      annotations: educationLevel, degreeField, degreeAwarded, startDate, endDate

  synthpkg:RelationshipStatus :: person → synthpkg:relationshipStatus → value_literal
      annotations: startDate, endDate

  synthpkg:ConditionPhase :: condition → synthpkg:conditionStatus → status_literal
      (person → synthpkg:hasCondition → condition is kept as the base triple context)
      annotations: phaseOrdinal, startDate, endDate

The source .nq file is NOT modified — this produces an additional representation
for use cases requiring compact temporal statements.

Usage
-----
  .venv/bin/python scripts/convert_to_rdfstar.py PATH/dataset.nq
  .venv/bin/python scripts/convert_to_rdfstar.py PATH/dataset.nq --out PATH/rdfstar.ttls
  .venv/bin/python scripts/convert_to_rdfstar.py PATH/observed_pkg.ttl PATH/private_truth.ttl
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rdflib import ConjunctiveGraph, Graph, Literal, RDF, URIRef, XSD
from rdflib.namespace import Namespace

# ── Namespace prefixes ─────────────────────────────────────────────────────────

PRIVPKG = Namespace("https://w3id.org/synthpkg/")
LLMP    = Namespace("https://w3id.org/llm-persona#")
SCHEMA  = Namespace("https://schema.org/")
FHIR    = Namespace("http://hl7.org/fhir/")
TIME    = Namespace("http://www.w3.org/2006/time#")

_PREFIXES = {
    "synthpkg": str(PRIVPKG),
    "schema":  str(SCHEMA),
    "fhir":    str(FHIR),
    "time":    str(TIME),
    "xsd":     str(XSD),
    "rdf":     str(RDF),
}


def _shorten(uri: str) -> str:
    """Return a prefixed name or a full URI reference."""
    for prefix, ns in _PREFIXES.items():
        if uri.startswith(ns):
            return f"{prefix}:{uri[len(ns):]}"
    return f"<{uri}>"


def _term(term) -> str:
    """Serialize an RDF term to Turtle-star notation."""
    if isinstance(term, URIRef):
        return _shorten(str(term))
    if isinstance(term, Literal):
        if term.language:
            return f'"{term}"@{term.language}'
        dt = str(term.datatype or "")
        if dt == str(XSD.string) or not dt:
            return f'"{term}"'
        if dt == str(XSD.integer):
            return str(int(term))
        if dt == str(XSD.decimal) or dt == str(XSD.float):
            return str(float(term))
        if dt == str(XSD.boolean):
            return "true" if str(term).lower() in ("true", "1") else "false"
        return f'"{term}"^^{_shorten(dt)}'
    return f'"{term}"'


def _embedded(s, p, o) -> str:
    return f"<< {_term(s)} {_term(p)} {_term(o)} >>"


# ── Pattern converters ────────────────────────────────────────────────────────

def _convert_employee_roles(g: Graph, out: list[str]) -> int:
    """schema:EmployeeRole → << person schema:worksFor org >> annotations."""
    converted = 0
    for role_node in g.subjects(RDF.type, SCHEMA["EmployeeRole"]):
        persons = list(g.subjects(PRIVPKG["hasEmploymentRole"], role_node))
        orgs    = list(g.objects(role_node, SCHEMA["worksFor"]))
        if not persons or not orgs:
            continue
        person, org = persons[0], orgs[0]
        embedded = _embedded(person, SCHEMA["worksFor"], org)
        lines = [f"{embedded}"]
        annots = []
        for pred, local in [
            (SCHEMA["roleName"],        None),
            (SCHEMA["startDate"],       None),
            (SCHEMA["endDate"],         None),
            (PRIVPKG["phaseOrdinal"],   None),
        ]:
            vals = list(g.objects(role_node, pred))
            if vals:
                annots.append(f"    {_shorten(str(pred))} {_term(vals[0])}")
        lines.append(" ;\n".join(annots) + " .")
        out.append("\n".join(lines))
        converted += 1
    return converted


def _convert_housing_phases(g: Graph, out: list[str]) -> int:
    """synthpkg:HousingPhase → << person schema:addressLocality city >> annotations."""
    converted = 0
    for h_node in g.subjects(RDF.type, PRIVPKG["HousingPhase"]):
        persons = list(g.subjects(LLMP["hasResidenceEvent"], h_node))
        cities  = list(g.objects(h_node, SCHEMA["addressLocality"]))
        if not persons or not cities:
            continue
        person, city = persons[0], cities[0]
        embedded = _embedded(person, SCHEMA["addressLocality"], city)
        lines = [f"{embedded}"]
        annots = []
        for pred in [PRIVPKG["housingTenure"], SCHEMA["startDate"], SCHEMA["endDate"]]:
            vals = list(g.objects(h_node, pred))
            if vals:
                annots.append(f"    {_shorten(str(pred))} {_term(vals[0])}")
        lines.append(" ;\n".join(annots) + " .")
        out.append("\n".join(lines))
        converted += 1
    return converted


def _convert_education_phases(g: Graph, out: list[str]) -> int:
    """synthpkg:EducationPhase → << person synthpkg:enrolledAt institution >> annotations."""
    converted = 0
    for e_node in g.subjects(RDF.type, PRIVPKG["EducationPhase"]):
        persons  = list(g.subjects(LLMP["hasEducationTrainingEvent"], e_node))
        instits  = list(g.objects(e_node, SCHEMA["provider"]))
        if not persons:
            continue
        person = persons[0]
        # If no institution literal, use a blank label
        institution = instits[0] if instits else Literal("unknown")
        embedded = _embedded(person, PRIVPKG["enrolledAt"], institution)
        lines = [f"{embedded}"]
        annots = []
        for pred in [
            PRIVPKG["educationLevel"],
            PRIVPKG["degreeField"],
            PRIVPKG["degreeAwarded"],
            SCHEMA["startDate"],
            SCHEMA["endDate"],
        ]:
            vals = list(g.objects(e_node, pred))
            if vals:
                annots.append(f"    {_shorten(str(pred))} {_term(vals[0])}")
        lines.append(" ;\n".join(annots) + " .")
        out.append("\n".join(lines))
        converted += 1
    return converted


def _convert_relationship_status(g: Graph, out: list[str]) -> int:
    """synthpkg:RelationshipStatus → << person synthpkg:relationshipStatus value >> annotations."""
    converted = 0
    for rs_node in g.subjects(RDF.type, PRIVPKG["RelationshipStatus"]):
        persons = list(g.subjects(LLMP["hasRelationshipEvent"], rs_node))
        values  = list(g.objects(rs_node, PRIVPKG["relationshipStatusValue"]))
        if not persons or not values:
            continue
        person, value = persons[0], values[0]
        embedded = _embedded(person, PRIVPKG["relationshipStatus"], value)
        lines = [f"{embedded}"]
        annots = []
        for pred in [SCHEMA["startDate"], SCHEMA["endDate"]]:
            vals = list(g.objects(rs_node, pred))
            if vals:
                annots.append(f"    {_shorten(str(pred))} {_term(vals[0])}")
        lines.append(" ;\n".join(annots) + " .")
        out.append("\n".join(lines))
        converted += 1
    return converted


def _convert_condition_phases(g: Graph, out: list[str]) -> int:
    """synthpkg:ConditionPhase → << condition synthpkg:conditionPhaseOrdinal ordinal >> annotations.

    Phases are grouped by their parent condition and assigned sequential ordinals
    so that each embedded triple << condition synthpkg:conditionPhaseOrdinal N >> is unique.
    Sorted by startDate within each condition so ordinals respect chronological order.
    """
    from collections import defaultdict

    # Group phases by condition node
    by_condition: dict = defaultdict(list)
    for cp_node in g.subjects(RDF.type, PRIVPKG["ConditionPhase"]):
        conditions = list(g.subjects(PRIVPKG["hasConditionPhase"], cp_node))
        if not conditions:
            continue
        starts = list(g.objects(cp_node, SCHEMA["startDate"]))
        sort_key = str(starts[0]) if starts else ""
        by_condition[conditions[0]].append((sort_key, cp_node))

    converted = 0
    for condition, phase_pairs in sorted(by_condition.items(), key=lambda x: str(x[0])):
        phase_pairs.sort(key=lambda x: x[0])  # chronological within condition
        for ordinal, (_, cp_node) in enumerate(phase_pairs):
            embedded = _embedded(condition, PRIVPKG["conditionPhaseOrdinal"],
                                 Literal(ordinal, datatype=XSD.integer))
            lines = [f"{embedded}"]
            annots = []
            for pred in [
                PRIVPKG["conditionStatus"],
                SCHEMA["startDate"],
                SCHEMA["endDate"],
            ]:
                vals = list(g.objects(cp_node, pred))
                if vals:
                    annots.append(f"    {_shorten(str(pred))} {_term(vals[0])}")
            lines.append(" ;\n".join(annots) + " .")
            out.append("\n".join(lines))
            converted += 1
    return converted


# ── Main ──────────────────────────────────────────────────────────────────────

def convert(input_paths: list[Path], out_path: Path) -> None:
    # Load all input files into a single flat graph for querying
    g = Graph()
    for p in input_paths:
        fmt = "nquads" if p.suffix == ".nq" else "turtle"
        if fmt == "nquads":
            cg = ConjunctiveGraph()
            cg.parse(str(p), format="nquads")
            for ctx in cg.contexts():
                for triple in ctx:
                    g.add(triple)
        else:
            g.parse(str(p), format="turtle")

    print(f"Loaded {len(g):,} triples from {[str(p) for p in input_paths]}", file=sys.stderr)

    out_parts: list[str] = []

    # ── Prefix block ──────────────────────────────────────────────────────────
    for prefix, ns in _PREFIXES.items():
        out_parts.append(f"@prefix {prefix}: <{ns}> .")
    out_parts.append("")

    # ── Conversions ───────────────────────────────────────────────────────────
    counts = {}
    for label, converter in [
        ("EmployeeRole",        _convert_employee_roles),
        ("HousingPhase",        _convert_housing_phases),
        ("EducationPhase",      _convert_education_phases),
        ("RelationshipStatus",  _convert_relationship_status),
        ("ConditionPhase",      _convert_condition_phases),
    ]:
        section: list[str] = []
        n = converter(g, section)
        counts[label] = n
        if section:
            out_parts.append(f"# ── {label} ({n}) " + "─" * max(0, 50 - len(label)) + "\n")
            out_parts.extend(section)
            out_parts.append("")

    out_path.write_text("\n".join(out_parts), encoding="utf-8")
    total = sum(counts.values())
    print(f"Wrote {total} embedded-triple blocks to {out_path}", file=sys.stderr)
    for label, n in counts.items():
        print(f"  {label:22s}: {n}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", type=Path,
                    help="Input file(s): dataset.nq, observed_pkg.ttl, private_truth.ttl")
    ap.add_argument("--out", type=Path, default=None,
                    help="Output path (default: <first_input_stem>.ttls next to input)")
    args = ap.parse_args()

    inputs = [p for p in args.inputs if p.exists()]
    if not inputs:
        ap.error("No input files found.")

    out = args.out or inputs[0].with_suffix(".ttls")
    convert(inputs, out)


if __name__ == "__main__":
    main()
