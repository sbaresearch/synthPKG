"""Write a manual-validation sheet for the QA benchmark: 3 questions per template for the nine evaluated templates.

Each row has the question, the reference SPARQL, the reference answer and the evidence a reviewer needs to check
the answer (the relevant records of the persona's observed graph). The reviewer fills in the verdict and comment.

    python scripts/qa_validation_sheet.py --dataset data/synthpkg-60-v1.0 --out-dir out/qa-validation

Needs the extracted SynthPKG-60 archive (benchmark/qa and dataset/) and openpyxl for the .xlsx file. No model calls.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
QA = REPO / "results" / "eval-r3" / "qa-eval-48"
COLUMNS = ["id", "template", "persona", "question", "gold SPARQL", "gold answer", "evidence",
           "reviewer verdict (Yes/No/Not sure)", "comment"]
PREFIX = ("PREFIX synthpkg: <https://w3id.org/synthpkg/> PREFIX schema: <https://schema.org/> "
          "PREFIX foaf: <http://xmlns.com/foaf/0.1/> PREFIX llmp: <https://w3id.org/llm-persona#> ")


def sample(rows: list[dict], per_template: int = 3, seed: int = 0) -> list[dict]:
    """Pick `per_template` rows per template, preferring personas not used yet (across the whole sheet)."""
    rng = random.Random(seed)
    used: set[str] = set()
    picked: list[dict] = []
    for tid in sorted({r["template_id"] for r in rows}):
        pool = sorted((r for r in rows if r["template_id"] == tid), key=lambda r: (r["persona"], r["qid"]))
        rng.shuffle(pool)
        pool.sort(key=lambda r: r["persona"] in used)  # stable: unused personas first
        chosen = []
        for r in pool:
            if len(chosen) < per_template and r["persona"] not in {c["persona"] for c in chosen}:
                chosen.append(r)
        chosen += [r for r in pool if r not in chosen][:per_template - len(chosen)]
        used |= {r["persona"] for r in chosen}
        picked += chosen
    return picked


def _answer(value) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, list):
        return ", ".join(" / ".join(map(str, v)) if isinstance(v, list) else str(v) for v in value)
    return str(value)


def _select(graph, text: str) -> list[tuple]:
    return [tuple(str(x) for x in row) for row in graph.query(PREFIX + text)]


def evidence(graph, pid: str, template: str, question: str) -> str:
    """Compact text with the observed-graph records behind the answer."""
    p = f"<{pid}>"
    arg = (re.findall(r'"([^"]+)"', question) or [""])[0]
    if template == "t07":
        rows = _select(graph, f"SELECT ?c (COUNT(DISTINCT ?t) AS ?n) WHERE {{ {p} synthpkg:hasTransaction ?t . "
                              f"?t synthpkg:transactionCategory ?c }} GROUP BY ?c ORDER BY DESC(?n) ?c")
        return "Transactions per category: " + "; ".join(f"{c} {n}" for c, n in rows)
    if template == "t09":
        rows = _select(graph, f"SELECT ?c (COUNT(DISTINCT ?t) AS ?n) WHERE {{ {p} synthpkg:hasTransaction ?t . "
                              f"?t schema:priceCurrency ?c }} GROUP BY ?c")
        return "Transaction currencies: " + "; ".join(f"{c} ({n} transactions)" for c, n in rows)
    if template in ("t18", "t19"):
        rows = _select(graph, f"SELECT ?r ?n WHERE {{ {p} schema:knows ?c . ?c synthpkg:contactRole ?r ; "
                              f"foaf:name ?n }} ORDER BY ?r ?n")
        roles: dict[str, list[str]] = {}
        for r, n in rows:
            roles.setdefault(r, []).append(n)
        return "Contacts by role: " + "; ".join(f"{r} ({len(v)}): {', '.join(v)}" for r, v in sorted(roles.items()))
    if template == "t20":
        rows = _select(graph, f"SELECT ?p ?o WHERE {{ {p} llmp:hasHomeLocation ?h . ?h ?p ?o . "
                              f"FILTER(?p != <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>) }} ORDER BY ?p")
        return "Home location: " + "; ".join(f"{k.rsplit('/', 1)[-1]} = {v}" for k, v in rows)
    if template == "t24":
        rows = _select(graph, f"SELECT ?t (COUNT(?v) AS ?n) WHERE {{ {p} synthpkg:hasLocationVisit ?v . "
                              f"?v synthpkg:visitPurpose ?t }} GROUP BY ?t ORDER BY ?t")
        return "Visit purposes (number of visits): " + "; ".join(f"{t} {n}" for t, n in rows)
    if template == "t35":
        contacts = [r[0] for r in _select(graph, f"SELECT DISTINCT ?n WHERE {{ {p} schema:knows ?c . "
                                                 f"?c foaf:name ?n }} ORDER BY ?n")]
        called = [r[0] for r in _select(graph, f"SELECT DISTINCT ?n WHERE {{ {p} synthpkg:hasCall ?k . "
                                               f"?k synthpkg:callWith ?c . ?c foaf:name ?n }} ORDER BY ?n")]
        return (f"Contacts ({len(contacts)}): {', '.join(contacts)}\n"
                f"People with a call record ({len(called)}): {', '.join(called)}")
    if template == "t51":
        rows = _select(graph, f"SELECT DISTINCT ?n WHERE {{ ?e schema:attendee {p} ; synthpkg:isRecurring true ; "
                              f"schema:name ?n }} ORDER BY ?n")
        return f'Recurring meetings ({len(rows)}): ' + "; ".join(r[0] for r in rows) + f'\nAsked title: "{arg}"'
    if template == "t56":
        apps = _select(graph, f"SELECT DISTINCT ?d ?s WHERE {{ ?a schema:attendee {p} ; schema:medicalSpecialty ?s ; "
                              f"schema:startDate ?d . FILTER(SUBSTR(STR(?d), 1, 7) = \"{arg}\") }} ORDER BY ?d")
        pharm = _select(graph, f"SELECT DISTINCT ?d WHERE {{ {p} synthpkg:hasTransaction ?t . "
                               f"?t synthpkg:transactionCategory ?c ; schema:orderDate ?d . "
                               f"FILTER(STR(?c) = 'pharmacy' && SUBSTR(STR(?d), 1, 7) = \"{arg}\") }} ORDER BY ?d")
        return (f"Month {arg}\nMedical appointments ({len(apps)}): " + "; ".join(f"{d} {s}" for d, s in apps)
                + f"\nPharmacy transactions ({len(pharm)}): " + "; ".join(r[0] for r in pharm))
    raise ValueError(f"No evidence recipe for template {template}")


def build(dataset: Path, per_template: int = 3, seed: int = 0) -> list[dict]:
    from rdflib import Graph
    rows = json.loads((QA / "question-results.json").read_text())
    out = []
    for r in sample(rows, per_template, seed):
        persona = r["persona"]
        questions = json.loads((dataset / "benchmark" / "qa" / persona / "qa_questions.json").read_text())
        q = next(x for x in questions if x["qid"] == r["qid"])
        pid = re.search(r"<(https://w3id.org/synthpkg/data/[^>]+)>", q["gold_query"]).group(1)
        graph = Graph().parse(dataset / "dataset" / "synthpkg-60" / persona / "observed_pkg.ttl")
        out.append(dict(zip(COLUMNS, [
            f"{persona}/{r['qid']}", r["template_id"], persona, q["nl"], q["gold_query"], _answer(q["gold_answer"]),
            evidence(graph, pid, r["template_id"], q["nl"]), "", ""])))
    return out


def write(rows: list[dict], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "qa-validation-sheet.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    wb = Workbook()
    ws = wb.active
    ws.title = "QA validation"
    ws.append(COLUMNS)
    for r in rows:
        ws.append([r[c] for c in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for col, width in zip("ABCDEFGHI", (28, 9, 24, 45, 60, 35, 70, 18, 30)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    wb.save(out_dir / "qa-validation-sheet.xlsx")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", type=Path, required=True, help="extracted synthpkg-60-v1.0 directory")
    ap.add_argument("--out-dir", type=Path, required=True, help="directory for qa-validation-sheet.xlsx/.csv")
    ap.add_argument("--per-template", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    rows = build(args.dataset, args.per_template, args.seed)
    write(rows, args.out_dir)
    print(f"{len(rows)} rows over {len({r['template'] for r in rows})} templates -> {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
