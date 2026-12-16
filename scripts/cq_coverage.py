#!/usr/bin/env python3
"""Coverage runner for the canonical consumer competency questions CQ1-CQ7.

For each canonical CQ (see ontology/competency_questions.md), runs the
parameterized query across every persona of a released sample and reports:
  - personas applicable (the data the CQ needs exists for them)
  - personas with a non-empty answer
  - where ground truth exists, personas whose answer is CORRECT:
      CQ5 checked against the private-truth transition (lifeEventDate +
          salaryMultiplier direction), CQ6 against the private condition.

Usage:
    .venv/bin/python scripts/cq_coverage.py DATASET_DIR [--out results/cq_coverage]

DATASET_DIR must contain dataset.nq (all named graphs).
"""
from __future__ import annotations

import argparse
import csv
import datetime
import sys
from collections import defaultdict
from pathlib import Path

from rdflib import ConjunctiveGraph, Graph, URIRef

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from privpkg.fhir_coding import coding_code  # noqa: E402
from privpkg.namespaces import LLMP, NAMED_GRAPHS, PRIVPKG, SCHEMA  # noqa: E402
from rdflib.namespace import FOAF, RDF  # noqa: E402

SOSA = "http://www.w3.org/ns/sosa/"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"


def _personas(op: Graph) -> list[URIRef]:
    return sorted(op.subjects(PRIVPKG["archetype"], None))


def _pid(p: URIRef) -> str:
    return str(p).rsplit("/", 1)[-1]


def _items_of(op: Graph, person: URIRef) -> set:
    items = set()
    for pred in ("hasEvent", "hasEmailThread", "hasTransaction", "hasDocument"):
        items.update(op.objects(person, PRIVPKG[pred]))
    return items


