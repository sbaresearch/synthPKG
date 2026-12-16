"""Competency-query coverage runner (`synthpkg cq-check`).

Executes every non-legacy ``.rq`` file in a query directory against the
released sample dataset (N-Quads, queried over the union of named graphs —
an rdflib Dataset with ``default_union=True``, the modern equivalent of
ConjunctiveGraph's span-all-contexts default; the queries additionally
address named graphs explicitly via GRAPH clauses) and reports, per query:

- ``executes``    — whether the query parsed and ran without error
- ``result_rows`` — number of solution rows (ASK counts as 1 row: the
                    boolean answer itself; this suite currently has none)
- ``join_type``   — the query's join characterization from a hardcoded
                    mapping (this is a *claim about the query's shape* for
                    the paper's coverage table, not something inferred from
                    the SPARQL text)

Honest semantics: ``executes = true`` only means the engine accepted and ran
the query; a query can execute and still return 0 rows (e.g. an inference
surface absent from a small sample). Both signals are therefore reported
separately. The ``legacy_14/`` subdirectory (pre-consolidation V1-V6
validation queries) is intentionally skipped — those target private truth or
benchmark infrastructure and are kept only for provenance.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

#: Hardcoded join-type characterization per query id (filename stem).
#: Unlisted variant files fall back to their base id (text before the first
#: underscore), so e.g. ``cq1_inventory`` inherits ``cq1``'s type.
JOIN_TYPES: dict[str, str] = {
    "cq1": "single-domain",
    "cq2": "name-resolution (label)",
    "cq2_entity": "identifier",
    "cq2_identifier_join": "identifier",
    "cq3": "structural-existence (temporal join)",
    "cq4": "structural-existence",
    "cq5": "before-after",
    "cq6": "inference",
    "cq7": "single-domain",
    "cq8": "derivation (provenance)",
}

#: Subdirectories under the query root that are provenance-only.
LEGACY_DIRS = frozenset({"legacy_14"})

CSV_COLUMNS = ["cq_id", "query_path", "executes", "result_rows", "join_type"]


@dataclass
class CQResult:
    """Outcome of one competency query against the dataset."""
    cq_id: str
    query_path: Path
    executes: bool
    result_rows: int
    join_type: str
    error: str | None = None


def join_type_for(cq_id: str) -> str:
    """Join type for a query id, falling back to its base id for variants."""
    if cq_id in JOIN_TYPES:
        return JOIN_TYPES[cq_id]
    base = cq_id.split("_", 1)[0]
    return JOIN_TYPES.get(base, "unknown")


def discover_queries(queries_dir: Path) -> list[Path]:
    """Non-legacy ``.rq`` files directly under `queries_dir`, sorted by name.

    Only the top level is scanned: subdirectories (``legacy_14/`` in
    particular) are provenance archives, not part of the coverage suite.
    """
    return sorted(
        p for p in queries_dir.glob("*.rq")
        if p.parent.name not in LEGACY_DIRS
    )


def load_dataset(dataset_path: Path):
    """Parse the N-Quads dataset into an rdflib Dataset (union semantics).

    ``default_union=True`` makes queries span the union of all named graphs
    (the modern equivalent of the deprecated ConjunctiveGraph default),
    which is what the CQ suite expects; the queries additionally select
    named graphs explicitly via GRAPH clauses.
    """
    from rdflib import Dataset

    ds = Dataset(default_union=True)
    ds.parse(str(dataset_path), format="nquads")
    return ds


def _count_rows(result) -> int:
    """Row count for a SPARQL result; an ASK's boolean answer counts as 1."""
    if result.type == "ASK":
        return 1
    return sum(1 for _ in result)


def run_suite(dataset_path: Path, queries_dir: Path) -> list[CQResult]:
    """Execute every non-legacy query and collect per-query outcomes.

    A query that raises (parse or evaluation error) is reported with
    ``executes=False`` and ``result_rows=0`` rather than aborting the suite,
    so the coverage table always has one row per query file.
    """
    graph = load_dataset(dataset_path)
    results: list[CQResult] = []
    for qpath in discover_queries(queries_dir):
        cq_id = qpath.stem
        try:
            res = graph.query(qpath.read_text(encoding="utf-8"))
            rows = _count_rows(res)
            results.append(CQResult(cq_id, qpath, True, rows,
                                    join_type_for(cq_id)))
        except Exception as exc:  # noqa: BLE001 — report, don't abort
            results.append(CQResult(cq_id, qpath, False, 0,
                                    join_type_for(cq_id), error=str(exc)))
    return results


def write_coverage_csv(results: list[CQResult], out_csv: Path) -> None:
    """Write the coverage table (one row per query file)."""
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_COLUMNS)
        for r in results:
            w.writerow([r.cq_id, str(r.query_path),
                        "true" if r.executes else "false",
                        r.result_rows, r.join_type])


