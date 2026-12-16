"""Downstream query demonstrations: ontology-supported and temporal queries over the released data.

Each query is evaluated on a copy of the graphs it reads (see QUERIES) under three modes: "none"
(as asserted), "rdfs" (RDFS closure of data + ontologies) and "owlrl" (OWL 2 RL closure). The closure
runs in a forked subprocess with a timeout (as in entailment_checks); a timeout is recorded as null.

CLI: .venv/bin/python -m experiments.eswc.downstream <CID>
Results are merged per collection into PAPER/data/downstream.json, PAPER/tables/downstream.tex and
PAPER/listings/*.rq.
"""
from __future__ import annotations

import argparse
import json
import logging
import multiprocessing
import re
import shutil
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from rdflib import RDFS, Dataset, Graph

from experiments.eswc.describe import persona_dirs
from experiments.eswc.release import COLLECTIONS, PAPER, REPO
from experiments.eswc.lib.layout import collection_dir, load_persona_dataset
from privpkg.namespaces import NAMED_GRAPHS

Reasoning = Literal["none", "rdfs", "owlrl"]
MODES: tuple[str, ...] = ("none", "rdfs", "owlrl")
QUERY_DIR = REPO / "queries" / "eswc"
CLOSURE_TIMEOUT_S = 900.0
OBSERVED = ("observed_pkg", "background_kg")


@dataclass(frozen=True)
class Spec:
    file: str
    graphs: tuple[str, ...]  # named graphs the query reads
    label: str
    listing: str             # file name under PAPER/listings
    layer: str = "observed"  # "observed" (released data) | "reference" (reads private_truth)
    kind: str = "demo"         # "demo" | "constraint_check" (expected answer count is `expected`)
    expected: int | None = None
    source: str | None = None  # where the constraint is enforced
    direct: str | None = None  # baseline query naming the asserted subclass directly (no reasoning)
    roots: tuple[str, ...] = ()  # hierarchy roots the reasoned query names (classes or properties)


QUERIES: dict[str, Spec] = {
    "a": Spec("ontology_properties.rq", OBSERVED, "(a) participants and places via schema: properties", "a.rq",
              direct="ontology_properties_direct.rq",
              roots=("https://schema.org/participant", "https://schema.org/location")),
    "b": Spec("ontology_events.rq", OBSERVED, "(b) all schema:Event", "b.rq", direct="ontology_events_direct.rq",
              roots=("https://schema.org/Event",)),
    "c": Spec("temporal_trip_overlap.rq", OBSERVED, "(c) events overlapping a trip", "c.rq",
              direct="temporal_trip_overlap_direct.rq", roots=("https://schema.org/Trip", "https://schema.org/Event")),
    "d": Spec("temporal_refill_trip.rq", OBSERVED, "(d) refills within a trip", "d.rq",
              kind="constraint_check", expected=0, source="state.py:548 blocked_ranges",
              direct="temporal_refill_trip_direct.rq", roots=("https://schema.org/Trip",)),
}

NOTES = ("No query reads or entails a private-only predicate (PRIVATE_ONLY_PREDICATES), so every query reads released graphs only. "
         "owlrl == rdfs is expected: the released ontology uses no owl:inverseOf, owl:TransitiveProperty or property chain "
         "on observed data, only rdfs:subPropertyOf and rdfs:subClassOf (RDFS-level). "
         "direct_class_baseline = the same query naming the asserted subclass or subproperty directly, no reasoning: reasoning "
         "replaces having to know the subclass. "
         "Limitation: backbone flare intervals (compute_flare_dates) are not materialised in RDF, so a refill-during-flare "
         "query cannot be answered. All collection-specific figures (answers per persona, personas with a violation of "
         "the constraint check) are computed in `queries` below; none is hand-typed.")

