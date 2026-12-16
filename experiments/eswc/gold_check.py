"""Gold-answer independence check: stored benchmark SPARQL vs independently written queries.

CLI:
  .venv/bin/python -m experiments.eswc.gold_check sample [--collections <dir>] [--personas all|test|dev] [--n 60] --out <DIR>
      writes <DIR>/items.json (with stored SPARQL; keep OUT of the writer's reach) and
      <DIR>/packets/<qid>.question.md (NL question + schema card only).
  .venv/bin/python -m experiments.eswc.gold_check compare [--collections <dir>] --items <items.json>
      --independent <DIR with <qid>.rq> --out <gold_check.json>

Independent queries use the <PERSON> placeholder for the persona IRI (bound at execution).
Items come from the benchmark_annotations graph of each sampled persona's source dataset.
"""
from __future__ import annotations

import argparse
import json
import math
import itertools
import random
import re
import signal
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from rdflib import Literal, URIRef

from experiments.eswc.lib.layout import collection_dir
from experiments.eswc.release import COLLECTIONS
from experiments.eswc.lib.layout import load_persona_dataset
from experiments.eswc.variants import PERSONA_SETS, persona_key, select_persona_dirs
from experiments.lib.qa import extract_qa
from experiments.lib.text2sparql import _STD_PREFIXES, SCHEMA_CARD, bind_person

ANNOT_GRAPH = URIRef("https://w3id.org/synthpkg/graph/benchmark_annotations")
TOL = 1e-6
QUERY_TIMEOUT_S = 120


GOLD_COLLECTION = "synthpkg-60"


def _stratified(pool: list[dict], n: int, rng: random.Random) -> list[dict]:
    """Round-robin over (domain, answerType) strata; the first pass takes one stratum per domain
    so every domain present is covered whenever n >= number of domains."""
    strata: dict[tuple, list[dict]] = defaultdict(list)
    for it in pool:
        strata[(it["domain"], it["answerType"])].append(it)
    for v in strata.values():
        rng.shuffle(v)
    keys = sorted(strata)
    rng.shuffle(keys)
    first, seen = [], set()
    for k in keys:
        if k[0] not in seen:
            seen.add(k[0])
            first.append(k)
    order = first + [k for k in keys if k not in first]
    out: list[dict] = []
    while len(out) < min(n, len(pool)):
        for k in order:
            if strata[k] and len(out) < n:
                out.append(strata[k].pop())
    return out


def _question_ns(ds):
    from experiments.eswc.qa_gold_check import question_namespace
    return question_namespace(ds)


def sample_questions(collections: Path = COLLECTIONS, personas: str = "all", n: int = 60, seed: int = 2026,
                     cid: str = GOLD_COLLECTION) -> list[dict]:
    pool = []
    for pdir in select_persona_dirs(collections, cid, personas):
        key = persona_key(pdir)
        ds = load_persona_dataset(pdir, background=False)
        for q in extract_qa(ds.graph(ANNOT_GRAPH)):
            pool.append({
                "qid": f"{key.replace('/', '__')}__{q['qid']}", "persona": key, "source": cid,
                "persona_iri": str(_question_ns(ds)) + q["qid"].split("_qa_")[0],
                "nlQuestion": q["nl"], "domain": q["domain"], "answerType": q["answer_type"],
                "sparqlQuery": q["sparql"]})
    pool.sort(key=lambda it: it["qid"])
    rng = random.Random(seed)
    picked = _stratified(pool, n, rng)
    rng.shuffle(picked)
    # Opaque ids: the writer sees neither the persona key nor the original qid; the mapping lives in items.json.
    for i, it in enumerate(picked, 1):
        it["orig_qid"], it["qid"] = it["qid"], f"g{i:03d}"
    return sorted(picked, key=lambda it: it["qid"])