def run_cq_check(dataset: Path, queries_dir: Path, out_dir: Path,
                 log=print) -> list[CQResult]:
    """Full cq-check run: execute suite, write CSV, print summary table."""
    if not dataset.exists():
        raise FileNotFoundError(f"dataset not found: {dataset}")
    if not queries_dir.is_dir():
        raise FileNotFoundError(f"queries directory not found: {queries_dir}")

    results = run_suite(dataset, queries_dir)
    out_csv = out_dir / "cq_coverage.csv"
    write_coverage_csv(results, out_csv)

    log(f"CQ coverage — {len(results)} queries against {dataset}")
    log(f"  {'cq_id':<22} {'executes':<9} {'rows':>6}  join_type")
    log("  " + "-" * 78)
    for r in results:
        log(f"  {r.cq_id:<22} {str(r.executes).lower():<9} "
            f"{r.result_rows:>6}  {r.join_type}")
        if r.error:
            log(f"    error: {r.error}")
    n_ok = sum(r.executes for r in results)
    log(f"\n  {n_ok}/{len(results)} queries execute; wrote {out_csv}")
    return results


# ── Per-persona coverage: empty answers classified as persona-dependent/defect ──

NON_EMPTY = "non-empty"
PERSONA_DEPENDENT = "persona-dependent"
DEFECT = "defect"

_PRIV = "https://w3id.org/synthpkg/"
_PREFIXES = (f"PREFIX synthpkg: <{_PRIV}> PREFIX schema: <https://schema.org/> "
             "PREFIX sosa: <http://www.w3.org/ns/sosa/> PREFIX fhir: <http://hl7.org/fhir/> "
             "PREFIX llmp: <https://w3id.org/llm-persona#> PREFIX prov: <http://www.w3.org/ns/prov#> ")

#: cq id -> (ASK pattern, reason the CQ is empty when the pattern does NOT hold).
#: The pattern is the data the CQ needs; when it holds yet the CQ is empty the
#: query (or generator) is at fault, so the case is a defect.
#: The workplace ?w is the persona's own business (the generator names it after the business,
#: whose organisation has the persona as schema:founder).
_OWN_BUSINESS = ('EXISTS { ?own schema:founder ?founder ; schema:name ?own_name . '
                 'FILTER(STR(?own_name) = STR(?wn)) }')


PRECONDITIONS: dict[str, tuple[str, str]] = {
    "cq1": ("?p llmp:hasFullName ?n", "persona has no profile"),
    "cq2": ("?i synthpkg:involvesEntity ?e", "no item involves a named entity"),
    "cq3": ("?p synthpkg:hasTrip ?t . ?t synthpkg:destination ?d ; synthpkg:travelDeparture ?a ; "
            "synthpkg:travelReturn ?r",
            "persona has no trips (no synthpkg:hasTrip with destination and dates)"),
    "cq4": ("?o sosa:hasFeatureOfInterest ?p",
            "persona has no sensor or lab observations"),
    "cq5": ("?p synthpkg:hasTransaction ?t . ?t synthpkg:incomeTransaction true",
            "persona has no income transactions (salary, pension, scholarship or invoice income)"),
    "cq6": ("?p synthpkg:hasMedication ?m . ?m fhir:code/fhir:coding ?c",
            "persona has no observed medication (no health condition under treatment)"),
    # A commuter = onsite/hybrid persona with a named employer workplace (a
    # self-employed persona's workplace is their own business and
    # students/retirees have none). Such a persona must have a route.
    "cq7": ('?p synthpkg:workMode ?wm . FILTER(?wm IN ("onsite", "hybrid")) '
            '?v synthpkg:visitedPlace ?w . FILTER(STRENDS(STR(?w), "_location_workplace")) '
            '?w schema:name ?wn . FILTER(NOT %s)' % _OWN_BUSINESS,
            "no employer workplace to commute to"),
    "cq8": ("{ ?p synthpkg:hasPrivateLifeEvent ?e } UNION { ?p synthpkg:hasCondition ?e }",
            "persona has no withheld life event or health condition to derive from"),
}


@dataclass
class PersonaCQ:
    """One CQ outcome on one persona, with its empty-answer classification."""
    cq_id: str
    executes: bool
    result_rows: int
    status: str            # NON_EMPTY | PERSONA_DEPENDENT | DEFECT
    reason: str = ""
    error: str | None = None