SUBCLASSES_B = """PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> PREFIX schema: <https://schema.org/>
SELECT ?c (COUNT(DISTINCT ?e) AS ?n) WHERE { ?e a ?c . ?c rdfs:subClassOf+ schema:Event . FILTER (?c != schema:Event) } GROUP BY ?c"""


def load_query(name: str) -> str:
    return (QUERY_DIR / name).read_text(encoding="utf-8")


def ontologies() -> Graph:
    """Copy of the shared ontology loader (experiments.eswc.ontologies)."""
    from experiments.eswc.ontologies import ontology_modules
    g = Graph()
    for t in ontology_modules():
        g.add(t)
    return g


def _flat(dataset: Dataset, graphs: tuple[str, ...] | None) -> Graph:
    """Copy of the chosen named graphs as one plain graph (None = union of every graph)."""
    g = Graph()
    wanted = None if graphs is None else {NAMED_GRAPHS[n] for n in graphs}
    for s, p, o, c in dataset.quads((None, None, None, None)):
        if wanted is None or getattr(c, "identifier", c) in wanted:
            g.add((s, p, o))
    return g


def _close(g: Graph, reasoning: str) -> None:
    import owlrl
    logging.getLogger("rdflib.term").setLevel(logging.CRITICAL)
    sem = owlrl.RDFS_Semantics if reasoning == "rdfs" else owlrl.OWLRL_Semantics
    owlrl.DeductiveClosure(sem, axiomatic_triples=False, datatype_axioms=False).expand(g)


def _count(g: Graph, query: str) -> int:
    return sum(1 for _ in g.query(query))


def _prepare(dataset: Dataset, graphs, reasoning: str, onto: Graph | None) -> Graph:
    g = _flat(dataset, graphs)
    if reasoning != "none":
        for t in (onto if onto is not None else ontologies()):
            g.add(t)
        _close(g, reasoning)
    return g


def answer_counts(dataset: Dataset, query: str, reasoning: Reasoning, ontologies: Graph | None = None,
                  graphs: tuple[str, ...] | None = None) -> int:
    """Number of answers of `query` over (a copy of) `dataset` closed under `reasoning`.
    `graphs` restricts the copy to named graphs; `ontologies` defaults to the repo's modules."""
    if reasoning not in MODES:
        raise ValueError(f"unknown reasoning mode: {reasoning}")
    return _count(_prepare(dataset, graphs, reasoning, ontologies), query)