def write_task_packet(items: list[dict], out_dir: Path) -> list[Path]:
    """One <qid>.question.md per item: NL question + conventions + schema card. Never the stored SPARQL."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for it in items:
        text = (
            f"# Question {it['qid']}\n\n{it['nlQuestion']}\n\n"
            "## Task\n\nWrite one SPARQL query (SELECT or ASK) that answers the question over the "
            "persona's RDF graph. Refer to the person of interest as the placeholder `<PERSON>` "
            "(it is bound to the persona IRI at execution time; do not hard-code an IRI). "
            f"Expected answer type: {it['answerType']}. Save the query as `{it['qid']}.rq`.\n\n"
            "## Schema card\n\n```\n" + SCHEMA_CARD + "\n```\n\n"
            "## Prefixes (prepended automatically if omitted)\n\n```sparql\n" + _STD_PREFIXES + "```\n")
        p = out_dir / f"{it['qid']}.question.md"
        p.write_text(text, encoding="utf-8")
        paths.append(p)
    return paths


# ---- comparison -----------------------------------------------------------------------------

_NUM = re.compile(r"^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$")


def _cell(v) -> tuple:
    if v is None:
        return ("s", "")
    if isinstance(v, Literal):
        if _NUM.match(str(v)):  # numeric-looking text (e.g. STR(?x)) compares as a number
            return ("n", float(str(v)))
        py = v.toPython()
        if isinstance(py, (int, float)) and not isinstance(py, bool):
            return ("n", float(py))
        if hasattr(py, "as_tuple"):  # Decimal
            return ("n", float(py))
    return ("s", str(v))


def normalise(result):
    """ASK -> bool; SELECT -> sorted, de-duplicated list of rows of ('n', float) / ('s', str) cells."""
    if result.type == "ASK":
        return bool(result.askAnswer)
    return _canon([tuple(_cell(v) for v in row) for row in result])


def _canon(rows: list) -> list:
    rows = sorted(rows, key=lambda r: tuple((c[0], round(c[1], 4) if c[0] == "n" else c[1]) for c in r))
    out: list[tuple] = []
    for r in rows:
        if not out or not _row_eq(out[-1], r):
            out.append(r)
    return out


def _cell_eq(a: tuple, b: tuple) -> bool:
    if a[0] == "n" and b[0] == "n":
        return math.isclose(a[1], b[1], rel_tol=0.0, abs_tol=TOL)
    return a == b


def _row_eq(a: tuple, b: tuple) -> bool:
    return len(a) == len(b) and all(_cell_eq(x, y) for x, y in zip(a, b))


def results_equal(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    return len(a) == len(b) and all(_row_eq(x, y) for x, y in zip(a, b))


def _col_values(rows: list, j: int) -> list:
    return _canon([(r[j],) for r in rows])


def results_equal_any_columns(gold, ind) -> bool:
    """Order-insensitive: true if some injective mapping of the stored columns onto the independent
    columns makes the (deduplicated) row sets equal; extra independent columns are allowed."""
    if isinstance(gold, bool) or isinstance(ind, bool):
        return isinstance(gold, bool) and isinstance(ind, bool) and gold == ind
    if not gold or not ind:
        return not gold and not ind
    k, m = len(gold[0]), len(ind[0])
    if k > m:
        return False
    cand = [[j for j in range(m) if results_equal(_col_values(gold, i), _col_values(ind, j))]
            for i in range(k)]

    def search(i, used):
        if i == k:
            return results_equal(gold, _canon([tuple(r[j] for j in used) for r in ind]))
        return any(search(i + 1, used + [j]) for j in cand[i] if j not in used)

    return search(0, [])


def result_kind(gold, ind) -> str:
    """Why an agreement may be trivial: boolean | both_empty | single_row (stored result, after de-duplication)
    | multi_row | error. Judged on the stored result; both_empty needs the independent one empty too."""
    if gold is None or ind is None:
        return "error"
    if isinstance(gold, bool):
        return "boolean"
    if not gold and not ind:
        return "both_empty"
    return "single_row" if len(_canon(gold)) == 1 else "multi_row"


TRIVIAL_KINDS = ("boolean", "both_empty", "single_row")


def _jsonable(res):
    if isinstance(res, bool):
        return res
    return [[c[1] for c in r] for r in res]


@contextmanager
def _alarm(seconds: int):
    def handler(signum, frame):
        raise TimeoutError(f"query exceeded {seconds}s")
    try:
        old = signal.signal(signal.SIGALRM, handler)
    except ValueError:  # not main thread
        yield
        return
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def _run(ds, sparql: str, iri: str):
    try:
        with _alarm(QUERY_TIMEOUT_S):
            return normalise(ds.query(bind_person(sparql, iri))), None
    except Exception as exc:  # noqa: BLE001 - recorded per query
        return None, f"{type(exc).__name__}: {exc}"[:300]


def compare(items: list[dict], independent_dir: Path, collections: Path = COLLECTIONS) -> dict:
    datasets: dict[str, object] = {}
    agree, strict, disagreements, missing, per_item = 0, 0, [], [], []
    for it in items:
        rq = Path(independent_dir) / f"{it['qid']}.rq"
        if not rq.is_file():
            missing.append(it["qid"])
            continue
        if it["persona"] not in datasets:
            datasets.clear()  # one persona dataset in memory at a time
            datasets[it["persona"]] = load_persona_dataset(collection_dir(collections, it["source"]) / it["persona"])
        ds = datasets[it["persona"]]
        gold, gerr = _run(ds, it["sparqlQuery"], it["persona_iri"])
        ind, ierr = _run(ds, rq.read_text(encoding="utf-8"), it["persona_iri"])
        kind = result_kind(gold, ind)
        ok = gerr is None and ierr is None and results_equal_any_columns(gold, ind)
        per_item.append({"qid": it["qid"], "agree": bool(ok), "kind": kind, "trivial": kind in TRIVIAL_KINDS})
        if ok:
            agree += 1
            strict += results_equal(gold, ind)
            continue
        disagreements.append({
            "qid": it["qid"], "nlQuestion": it["nlQuestion"], "domain": it["domain"],
            "answerType": it["answerType"], "stored_sparql": it["sparqlQuery"],
            "independent_sparql": rq.read_text(encoding="utf-8"),
            "stored_result": None if gerr else _jsonable(gold), "stored_error": gerr,
            "independent_result": None if ierr else _jsonable(ind), "independent_error": ierr,
            "classification": "unclassified"})
    compared = agree + len(disagreements)
    nontriv = [x for x in per_item if not x["trivial"]]
    nt_agree = sum(x["agree"] for x in nontriv)
    kinds = [x["kind"] for x in per_item]
    return {"n_items": len(items), "n_compared": compared, "n_missing": len(missing),
            "missing": missing, "n_agree": agree,
            "agreement": (agree / compared) if compared else None,
            "n_nontrivial": len(nontriv), "n_nontrivial_agree": nt_agree,
            "agree_nontrivial": (nt_agree / len(nontriv)) if nontriv else None,
            "n_boolean": kinds.count("boolean"), "n_both_empty": kinds.count("both_empty"),
            "n_single_row": kinds.count("single_row"), "per_item": per_item,
            "trivial_definition": "trivial = stored result is boolean, or both results empty, or a single row after de-duplication",
            "n_strict_agree": strict,
            "strict_agreement": (strict / compared) if compared else None,
            "disagreements": disagreements}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--personas", choices=PERSONA_SETS, default="all")
    s.add_argument("--n", type=int, default=60)
    s.add_argument("--seed", type=int, default=2026)
    s.add_argument("--collections", type=Path, default=COLLECTIONS)
    s.add_argument("--out", required=True, type=Path)
    c = sub.add_parser("compare")
    c.add_argument("--items", required=True, type=Path)
    c.add_argument("--independent", required=True, type=Path)
    c.add_argument("--collections", type=Path, default=COLLECTIONS)
    c.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "sample":
        items = sample_questions(a.collections, a.personas, a.n, a.seed)
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "items.json").write_text(json.dumps(items, indent=1))
        paths = write_task_packet(items, a.out / "packets")
        print(f"{len(items)} items, {len(paths)} packets in {a.out / 'packets'}")
    else:
        items = json.loads(a.items.read_text())
        res = compare(items, a.independent, a.collections)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(res, indent=1))
        print(f"agree {res['n_agree']}/{res['n_compared']} (missing {res['n_missing']})")


if __name__ == "__main__":
    main()
