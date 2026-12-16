#!/usr/bin/env python3
"""Fetch RxNorm ingredient codes for the background-KG drugs into a committed CSV.

One-time (re)generation; the generator itself stays offline and reads
``ontology/data/rxnorm_codes.csv``. Uses the public NLM RxNav API (no key),
at most one request per second. Exits non-zero if any drug resolves to 0 or
more than 1 RxNorm ingredient (TTY IN or MIN).

Usage:  python scripts/fetch_rxnorm_codes.py
"""
from __future__ import annotations

import csv
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KG = ROOT / "ontology" / "background_kg.ttl"
OUT = ROOT / "ontology" / "data" / "rxnorm_codes.csv"
BASE = "https://rxnav.nlm.nih.gov"
ACCEPTED_TTY = {"IN", "MIN"}
COLUMNS = ["slug", "query", "rxcui", "name", "tty", "source_date", "note"]

# slug -> (query, note): the KG label is not an ingredient name for these.
MANUAL_QUERIES = {
    "rx_vitamin_d": ("cholecalciferol", "KG label is 'Vitamin D3 2000IU'; ingredient is cholecalciferol"),
    "rx_omega3": ("omega-3 acid ethyl esters", "KG label is 'Omega-3 Fish Oil'; RxNorm ingredient is the ethyl esters"),
    "rx_aspirin_100": ("aspirin", "KG label is 'Aspirin 100mg (OTC)'; strength/OTC stripped"),
}


class ResolveError(Exception):
    pass


def http_get(path: str, **params) -> dict:
    time.sleep(1.0)  # politeness: <= 1 request/second
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def resolve(slug: str, query: str, get=http_get) -> tuple[str, str, str]:
    """Return (rxcui, name, tty) for the single IN/MIN concept matching ``query``."""
    ids = get("/REST/rxcui.json", name=query, search=2).get("idGroup", {}).get("rxnormId") or []
    found = []
    for rxcui in ids:
        p = get(f"/REST/rxcui/{rxcui}/properties.json")["properties"]
        if p["tty"] in ACCEPTED_TTY:
            found.append((rxcui, p["name"], p["tty"]))
    if len(found) != 1:
        raise ResolveError(f"{slug}: query {query!r} gave {len(ids)} rxcui(s), "
                           f"{len(found)} with TTY in {sorted(ACCEPTED_TTY)}")
    return found[0]


def kg_drugs(path: Path = KG) -> list[tuple[str, str]]:
    """(slug, label) for every ``data:rx_*`` MedicationKnowledge in the KG."""
    text = path.read_text(encoding="utf-8")
    return re.findall(r'^data:(rx_\w+) a fhir:MedicationKnowledge ;\s+rdfs:label "([^"]+)"@en', text, re.M)


def main() -> int:
    drugs = kg_drugs()
    if not drugs:
        print("no rx_* drugs found in KG", file=sys.stderr)
        return 1
    source_date = http_get("/REST/version.json")["version"]
    rows, failed = [], False
    for slug, label in drugs:
        query, note = MANUAL_QUERIES.get(slug, (label, ""))
        try:
            rxcui, name, tty = resolve(slug, query)
        except ResolveError as e:
            print(e, file=sys.stderr)
            failed = True
            continue
        rows.append(dict(slug=slug, query=query, rxcui=rxcui, name=name, tty=tty,
                         source_date=source_date, note=note))
    if failed:
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} rows to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
