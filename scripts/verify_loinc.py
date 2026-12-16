#!/usr/bin/env python3
"""Check every LOINC alignment in the ontology against LOINC itself.

A LOINC code asserted from memory looks exactly like a correct one, and
`skos:exactMatch` is a strong claim: it says the two concepts are the same, so
a wrong code silently mislabels every observation in the sensor domain. Two
of the ten alignments here hinge on the unit system alone -- creatinine in
µmol/L and LDL in mmol/L are the [Moles/volume] concepts, not the mass/volume
ones a name search returns first -- which is not the kind of distinction that
survives being remembered.

So the ontology records each code's LOINC long common name locally
(`loinc:41950-7 rdfs:label "Number of steps in 24 hour Measured"`), and this
script re-fetches those names from the NLM Clinical Table Search Service and
compares. A mismatch means either the recorded name is wrong or LOINC has
changed the concept; either way the alignment needs a human.

The NLM service is public and needs no key. loinc.org itself rejects
programmatic fetches (HTTP 403), which is why the check goes through NLM.

Usage:
    .venv/bin/python scripts/verify_loinc.py                  # check
    .venv/bin/python scripts/verify_loinc.py --out-dir results/paper
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from rdflib import Graph, URIRef
from rdflib.namespace import RDFS, SKOS

REPO = Path(__file__).resolve().parent.parent
ONTOLOGY = REPO / "ontology" / "synthpkg.ttl"
LOINC_NS = "https://loinc.org/"
NLM_ENDPOINT = "https://clinicaltables.nlm.nih.gov/api/loinc_items/v3/search"
TIMEOUT = 20


def alignments(onto: Graph) -> list[tuple[str, str, str]]:
    """``(term, code, recorded name)`` for every LOINC skos:exactMatch."""
    out = []
    for subject, _p, target in onto.triples((None, SKOS.exactMatch, None)):
        if not isinstance(target, URIRef) or not str(target).startswith(LOINC_NS):
            continue
        code = str(target)[len(LOINC_NS):].strip("/")
        recorded = [str(o) for o in onto.objects(target, RDFS.label)]
        out.append((str(subject), code, recorded[0] if recorded else ""))
    return sorted(out, key=lambda r: r[1])


def loinc_name(code: str) -> str | None:
    """LOINC long common name for ``code``, or None if the service has no
    exact row for it. Raises OSError when the service is unreachable."""
    query = urllib.parse.urlencode({
        "terms": code, "df": "LOINC_NUM,LONG_COMMON_NAME", "maxList": "10"})
    with urllib.request.urlopen(f"{NLM_ENDPOINT}?{query}", timeout=TIMEOUT) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    for row in payload[3] or []:
        if row[0] == code:
            return row[1]
    return None


def verify() -> tuple[list[dict], list[str]]:
    onto = Graph()
    onto.parse(str(ONTOLOGY), format="turtle")
    rows, problems = [], []
    for term, code, recorded in alignments(onto):
        short = term.replace("https://w3id.org/synthpkg/", "synthpkg:")
        try:
            fetched = loinc_name(code)
        except (urllib.error.URLError, OSError) as exc:
            raise OSError(f"NLM service unreachable: {exc}") from exc
        if fetched is None:
            status = "code not found in LOINC"
            problems.append(f"{short} -> {code}: {status}")
        elif not recorded:
            status = "no name recorded in the ontology"
            problems.append(f"{short} -> {code}: {status} (LOINC says {fetched!r})")
        elif fetched.strip() != recorded.strip():
            status = "recorded name differs from LOINC"
            problems.append(f"{short} -> {code}: recorded {recorded!r}, "
                            f"LOINC says {fetched!r}")
        else:
            status = "verified"
        rows.append({"term": short, "loinc_code": code,
                     "recorded_name": recorded, "loinc_name": fetched or "",
                     "status": status})
    return rows, problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    try:
        rows, problems = verify()
    except OSError as exc:
        print(f"cannot verify: {exc}")
        return 2

    for r in rows:
        mark = "ok " if r["status"] == "verified" else "!! "
        print(f"  {mark}{r['term']:<38} {r['loinc_code']:<9} {r['loinc_name']}")
    print(f"\n{sum(1 for r in rows if r['status'] == 'verified')}/{len(rows)} "
          f"alignments verified against the NLM Clinical Table Search Service")

    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        path = args.out_dir / "loinc_verification.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {path}")

    if problems:
        print("\nproblems:")
        for p in problems:
            print("  " + p)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