def classify_persona(graph, cq_id: str, rows: int) -> tuple[str, str]:
    """Classify one CQ outcome: non-empty, persona-dependent (input absent) or defect."""
    if rows > 0:
        return NON_EMPTY, ""
    pattern, reason = PRECONDITIONS.get(cq_id, (None, ""))
    if pattern is None:
        return DEFECT, "no precondition registered for this CQ"
    if graph.query(f"{_PREFIXES} ASK {{ {pattern} }}").askAnswer:
        if cq_id == "cq7":
            return DEFECT, ("onsite/hybrid persona with an employer workplace has no commute route "
                            "(workplace/home not geocoded, e.g. OSM load failure at generation)")
        return DEFECT, "required data present but the query returns no rows"
    if cq_id == "cq7":
        reason = _cq7_reason(graph)
    return PERSONA_DEPENDENT, reason


def _cq7_reason(graph) -> str:
    """Why a persona has no commute route, read from its own observed data."""
    wm = next((str(r[0]) for r in graph.query(
        f"{_PREFIXES} SELECT ?m WHERE {{ ?p synthpkg:workMode ?m }} LIMIT 1")), "unknown")
    if wm == "remote":
        return "workMode=remote: no commute"
    selfemp = graph.query(f'{_PREFIXES} ASK {{ ?w schema:name ?wn . FILTER(STRENDS(STR(?w), "_location_workplace") && {_OWN_BUSINESS}) }}').askAnswer
    if selfemp:
        return f"workMode={wm} but self-employed: home is the workplace, no commute route"
    return f"workMode={wm} but no employer workplace (student/retiree): no commute route"


def run_persona_coverage(dataset_path, queries_dir: Path,
                         background: Path | None = None) -> list[PersonaCQ]:
    """Run the base CQs (cq1..cq8) on one persona dataset; never raises on empty data.

    `background` is the group-level ``background_kg.ttl`` (CQ6 joins into
    graph:background_kg, which a per-persona ``persona.nq`` does not carry).
    """
    from rdflib import Dataset

    from privpkg.namespaces import NAMED_GRAPHS
    graph = dataset_path if isinstance(dataset_path, Dataset) else load_dataset(dataset_path)
    if background is not None and background.exists():
        graph.graph(NAMED_GRAPHS["background_kg"]).parse(str(background), format="turtle")
    out: list[PersonaCQ] = []
    for qpath in discover_queries(queries_dir):
        cq_id = qpath.stem
        if cq_id not in PRECONDITIONS:      # variants (cq1_inventory, ...) are not scored
            continue
        try:
            rows = _count_rows(graph.query(qpath.read_text(encoding="utf-8")))
        except Exception as exc:  # noqa: BLE001 — report, don't abort
            out.append(PersonaCQ(cq_id, False, 0, DEFECT, "query failed", str(exc)))
            continue
        status, reason = classify_persona(graph, cq_id, rows)
        out.append(PersonaCQ(cq_id, True, rows, status, reason))
    return out


def summarize_coverage(per_persona: dict[str, list[PersonaCQ]]) -> list[dict]:
    """Aggregate per-CQ: #empty personas, defect|persona-dependent, reason."""
    cqs = sorted({r.cq_id for rows in per_persona.values() for r in rows})
    table = []
    for cq in cqs:
        rs = [r for rows in per_persona.values() for r in rows if r.cq_id == cq]
        empty = [r for r in rs if r.status != NON_EMPTY]
        defects = [r for r in empty if r.status == DEFECT]
        status = (DEFECT if defects else PERSONA_DEPENDENT if empty else NON_EMPTY)
        reasons = sorted({r.reason for r in empty})
        table.append({"cq": cq, "personas": len(rs), "empty": len(empty),
                      "status": status, "reason": "; ".join(reasons)})
    return table


def main(argv: list[str] | None = None) -> int:
    """`python -m privpkg.eval.cq_check ROOT [--glob PAT]`: per-persona coverage table."""
    import argparse
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("root", type=Path)
    ap.add_argument("--glob", default="*/persona_*/persona.nq")
    ap.add_argument("--queries", type=Path,
                    default=Path(__file__).resolve().parents[2] / "queries" / "competency")
    args = ap.parse_args(argv)
    per = {str(p.relative_to(args.root)):
           run_persona_coverage(p, args.queries, p.parent.parent / "background_kg.ttl")
           for p in sorted(args.root.glob(args.glob))}
    print(f"personas: {len(per)}")
    print("| CQ | empty personas | class | reason |\n|---|---|---|---|")
    for r in summarize_coverage(per):
        print(f"| {r['cq']} | {r['empty']}/{r['personas']} | {r['status']} | {r['reason']} |")
    full = sum(all(r.status == NON_EMPTY for r in rows) for rows in per.values())
    print(f"personas with every CQ non-empty: {full}/{len(per)}")
    for k, rows in per.items():
        for r in rows:
            if r.status == DEFECT:
                print(f"DEFECT {k} {r.cq_id}: {r.reason} {r.error or ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