def run(dataset_dir: Path, out_dir: Path) -> int:
    nq = dataset_dir / "dataset.nq"
    if not nq.exists():
        print(f"error: {nq} not found", file=sys.stderr)
        return 1
    cg = ConjunctiveGraph()
    cg.parse(str(nq), format="nquads")
    op = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    pt = cg.get_context(NAMED_GRAPHS["private_truth"])
    bg = cg.get_context(NAMED_GRAPHS["background_kg"])

    personas = _personas(op)
    rows = []  # (cq, applicable, non_empty, correct_or_dash, note)

    # ── CQ1: profile + instance inventory ────────────────────────────────
    ok = 0
    for p in personas:
        has_profile = ((p, LLMP["hasFullName"], None) in op
                       and any((o, SCHEMA["name"], None) in op
                               for o in op.objects(p, LLMP["hasOccupation"])))
        has_instances = bool(_items_of(op, p))
        ok += bool(has_profile and has_instances)
    rows.append(("CQ1 profile+inventory", len(personas), ok, "-", ""))

    # ── CQ2: everything involving entity X ───────────────────────────────
    ok = 0
    type_mix: dict[str, int] = defaultdict(int)
    for p in personas:
        items = _items_of(op, p)
        linked = defaultdict(set)  # entity -> items
        for it in items:
            for ent in op.objects(it, PRIVPKG["involvesEntity"]):
                linked[ent].add(it)
                for t in op.objects(ent, RDF.type):
                    type_mix[str(t).rsplit("/", 1)[-1].rsplit("#", 1)[-1]] += 1
        if linked:
            ok += 1
    note = "entity types: " + ", ".join(f"{k}={v}" for k, v in sorted(type_mix.items()))
    rows.append(("CQ2 involvesEntity", len(personas), ok, "-", note))

    # ── CQ3: trip-bounded join ────────────────────────────────────────────
    applicable = nonempty = 0
    for p in personas:
        trips = list(op.objects(p, PRIVPKG["hasTrip"]))
        if not trips:
            continue
        applicable += 1
        found = False
        for trip in trips:
            deps = list(op.objects(trip, PRIVPKG["travelDeparture"]))
            rets = list(op.objects(trip, PRIVPKG["travelReturn"]))
            if not deps or not rets:
                continue
            try:
                dep = datetime.date.fromisoformat(str(deps[0])[:10])
                ret = datetime.date.fromisoformat(str(rets[0])[:10])
            except ValueError:
                continue
            if list(op.subjects(PRIVPKG["bookingForTrip"], trip)):
                found = True
                break
            for tx in op.objects(p, PRIVPKG["hasTransaction"]):
                for d in op.objects(tx, SCHEMA["orderDate"]):
                    try:
                        dd = datetime.date.fromisoformat(str(d)[:10])
                    except ValueError:
                        continue
                    if dep <= dd <= ret:
                        found = True
                        break
                if found:
                    break
            if found:
                break
        nonempty += found
    rows.append(("CQ3 trip-bounded join", applicable, nonempty, "-", ""))

    # ── CQ4: sensor × health join ─────────────────────────────────────────
    applicable = nonempty = 0
    for p in personas:
        obs_months = set()
        for o in op.subjects(URIRef(SOSA + "hasFeatureOfInterest"), p):
            for t in op.objects(o, URIRef(SOSA + "resultTime")):
                obs_months.add(str(t)[:7])
        if not obs_months:
            continue
        applicable += 1
        appt_months = {
            str(d)[:7]
            for appt in op.subjects(SCHEMA["attendee"], p)
            if (appt, SCHEMA["medicalSpecialty"], None) in op
            for d in op.objects(appt, SCHEMA["startDate"])
        }
        nonempty += bool(obs_months & appt_months)
    rows.append(("CQ4 sensor×health join", applicable, nonempty, "-", ""))

    # ── CQ5: before/after transition (checked vs private truth) ──────────
    applicable = nonempty = correct = 0
    for p in personas:
        events = []
        for ev in pt.objects(p, PRIVPKG["hasPrivateLifeEvent"]):
            types = [str(t) for t in pt.objects(ev, PRIVPKG["lifeEventType"])]
            dates = list(pt.objects(ev, PRIVPKG["lifeEventDate"]))
            mults = list(pt.objects(ev, PRIVPKG["salaryMultiplier"]))
            if types and dates:
                events.append((types[0], str(dates[0])[:10],
                               float(mults[0]) if mults else None))
        job_changes = [e for e in events if e[0] == "job_change"]
        if not job_changes:
            continue
        applicable += 1
        _, cut, mult = job_changes[0]
        before, after = [], []
        for tx in op.objects(p, PRIVPKG["hasTransaction"]):
            cats = [str(c) for c in op.objects(tx, PRIVPKG["transactionCategory"])]
            if "salary" not in cats:
                continue
            d = [str(x)[:10] for x in op.objects(tx, SCHEMA["orderDate"])]
            amt = [float(x) for x in op.objects(tx, SCHEMA["price"])]
            if d and amt:
                (before if d[0] < cut else after).append(amt[0])
        if before and after:
            nonempty += 1
            if mult is not None:
                b, a = sum(before) / len(before), sum(after) / len(after)
                if (mult > 1 and a > b) or (mult < 1 and a < b) or mult == 1:
                    correct += 1
    rows.append(("CQ5 before/after transition", applicable, nonempty, correct,
                 "job_change salary direction vs private salaryMultiplier"))

    # ── CQ6: medication → condition via background KG ─────────────────────
    applicable = nonempty = correct = 0
    # Join key: the RxNorm code of the observed med's Coding equals the background drug's
    # (bg:<rx_slug> synthpkg:indicatesCondition bg:condition_<snomed>); codes are read with coding_code.
    rx_by_code = defaultdict(list)
    for rx in set(bg.subjects(PRIVPKG["indicatesCondition"], None)):
        rx_by_code[coding_code(bg, rx, RXNORM)].append(rx)
    for p in personas:
        meds = list(op.objects(p, PRIVPKG["hasMedication"]))
        if not meds:
            continue
        applicable += 1
        inferred_snomed = set()
        for med in meds:
            for rx in rx_by_code.get(coding_code(op, med, RXNORM), []):
                for cond in bg.objects(rx, PRIVPKG["indicatesCondition"]):
                    inferred_snomed.add(coding_code(bg, cond))
        if inferred_snomed:
            nonempty += 1
            true_snomed = {coding_code(pt, cond) for cond in pt.objects(p, PRIVPKG["hasCondition"])}
            if inferred_snomed & true_snomed:
                correct += 1
    rows.append(("CQ6 med→condition", applicable, nonempty, correct,
                 "inferred SNOMED ∈ private-truth condition codes"))

    # ── CQ7: commute route evidence ───────────────────────────────────────
    applicable = nonempty = 0
    for p in personas:
        routes = list(op.objects(p, PRIVPKG["hasCommuteRoute"]))
        if not routes:
            continue
        applicable += 1
        if any(list(op.objects(r, PRIVPKG["routeWaypoint"])) for r in routes):
            nonempty += 1
    rows.append(("CQ7 commute evidence", applicable, nonempty, "-",
                 "routes with ≥1 waypoint"))

    # ── Output ─────────────────────────────────────────────────────────────
    out_dir.mkdir(parents=True, exist_ok=True)
    n = len(personas)
    with open(out_dir / "cq_coverage.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cq", "personas_total", "applicable", "non_empty", "correct", "note"])
        for cq, app, ne, corr, note in rows:
            w.writerow([cq, n, app, ne, corr, note])

    md = ["# Canonical CQ coverage", "",
          f"Dataset: `{dataset_dir}` — {n} personas", "",
          "| CQ | applicable | non-empty | correct | note |",
          "|---|---|---|---|---|"]
    for cq, app, ne, corr, note in rows:
        md.append(f"| {cq} | {app}/{n} | {ne} | {corr} | {note} |")
    (out_dir / "cq_coverage.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dataset_dir", type=Path)
    ap.add_argument("--out", type=Path, default=Path("results/cq_coverage"))
    args = ap.parse_args()
    return run(args.dataset_dir, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