def _scope_worker(conn, args) -> None:
    dataset, graphs, reasoning, onto, queries, with_subclasses = args
    try:
        g = _prepare(dataset, graphs, reasoning, onto)
        out = {k: _count(g, q) for k, q in queries.items()}
        sub = {str(r.c): int(r.n) for r in g.query(SUBCLASSES_B)} if with_subclasses else {}
        conn.send(("ok", (out, sub)))
    except BaseException as exc:  # noqa: BLE001 - reported to the parent
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def _scope_counts(dataset, graphs, reasoning, onto, queries, with_subclasses, timeout):
    """(counts per query key, subclass counts) for one graph scope and mode in a forked process, or None on timeout."""
    ctx = multiprocessing.get_context("fork")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_scope_worker, daemon=True,
                       args=(child, (dataset, graphs, reasoning, onto, queries, with_subclasses)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        proc.start()
    child.close()
    try:
        if not parent.poll(timeout):
            return None
        status, value = parent.recv()
    except EOFError:
        return None
    finally:
        if proc.is_alive():
            proc.terminate()
        proc.join()
        parent.close()
    if status != "ok":
        raise RuntimeError(value)
    return value


def run_persona(dataset: Dataset, onto: Graph, timeout: float = CLOSURE_TIMEOUT_S) -> dict:
    """{"counts": {mode: {query: n|None}}, "seconds": {mode: s}, "subclasses": {class: n}} for one persona.
    Queries sharing a graph scope share one closure."""
    scopes: dict[tuple, dict[str, str]] = {}
    for key, spec in QUERIES.items():
        scopes.setdefault(spec.graphs, {})[key] = load_query(spec.file)
        if spec.direct:
            scopes[spec.graphs][key + "_direct"] = load_query(spec.direct)
    keys = list(QUERIES) + [k + "_direct" for k, s in QUERIES.items() if s.direct]
    counts = {m: {k: None for k in keys} for m in MODES}
    seconds, subclasses = {}, {}
    for mode in MODES:
        t0 = time.monotonic()
        for graphs, queries in scopes.items():
            todo = {k: q for k, q in queries.items() if mode == "none" or not k.endswith("_direct")}
            res = _scope_counts(dataset, graphs, mode, onto, todo, "b" in queries and mode == "rdfs", timeout)
            if res is None:
                continue
            counts[mode].update(res[0])
            subclasses.update(res[1])
        seconds[mode] = round(time.monotonic() - t0, 2)
    return {"counts": counts, "seconds": seconds, "subclasses": subclasses}


def enumerated_terms(query: str) -> int:
    """Number of class/property terms a direct query enumerates: VALUES entries and path alternatives."""
    n = 0
    for body in re.findall(r"VALUES\s+\?\w+\s*\{([^}]*)\}", query):
        n += len(body.split())
    for alt in re.findall(r"\(([\w:]+(?:\|[\w:]+)+)\)", query):
        n += len(alt.split("|"))
    return n


def hierarchy_cost(onto: Graph) -> dict:
    """Per query: roots named by the reasoned query vs terms the direct baseline must enumerate, plus the number of
    transitive sub-classes/-properties of each root declared in the ontology."""
    from rdflib import URIRef
    out = {}
    for key, spec in QUERIES.items():
        if not spec.direct:
            continue
        subs = {}
        for r in spec.roots:
            pred = RDFS.subPropertyOf if r.rsplit("/", 1)[-1][0].islower() else RDFS.subClassOf
            subs[r] = len(set(onto.transitive_subjects(pred, URIRef(r))) - {URIRef(r)})
        out[key] = {"reasoned_terms": len(spec.roots), "enumerated_terms": enumerated_terms(load_query(spec.direct)),
                    "declared_subs_of_roots": subs}
    return out


def summarize(personas: dict, onto: Graph | None = None) -> dict:
    """Per query and mode: mean answers per persona, personas with >=1 answer, total personas, timeouts."""
    queries = {}
    for key, spec in QUERIES.items():
        def stat(mode, k):
            vals = [p["counts"][mode][k] for p in personas.values()]
            ok = [v for v in vals if v is not None]
            return {"mean": round(sum(ok) / len(ok), 2) if ok else None,
                    "nonempty": sum(v > 0 for v in ok), "total": len(vals), "timeouts": len(vals) - len(ok)}
        queries[key] = {"label": spec.label, "file": spec.file, "graphs": list(spec.graphs),
                        "graph_layer": spec.layer, "kind": spec.kind,
                        **({"expected": spec.expected, "source": spec.source} if spec.kind == "constraint_check" else {}),
                        "reasoning": {m: stat(m, key) for m in MODES}}
        if spec.kind == "constraint_check":
            queries[key]["personas_violating"] = sum(
                p["counts"]["none"][key] != spec.expected for p in personas.values() if p["counts"]["none"][key] is not None)
        if spec.direct:
            queries[key]["direct_class_baseline"] = {"file": spec.direct, **stat("none", key + "_direct")}
    sub: dict[str, int] = {}
    for p in personas.values():
        for c, n in p["subclasses"].items():
            sub[c] = sub.get(c, 0) + n
    secs = {m: round(sum(p["seconds"][m] for p in personas.values()) / len(personas), 2) for m in MODES} if personas else {}
    return {"notes": NOTES, "queries": queries, "subclasses_b_total_answers": dict(sorted(sub.items())),
            "mean_seconds_per_persona": secs,
            "hierarchy_cost": hierarchy_cost(onto if onto is not None else ontologies())}


def _one(args) -> tuple[str, dict]:
    key, pdir, onto = args
    ds = load_persona_dataset(pdir)
    return key, run_persona(ds, onto)


def run(collection_dir: Path, limit: int | None = None, jobs: int = 1) -> dict:
    onto = ontologies()
    todo = [(f"{v}/{g}/{p.name}", p, onto) for v, g, p in persona_dirs(collection_dir)][:limit]
    if jobs > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("fork")) as ex:
            personas = dict(ex.map(_one, todo))
    else:
        personas = dict(map(_one, todo))
    personas = dict(sorted(personas.items()))
    return {"personas_total": len(personas), **summarize(personas), "personas": personas}


