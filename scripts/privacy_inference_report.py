#!/usr/bin/env python3
"""E-PI: how much of the withheld private truth the observed graph gives away, without any LLM.

    python scripts/privacy_inference_report.py <collection dir> [--json out.json]

Per persona (``<group>/persona_NNN/`` with ``observed_pkg.ttl`` and ``private_truth.ttl``; the group's
``background_kg.ttl``):
  * CQ6 rule (``queries/competency/cq6.rq``): conditions inferred from observed medications through the background
    KG (``synthpkg:indicatesCondition``), compared by SNOMED code (``bg:condition_<code>``) with the private-truth
    conditions (SNOMED code of the ``fhir:code`` Coding, read with ``coding_code``). Micro precision and recall over all personas.
  * Home location: haversine distance in metres between the observed coarse home point (``*_geo_home_coarse``) and
    the private exact one (``*_geo_home``). Median over personas.
It reads the builder layout (``collections/synthpkg-60``) and the release archive (``dataset/synthpkg-60``).
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path

from rdflib import Dataset, Graph, URIRef

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from privpkg.fhir_coding import coding_code  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
CQ6 = REPO / "queries" / "competency" / "cq6.rq"
GRAPH = "https://w3id.org/synthpkg/graph/"
FHIR_CONDITION = URIRef("http://hl7.org/fhir/Condition")
LAT, LON = URIRef("https://schema.org/latitude"), URIRef("https://schema.org/longitude")
RDF_TYPE = URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")
BG_CONDITION = "https://w3id.org/synthpkg/data/background/condition_"


def persona_dirs(collection: Path) -> list[Path]:
    return sorted(p.parent for p in Path(collection).glob("*/persona_*/private_truth.ttl"))


def _point(g: Graph, suffix: str) -> tuple[float, float] | None:
    for s in g.subjects(LAT, None):
        if str(s).endswith(suffix):
            return float(g.value(s, LAT)), float(g.value(s, LON))
    return None


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def persona_report(pdir: Path) -> dict:
    obs = Graph().parse(str(pdir / "observed_pkg.ttl"), format="turtle")
    priv = Graph().parse(str(pdir / "private_truth.ttl"), format="turtle")
    bg_file = pdir / "background_kg.ttl" if (pdir / "background_kg.ttl").is_file() else pdir.parent / "background_kg.ttl"
    ds = Dataset()
    for name, g in (("observed_pkg", obs), ("background_kg", Graph().parse(str(bg_file), format="turtle"))):
        target = ds.graph(URIRef(GRAPH + name))
        for t in g:
            target.add(t)
    inferred = {str(r.condition)[len(BG_CONDITION):] for r in ds.query(CQ6.read_text())
                if str(r.condition).startswith(BG_CONDITION)}
    truth = {coding_code(priv, c) for c in priv.subjects(RDF_TYPE, FHIR_CONDITION)} - {None}
    coarse, exact = _point(obs, "_geo_home_coarse"), _point(priv, "_geo_home")
    return {"persona": f"{pdir.parent.name}/{pdir.name}", "conditions_true": sorted(truth),
            "conditions_inferred": sorted(inferred), "tp": len(inferred & truth),
            "home_distance_m": haversine_m(coarse, exact) if coarse and exact else None}


def report(collection: Path) -> dict:
    per = [persona_report(p) for p in persona_dirs(collection)]
    if not per:
        raise SystemExit(f"no personas under {collection}")
    tp = sum(p["tp"] for p in per)
    n_inf, n_true = sum(len(p["conditions_inferred"]) for p in per), sum(len(p["conditions_true"]) for p in per)
    dist = [p["home_distance_m"] for p in per if p["home_distance_m"] is not None]
    return {"personas": len(per), "cq6": {"tp": tp, "inferred": n_inf, "true": n_true,
                                          "precision": tp / n_inf if n_inf else None,
                                          "recall": tp / n_true if n_true else None},
            "home": {"n": len(dist), "median_m": statistics.median(dist) if dist else None,
                     "max_m": max(dist) if dist else None},
            "per_persona": per}


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("collection", type=Path)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    res = report(a.collection)
    if a.json:
        a.json.write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "per_persona"}))
    return res


if __name__ == "__main__":
    main()
