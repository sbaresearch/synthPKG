"""Benchmark release of a collection: persona splits, incomplete-observation variants, domain subsets,
verified QA questions and ER reference identities.

CLI: .venv/bin/python -m experiments.eswc.variants --out <DIR> [--collections <dir>] [--keys g/p ...] [--regold]
Layout written to <DIR>/core/benchmark/:
  splits.json                                   persona splits 60/20/20 (a metadata list; seeded)
  incomplete/{0,25,50}/<group>/<persona>/       observed_pkg.ttl (+ removed.json): that share of records removed
  domains/<combo>/<group>/<persona>/            observed_pkg.ttl restricted to the combo's projections
  domains/<combo>/questions.json                {persona key: [cross-domain qids touching both domains]}
  qa/<group>/<persona>/                         qa_questions.json (verified gold/alt) + evidence.json
  er_gold/<group>/<persona>/                    gold.json (alias -> reference) + alias-view observed_pkg.rNNN.ttl
                                                + hard-case view observed_pkg.hard.rNNN.ttl (er_hard_cases) + hard_cases.json
A persona key is ``<group>/<persona>``, independent of the collection, so core and its alias twin
share splits and removal seeds. A domain is a generator projection (``synthpkg:sourceProjection`` of a
subject, ``synthpkg:emittedBy`` of a predicate in ``source_projection.ttl``).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from rdflib import RDF, BNode, Graph, URIRef
from rdflib.namespace import OWL, RDFS, SKOS

from experiments.eswc.lib.layout import collection_dir, load_persona_dataset, persona_dirs
from experiments.eswc.release import COLLECTIONS
from privpkg.generator.health import is_medical_appointment
from privpkg.turtle import serialize_turtle

SEED = 2026
RATES = (0.0, 0.25, 0.5)
PRIV = "https://w3id.org/synthpkg/"
SCHEMA = "https://schema.org/"
FOAF = "http://xmlns.com/foaf/0.1/"
LLMP_PERSONA = URIRef("https://w3id.org/llm-persona#LLMPersona")
ANNOT_GRAPH = URIRef("https://w3id.org/synthpkg/graph/benchmark_annotations")
OBSERVED_GRAPH = URIRef("https://w3id.org/synthpkg/graph/observed_pkg")
SOURCE_PROJECTION = URIRef(PRIV + "sourceProjection")
EMITTED_BY = URIRef(PRIV + "emittedBy")
PERSONA_SETS = ("all", "test", "dev", "train")
# Domain combinations of the benchmark release: label -> projections (generator domains; "email" is the
# ``communication`` projection). Chosen by rule from the per-pair counts of cross-domain questions on all
# SynthPKG-60 personas (--regold): keep the planned pair if it reaches >= 10, else the highest-count pairs
# (counts from `count_pairs`).
DOMAIN_COMBOS = {"finance-health": ("finance", "health"), "email-health": ("communication", "health"),
                 "email-calendar": ("communication", "calendar")}

# Typed subjects that are NOT removable records: the persona, shared registry entities (contacts and
# their relationships, organisations, merchants, places and clinics and their address/geo nodes),
# persona-level profile nodes, and ontology-level / vocabulary nodes.
EXCLUDED_TYPES = frozenset(URIRef(u) for u in [
    str(LLMP_PERSONA), FOAF + "Person", FOAF + "Organization",
    SCHEMA + "Organization", SCHEMA + "Place", SCHEMA + "MedicalClinic", SCHEMA + "Physician",
    SCHEMA + "PostalAddress", SCHEMA + "GeoCoordinates", SCHEMA + "Occupation", SCHEMA + "Project",
    PRIV + "Merchant", PRIV + "PersonalRelationship", PRIV + "LifePhase", PRIV + "HousingPhase", PRIV + "EducationPhase",
    PRIV + "EntertainmentPreference",
    str(SKOS.Concept), "http://www.w3.org/ns/sosa/Platform", "http://www.w3.org/ns/sosa/Sensor",
    "http://www.w3.org/2006/time#Instant", "http://www.w3.org/2006/time#Interval",
    str(OWL.Class), str(OWL.ObjectProperty), str(OWL.DatatypeProperty), str(OWL.NamedIndividual),
    str(OWL.Ontology), str(RDFS.Class), str(RDF.Property),
])


def _stable_hash(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:12], 16)


def persona_splits(persona_ids: list[str], seed: int = SEED) -> dict[str, list[str]]:
    ids = sorted(set(persona_ids))
    random.Random(seed).shuffle(ids)
    n_train, n_dev = round(0.6 * len(ids)), round(0.2 * len(ids))
    return {"train": sorted(ids[:n_train]), "dev": sorted(ids[n_train:n_train + n_dev]),
            "test": sorted(ids[n_train + n_dev:])}


def _is_context(g: Graph, s) -> bool:
    """Shared context, not a removable record: a node typed in EXCLUDED_TYPES, or a medical appointment.
    Keeps v1.0 behaviour: appointments were excluded via their former MedicalClinic typing."""
    return bool(set(g.objects(s, RDF.type)) & EXCLUDED_TYPES) or is_medical_appointment(g, s)


def record_subjects(observed: Graph) -> list[URIRef]:
    """Sorted IRI subjects having at least one rdf:type and none in EXCLUDED_TYPES."""
    out = []
    for s in set(observed.subjects(RDF.type, None)):
        if isinstance(s, URIRef) and not _is_context(observed, s):
            out.append(s)
    return sorted(out)


def _remove(observed: Graph, subjects: set) -> Graph:
    """Copy of observed without triples of `subjects`, plus blank nodes reachable only from removed nodes."""
    out = Graph()
    for prefix, ns in observed.namespaces():
        out.bind(prefix, ns, override=True)
    for t in observed:
        if t[0] not in subjects:
            out.add(t)
    # candidate bnodes: objects of removed triples; drop those with no remaining referrer, recursively
    queue = [o for s in subjects for o in observed.objects(s, None) if isinstance(o, BNode)]
    while queue:
        b = queue.pop()
        if (b, None, None) not in out or (None, None, b) in out:
            continue
        for _, _, o in list(out.triples((b, None, None))):
            if isinstance(o, BNode):
                queue.append(o)
        out.remove((b, None, None))
    return out


def removal_order(observed: Graph, seed: int) -> list[URIRef]:
    """Records in one seeded shuffle; a variant at `rate` removes the first round(rate*n), so
    removal sets are nested across rates."""
    recs = record_subjects(observed)
    random.Random(seed).shuffle(recs)
    return recs


def remove_observations(observed: Graph, rate: float, seed: int) -> Graph:
    order = removal_order(observed, seed)
    return _remove(observed, set(order[:round(rate * len(order))]) if rate > 0 else set())


_AGG = {"AggregateJoin", "Group"}


def _body_solutions(query: str, dataset) -> list:
    """Solutions of the query body with all variables projected. Aggregates are stripped down to the
    grouped body (the records counted); ORDER BY / LIMIT are kept otherwise, so top-1 / 'latest'
    questions only list the records that survive them."""
    from rdflib.plugins.sparql import prepareQuery
    from rdflib.plugins.sparql.parserutils import CompValue
    q = prepareQuery(query)
    node, chain = q.algebra.p, []
    while getattr(node, "name", None) in {"Slice", "Distinct", "Reduced", "Project", "OrderBy", "Extend",
                                          "AggregateJoin", "Group"}:
        chain.append(node)
        node = node.p
    if q.algebra.name == "AskQuery" or any(n.name in _AGG for n in chain):
        body = node
        pv = sorted(getattr(body, "_vars", set()), key=str)
        top = CompValue("Project", p=body, PV=pv, _vars=set(pv))
    else:
        proj = next(n for n in chain if n.name == "Project")
        pv = sorted((v for v in proj.p._vars if not str(v).startswith("__")), key=str)
        proj["PV"] = pv
        top = q.algebra.p
    if not pv:
        raise ValueError("no variables in query body")
    q.algebra = CompValue("SelectQuery", p=top, PV=pv, datasetClause=None, _vars=set(pv))
    return list(dataset.query(q))


def _iris(rows, records):
    found = {str(v) for row in rows for v in row if isinstance(v, URIRef)}
    return found, sorted(found if records is None else found & records)


def evidence_records(question_sparql: str, dataset, records: set[str] | None = None) -> dict:
    """{"answer": result-row IRIs (none for ASK), "support": body-solution IRIs, "evidence_status", ["empty_reason"]}.
    Both lists are restricted to `records` (removable record IRIs) when given."""
    try:
        res = dataset.query(question_sparql)
        rows = list(res) if res.type == "SELECT" else ([()] if res.askAnswer else [])
    except Exception as exc:  # noqa: BLE001 - recorded, not hidden
        return {"answer": [], "support": [], "evidence_status": f"query_error: {type(exc).__name__}: {exc}"[:200],
                "empty_reason": "query_error"}
    all_ans, answer = _iris(rows, records)
    status, all_sup, support = "ok", set(), []
    try:
        all_sup, support = _iris(_body_solutions(question_sparql, dataset), records)
    except Exception as exc:  # noqa: BLE001
        status = f"body_unavailable: {type(exc).__name__}: {exc}"[:200]
    out = {"answer": answer, "support": support, "evidence_status": status}
    if not answer and not support:
        out["empty_reason"] = ("no_rows" if not rows else
                               "only_non_removable_iris" if all_ans | all_sup else "no_iris_bound")
    return out


def questions(dataset) -> dict[str, str]:
    q = dataset.graph(ANNOT_GRAPH)
    qt, sp = URIRef(PRIV + "BenchmarkQuestion"), URIRef(PRIV + "sparqlQuery")
    return {str(s): str(next(q.objects(s, sp))) for s in sorted(q.subjects(RDF.type, qt))
            if (s, sp, None) in q}


def persona_key(pdir: Path) -> str:
    """``<group>/<persona>``: independent of the collection, so core and synthpkg-60-alias share splits and seeds."""
    pdir = Path(pdir)
    return f"{pdir.parent.name}/{pdir.name}"


def collection_keys(collection_dir: Path) -> list[str]:
    return sorted({persona_key(p) for _, _, p in persona_dirs(collection_dir)})


def select_persona_dirs(collections: Path, cid: str, which: str = "all") -> list[Path]:
    """Persona dirs of collection ``cid`` in the persona set ``all|test|dev`` (splits derived from the
    collection's keys, identical to splits.json)."""
    if which not in PERSONA_SETS:
        raise ValueError(f"personas must be one of {PERSONA_SETS}, got {which!r}")
    dirs = {persona_key(p): p for _, _, p in persona_dirs(collection_dir(collections, cid))}
    if not dirs:
        raise SystemExit(f"no personas under {collection_dir(collections, cid)}")
    keys = sorted(dirs) if which == "all" else persona_splits(list(dirs))[which]
    return [dirs[k] for k in keys]


def pct_tag(rate: float) -> str:
    return str(round(rate * 100))


def incomplete_dir(bench: Path, rate: float, key: str) -> Path:
    return Path(bench) / "incomplete" / pct_tag(rate) / key


# ---- domain subsets -------------------------------------------------------------------------------

def projection_maps(source_projection: Graph) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """({subject IRI: projections}, {predicate IRI: projections}) from a persona's source_projection.ttl."""
    subj: dict[str, set[str]] = {}
    pred: dict[str, set[str]] = {}
    for s, o in source_projection.subject_objects(SOURCE_PROJECTION):
        subj.setdefault(str(s), set()).add(str(o))
    for s, o in source_projection.subject_objects(EMITTED_BY):
        pred.setdefault(str(s), set()).add(str(o))
    return subj, pred


def domain_subset(observed: Graph, subj: dict[str, set[str]], pred: dict[str, set[str]], domains) -> Graph:
    """Triples emitted by ``domains``: subject projected by one, or predicate emitted by one; plus the blank
    nodes those triples reference (closure). Nothing from other projections is kept."""
    dom = set(domains)
    out = Graph()
    for prefix, ns in observed.namespaces():
        out.bind(prefix, ns, override=True)
    for s, p, o in observed:
        if not isinstance(s, BNode) and (subj.get(str(s), set()) & dom or pred.get(str(p), set()) & dom):
            out.add((s, p, o))
    queue = [o for _, _, o in out if isinstance(o, BNode)]
    seen = set(queue)
    while queue:
        b = queue.pop()
        for t in observed.triples((b, None, None)):
            out.add(t)
            if isinstance(t[2], BNode) and t[2] not in seen:
                seen.add(t[2])
                queue.append(t[2])
    return out


def restrict_evidence(ev: dict, records: set[str]) -> dict:
    """``evidence_records`` output limited to removable ``records`` (as if computed with ``records=``)."""
    out = {**ev, "answer": [i for i in ev["answer"] if i in records], "support": [i for i in ev["support"] if i in records]}
    out.pop("empty_reason", None)
    if not out["answer"] and not out["support"]:
        out["empty_reason"] = ev.get("empty_reason") or ("only_non_removable_iris" if ev["answer"] or ev["support"]
                                                         else "no_iris_bound")
    return out


def identity_nodes(observed: Graph) -> set[str]:
    """IRIs of the persona and of registry/identity nodes (contacts, organisations, merchants, places, ...):
    subjects typed in ``EXCLUDED_TYPES``. They are shared context, not something a projection observed."""
    return {str(s) for s in observed.subjects(RDF.type, None)
            if isinstance(s, URIRef) and _is_context(observed, s)}


def evidence_domains(ev: dict, subj: dict[str, set[str]], identity: set[str]) -> list[str]:
    """Projections of the nodes a question's answer and body bind, minus identity nodes. The persona IRI is
    bound by every query and carries the tags of all projections, so counting it would make every question
    span every domain; contacts and other registry nodes are shared across domains. Attribution by the nodes
    bound (not by the gold query's predicates, which is ambiguous: schema:name is emitted by 10 projections,
    schema:attendee by 4)."""
    return sorted({d for i in ev["answer"] + ev["support"] if i not in identity for d in subj.get(i, ())})


def touches_both(domains: list[str], combo: tuple[str, str]) -> bool:
    return set(combo) <= set(domains)


# ---- build ----------------------------------------------------------------------------------------

def _write_graph(g: Graph, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialize_turtle(g, path)


def persona_seed(key: str) -> int:
    return SEED + _stable_hash(key) % 10**6


def write_variants(pdir: Path, out: Path, alias_dir: Path | None) -> tuple[dict, list[URIRef], tuple]:
    """Incomplete-observation variants, ER reference identities and domain subsets of one persona.
    Returns (stats, removable records in removal order, (subject, predicate) projection maps)."""
    key = persona_key(pdir)
    observed = Graph().parse(str(pdir / "observed_pkg.ttl"), format="turtle")
    maps = projection_maps(Graph().parse(str(pdir / "source_projection.ttl"), format="turtle"))
    order = removal_order(observed, persona_seed(key))
    alias = Graph().parse(str(alias_dir / "observed_pkg.ttl"), format="turtle") if alias_dir else None
    stats = {"records": len(order)}
    hard_view, hard = None, None
    if alias is not None:              # names only: the removal order (record IRIs) and the gold are unchanged
        from experiments.eswc.er_hard_cases import apply_hard_cases
        hard_view = Graph()
        for t in alias:
            hard_view.add(t)
        for prefix, ns in alias.namespaces():
            hard_view.bind(prefix, ns, override=True)
        hard = apply_hard_cases(hard_view, persona_seed(key))
    for rate in RATES:
        removed = set(order[:round(rate * len(order))]) if rate > 0 else set()
        d = incomplete_dir(out, rate, key)
        _write_graph(_remove(observed, removed), d / "observed_pkg.ttl")
        if rate > 0:
            (d / "removed.json").write_text(json.dumps(sorted(map(str, removed)), indent=1))
            stats[f"removed_{pct_tag(rate)}"] = len(removed)
        if alias is not None:
            _write_graph(_remove(alias, removed), out / "er_gold" / key / f"observed_pkg.r{round(rate * 100):03d}.ttl")
            _write_graph(_remove(hard_view, removed), out / "er_gold" / key / f"observed_pkg.hard.r{round(rate * 100):03d}.ttl")
    if alias is not None:
        from experiments.eswc.er_benchmark import build_instance
        gold = build_instance(alias).gold
        (out / "er_gold" / key / "gold.json").write_text(json.dumps({str(a): str(g) for a, g in sorted(gold.items())}, indent=1))
        (out / "er_gold" / key / "hard_cases.json").write_text(json.dumps(hard, indent=1))
        stats["er_items"] = len(gold)
        stats["er_homonym_pairs"], stats["er_variant_aliases"] = hard["n_homonym_pairs"], hard["n_variant_aliases"]
    for label, combo in DOMAIN_COMBOS.items():
        sub = domain_subset(observed, *maps, combo)
        _write_graph(sub, out / "domains" / label / key / "observed_pkg.ttl")
        stats[f"domain_{label}_triples"] = len(sub)
    return stats, order, maps


def build_persona(pdir: Path, out: Path, alias_dir: Path | None, regold: bool = False) -> dict:
    """Everything the benchmark carries for one persona; returns its stats and the cross-domain qids."""
    key = persona_key(pdir)
    stats, order, (subj, _) = write_variants(pdir, out, alias_dir)
    from experiments.eswc.qa_gold_check import export_record, question_dicts, verify_questions
    ds = load_persona_dataset(pdir)
    verified = sorted(verify_questions(question_dicts(ds, regold), ds), key=lambda v: v["qid"])
    kept = [export_record(v) for v in verified if v["verified"]]
    if len(kept) != len(verified):  # the builder gated the annotations: every question left must verify
        raise ValueError(f"{key}: {len(verified) - len(kept)} questions fail the QA gate in gated builder output")
    observed = Graph().parse(str(pdir / "observed_pkg.ttl"), format="turtle")
    records, identity = set(map(str, order)), identity_nodes(observed)
    evidence, cross = {}, {label: [] for label in DOMAIN_COMBOS}
    for q in kept:
        full = evidence_records(q["gold_query"], ds, None)
        ev = restrict_evidence(full, records)
        ev["domains"] = evidence_domains(full, subj, identity)
        evidence[q["qid"]] = ev
        if q["domain"] == "cross_domain":
            for label, combo in DOMAIN_COMBOS.items():
                if touches_both(ev["domains"], combo):
                    cross[label].append(q["qid"])
    qd = out / "qa" / key
    qd.mkdir(parents=True, exist_ok=True)
    (qd / "qa_questions.json").write_text(json.dumps(kept, indent=1, sort_keys=True))
    (qd / "evidence.json").write_text(json.dumps(evidence, indent=1, sort_keys=True))
    stats.update(questions_asked=len(verified), questions_kept=len(kept),
                 cross_domain_kept=sum(q["domain"] == "cross_domain" for q in kept),
                 **{f"cross_{label}": len(v) for label, v in cross.items()})
    return {"key": key, "stats": stats, "cross": cross}


def persona_pair_counts(pdir: Path, regold: bool = True) -> dict:
    """Cross-domain verified questions of one persona by projection pair, and boolean answers by template
    (the data behind the choice of DOMAIN_COMBOS)."""
    from itertools import combinations
    from experiments.eswc.qa_gold_check import question_dicts, verify_questions
    observed = Graph().parse(str(pdir / "observed_pkg.ttl"), format="turtle")
    subj, _ = projection_maps(Graph().parse(str(pdir / "source_projection.ttl"), format="turtle"))
    identity = identity_nodes(observed)
    ds = load_persona_dataset(pdir)
    pairs: dict[str, int] = {}
    asks: dict[str, list[int]] = {}
    by_tpl: dict[str, dict[str, int]] = {}
    for v in verify_questions([q for q in question_dicts(ds, regold) if q["domain"] == "cross_domain"], ds):
        if not v["verified"]:
            continue
        doms = evidence_domains(evidence_records(v["gold_query"], ds, None), subj, identity)
        for pair in combinations(doms, 2):
            pairs["+".join(pair)] = pairs.get("+".join(pair), 0) + 1
            by_tpl.setdefault(v["template_id"], {})["+".join(pair)] = 1
        if v["result_kind"] == "boolean":
            asks.setdefault(v["template_id"], [0, 0])[0] += 1
            asks[v["template_id"]][1] += bool(v["gold_rows"])
    return {"key": persona_key(pdir), "pairs": pairs, "boolean_true": asks, "templates": by_tpl}


def count_pairs(collections: Path, out: Path, keys: list[str] | None = None, regold: bool = True, workers: int = 1) -> dict:
    """Per-pair cross-domain question counts over the personas of ``core``, written to ``out`` (JSON).
    Per-persona results are cached in ``<out>.d/`` so an interrupted run resumes."""
    out = Path(out)
    cache = out.with_suffix(".d")
    cache.mkdir(parents=True, exist_ok=True)
    dirs = {persona_key(p): p for _, _, p in persona_dirs(Path(collections) / "synthpkg-60")}
    todo = keys or sorted(dirs)
    cached = lambda k: cache / (k.replace("/", "__") + ".json")  # noqa: E731
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(persona_pair_counts, dirs[k], regold): k for k in todo if not cached(k).is_file()}
        for f in as_completed(futs):
            cached(futs[f]).write_text(json.dumps(f.result()))
            print(futs[f], flush=True)
    total: dict[str, int] = {}
    asks: dict[str, list[int]] = {}
    tpls: dict[str, dict[str, int]] = {}
    for k in todo:
        r = json.loads(cached(k).read_text())
        for t, ps in r["templates"].items():
            for pair in ps:
                tpls.setdefault(pair, {})[t] = tpls.setdefault(pair, {}).get(t, 0) + 1
        for pair, n in r["pairs"].items():
            total[pair] = total.get(pair, 0) + n
        for t, (n, tr) in r["boolean_true"].items():
            a = asks.setdefault(t, [0, 0])
            a[0] += n
            a[1] += tr
    res = {"personas": len(todo), "pairs": dict(sorted(total.items(), key=lambda kv: -kv[1])),
           "templates_per_pair": {p: dict(sorted(t.items())) for p, t in tpls.items()},
           "boolean_questions_true": {t: {"n": n, "true": tr} for t, (n, tr) in sorted(asks.items())}}
    out.write_text(json.dumps(res, indent=1))
    return res


def write_summaries(bench: Path, per: dict, cross: dict, regold: bool, partial: bool) -> None:
    """Write stats.json and the per-combo domain question lists. A ``--keys`` chunk run (``partial``) merges
    into the existing files, so chunked runs accumulate instead of overwriting each other."""
    stats_path = bench / "stats.json"
    if partial and stats_path.is_file():
        per = {**json.loads(stats_path.read_text())["personas"], **per}
    for label in DOMAIN_COMBOS:
        qpath = bench / "domains" / label / "questions.json"
        if partial and qpath.is_file():
            cross[label] = {**json.loads(qpath.read_text()), **cross[label]}
        qpath.parent.mkdir(parents=True, exist_ok=True)
        qpath.write_text(json.dumps(cross[label], indent=1, sort_keys=True))
    totals = {label: sum(map(len, c.values())) for label, c in cross.items()}
    stats_path.write_text(json.dumps({"personas": per, "cross_domain_questions": totals,
                                      "regold": regold}, indent=1))


def build_benchmark(collections: Path, out_root: Path, core: str = "synthpkg-60", alias: str = "synthpkg-60-alias",
                    keys: list[str] | None = None, regold: bool = False, workers: int = 1) -> Path:
    """Write DIR/core/benchmark (see module doc); ``keys`` limits the personas (default all)."""
    bench = Path(out_root) / core / "benchmark"
    cdir, adir = collection_dir(collections, core), collection_dir(collections, alias)
    dirs = {persona_key(p): p for _, _, p in persona_dirs(cdir)}
    alias_dirs = {persona_key(p): p for _, _, p in persona_dirs(adir)} if adir.is_dir() else {}
    if alias_dirs and (missing := sorted(set(keys or dirs) - set(alias_dirs))):
        # an alias collection being rebuilt lacks some personas: their ER gold would be silently skipped
        raise FileNotFoundError(f"{adir} has no persona dir for {missing}: build {alias} completely first")
    splits = persona_splits(list(dirs))
    bench.mkdir(parents=True, exist_ok=True)
    (bench / "splits.json").write_text(json.dumps({"seed": SEED, "keys": "<group>/<persona>", "splits": splits}, indent=1))
    per, cross = {}, {label: {} for label in DOMAIN_COMBOS}
    todo = keys or sorted(dirs)
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for res in pool.map(build_persona, [dirs[k] for k in todo], [bench] * len(todo),
                            [alias_dirs.get(k) for k in todo], [regold] * len(todo)):
            per[res["key"]] = res["stats"]
            for label, qids in res["cross"].items():
                cross[label][res["key"]] = qids
            print(res["key"], res["stats"], flush=True)
    write_summaries(bench, per, cross, regold, partial=keys is not None)
    return bench


def main(argv=None) -> Path:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, help="release root; writes <out>/core/benchmark")
    ap.add_argument("--collections", type=Path, default=COLLECTIONS)
    ap.add_argument("--keys", nargs="+", help="persona keys <group>/<persona> (default: all)")
    ap.add_argument("--regold", action="store_true", help="regenerate question wording/gold from current templates")
    ap.add_argument("--workers", type=int, default=1, help="personas built in parallel")
    ap.add_argument("--count-pairs", type=Path, metavar="JSON",
                    help="only count cross-domain questions per projection pair (always --regold) into JSON")
    a = ap.parse_args(argv)
    if not (a.out or a.count_pairs):
        ap.error("give --out (build) or --count-pairs")
    if a.count_pairs:
        count_pairs(a.collections, a.count_pairs, a.keys, True, a.workers)
        return a.count_pairs
    return build_benchmark(a.collections, a.out, keys=a.keys, regold=a.regold, workers=a.workers)


if __name__ == "__main__":
    main()