def merge(out: Path, cid: str, result: dict) -> dict:
    data = json.loads(out.read_text()) if out.is_file() else {}
    data[cid] = result
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    return data


def _cell(st: dict | None) -> str:
    return "--" if st is None or st["mean"] is None else f"{st['mean']:.1f} ({st['nonempty']}/{st['total']})"


def _tex_escape(name: str) -> str:
    return name.replace("_", "\\_")


def table_tex(data: dict) -> str:
    """Bare tabular: query, graph layer, graph(s) read, then per collection direct-class baseline, none, RDFS and
    OWL-RL as 'mean answers per persona (personas with >=1 answer/total)'."""
    cids = sorted(data)
    head = [r"\begin{tabular}{lll" + "rrrr" * len(cids) + "}", r"\toprule",
            "Query & Layer & Graph(s) read & " + " & ".join(rf"\multicolumn{{4}}{{c}}{{{_tex_escape(c)}}}" for c in cids) + r" \\",
            " & & & " + " & ".join(["direct & none & RDFS & OWL-RL"] * len(cids)) + r" \\", r"\midrule"]
    rows = []
    for key, spec in QUERIES.items():
        cells = []
        for c in cids:
            q = data[c]["queries"][key]
            cells += [_cell(q.get("direct_class_baseline"))] + [_cell(q["reasoning"][m]) for m in MODES]
        graphs = ", ".join(g.replace("_", r"\_") for g in spec.graphs)
        label = spec.label.replace("_", r"\_").replace("'", "$'$")
        if spec.kind == "constraint_check":
            label += rf" (constraint, expected {spec.expected})"
        rows.append(f"{label} & {spec.layer} & {graphs} & " + " & ".join(cells) + r" \\")
    return "\n".join(head + rows + [r"\bottomrule", r"\end{tabular}", ""])


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cid")
    ap.add_argument("--root", type=Path, default=COLLECTIONS)
    ap.add_argument("--out", type=Path, default=PAPER, help="output base (data/, tables/, listings/ below it)")
    ap.add_argument("--jobs", type=int, default=1, help="personas processed in parallel")
    ap.add_argument("--limit", type=int, default=None, help="only the first N personas (smoke test)")
    a = ap.parse_args(argv)
    res = run(collection_dir(a.root, a.cid), a.limit, a.jobs)
    data = merge(a.out / "data" / "downstream.json", a.cid, res)
    tex = a.out / "tables" / "downstream.tex"
    tex.parent.mkdir(parents=True, exist_ok=True)
    tex.write_text(table_tex(data))
    (a.out / "listings").mkdir(parents=True, exist_ok=True)
    for old in (a.out / "listings").glob("*.rq"):
        old.unlink()  # stale listings (e.g. the retired flare query) must not survive
    for spec in QUERIES.values():
        shutil.copyfile(QUERY_DIR / spec.file, a.out / "listings" / spec.listing)
    print(json.dumps({"collection": a.cid, "personas": res["personas_total"], "queries": res["queries"],
                      "subclasses": res["subclasses_b_total_answers"], "seconds": res["mean_seconds_per_persona"],
                      "hierarchy_cost": res["hierarchy_cost"]}, indent=1))


if __name__ == "__main__":
    main()
