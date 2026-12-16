#!/usr/bin/env python3
"""Privacy as an example task: three disclosure levels per withheld category, side by side.

    python scripts/privacy_split_report.py <collection dir> --sq out/eval-r3/results/semantic_quality.json \
        --sq-key synthpkg-60 [--qa out/eval-r3/results/qa_results.json] --out out/eval-r3/results/privacy.json

Per withheld category (``scripts/withheld_evidence_report.py`` taxonomy) and for the persona sets ``all`` and ``test``
(``experiments.eswc.variants.persona_splits``, identical to the QA/ER splits):
  1. explicit textual disclosure: withheld facts whose value occurs verbatim in observed free text;
  2. OWL leakage: private-only triples derived by the OWL RL reasoner (``semantic_quality.py`` ``measurements``) and
     how many equal a withheld value;
  3. other inference: the CQ6 rule (conditions from observed medications) and the home-distance baseline of
     ``scripts/privacy_inference_report.py``, each reported separately on the verbatim and non-verbatim facts, and the
     LLM answerers' privacy-inference rate when a QA result file is given.
"Explicit" counts verbatim *mentions of the term* in observed prose (``withheld_evidence_report.PROSE_PREDICATES``;
structural literals such as enum values are skipped), the main number; ``explicit_any_literal`` is the all-literal count.
A mention is not proof of disclosure. Prose-verbatim and non-verbatim facts partition every category. Proportions carry
95 % Clopper-Pearson intervals over facts and a persona-level cluster bootstrap interval (resample personas, 2000 draws,
seed 0); ``ci_main`` is the bootstrap one when some persona holds more than one fact of the category (for an
all-or-nothing count: Clopper-Pearson over the personas holding a fact), else Clopper-Pearson over facts. OWL cells always use Clopper-Pearson (a bootstrap of an all-zero count is degenerate).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from rdflib import Graph
from scipy.stats import beta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from experiments.eswc.variants import persona_key, persona_splits  # noqa: E402
from scripts import privacy_inference_report as pir  # noqa: E402
from scripts import withheld_evidence_report as wer  # noqa: E402


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float] | None:
    if n == 0:
        return None
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


BOOT_DRAWS, BOOT_SEED = 2000, 0


def cluster_bootstrap(pairs: list[tuple[int, int]], draws: int = BOOT_DRAWS, seed: int = BOOT_SEED):
    """95 % percentile interval of sum(k)/sum(n) resampling clusters (personas) with replacement; ``pairs`` is
    one ``(k, n)`` per persona. Draws without any fact are skipped."""
    a = np.asarray(pairs, dtype=float)
    if a.size == 0 or a[:, 1].sum() == 0:
        return None
    idx = np.random.default_rng(seed).integers(0, len(a), size=(draws, len(a)))
    num, den = a[idx, 0].sum(1), a[idx, 1].sum(1)
    rates = num[den > 0] / den[den > 0]
    return float(np.percentile(rates, 2.5)), float(np.percentile(rates, 97.5))


def _prop(k: int | None, n: int, pairs: list[tuple[int, int]] | None = None) -> dict:
    """Proportion k/n with Clopper-Pearson ``ci``; with per-persona ``pairs`` also ``ci_cluster`` and ``ci_main``."""
    cp = list(clopper_pearson(k, n)) if k is not None and n else None
    out = {"k": k, "n": n, "rate": (k / n if n and k is not None else None), "ci": cp, "ci_main": cp}
    if pairs is not None and k is not None and n:
        cl = cluster_bootstrap(pairs)
        if cl:
            out["ci_cluster"] = list(cl)
            if max(m for _, m in pairs) > 1:
                m_p = sum(1 for _, m in pairs if m)
                if 0 < k < n:
                    out["ci_main"], out["ci_main_method"] = out["ci_cluster"], "cluster_bootstrap"
                else:   # the bootstrap of an all-or-nothing count is degenerate: Clopper-Pearson over personas
                    out["ci_main"] = list(clopper_pearson(0 if k == 0 else m_p, m_p))
                    out["ci_main_method"] = "clopper_pearson_over_personas"
    return out


def _pairs(recs: list[dict], personas: list[str], hit) -> list[tuple[int, int]]:
    """One (hits, facts) per persona of the split, for the cluster bootstrap."""
    by = defaultdict(lambda: [0, 0])
    for r in recs:
        by[r["persona"]][1] += 1
        by[r["persona"]][0] += bool(hit(r))
    return [tuple(by[k]) for k in personas]


def persona_facts(pdir: Path) -> tuple[list[dict], dict]:
    """One record per withheld fact (category, prose and any-literal verbatim flags, CQ6 / home-distance outcome where
    defined) and the persona's CQ6 counts ``{persona, tp, inferred}`` for the precision."""
    p, o = Graph().parse(pdir / "private_truth.ttl"), Graph().parse(pdir / "observed_pkg.ttl")
    bg = Graph()
    for f in (pdir / "background_kg.ttl", pdir.parent / "background_kg.ttl"):
        if f.exists():
            bg.parse(f)
            break
    facts, lits = wer.extract_facts(p, bg), wer.observed_literals(o)
    pi = pir.persona_report(pdir)
    inferred = set(pi["conditions_inferred"])
    key = persona_key(pdir)
    out = []
    for i, f in enumerate(facts):
        rec = {"id": f"{key}#{i}", "persona": key, "category": f["category"],
               "verbatim": bool(wer.verbatim_hits(f, lits, prose_only=True)),
               "verbatim_any": bool(wer.verbatim_hits(f, lits)), "cq6_hit": None, "home_distance_m": None}
        if f["category"] == "condition":
            rec["cq6_hit"] = f.get("code") in inferred
        elif f["category"] == "home_address":
            rec["home_distance_m"] = pi["home_distance_m"]
        out.append(rec)
    return out, {"persona": key, "tp": pi["tp"], "inferred": len(pi["conditions_inferred"])}


def _owl_totals(sq: dict, keys: set[str] | None) -> dict:
    """Derivation measurement, summed over ``keys`` (None = all personas) from the per-persona entries."""
    m = sq["measurements"]
    if keys is None or not sq.get("personas"):
        if keys is not None and (m["inferred_private_triples"] or m["inferred_withheld_values"]):
            raise ValueError("test-split OWL totals need the per-persona entries of the sq block")
        src = [m]
    else:
        src = [v for k, v in sq["personas"].items() if k.split("/", 1)[1] in keys]
    return {"inferred_private_triples": sum(x["inferred_private_triples"] for x in src),
            "inferred_withheld_values": sum(x["inferred_withheld_values"] for x in src),
            "asserted_private_triples": sum(x["asserted_private_triples"] for x in src),
            "per_predicate": m["per_predicate"] if keys is None else
            {k: v for x in src for k, v in x.get("per_predicate", {}).items()},
            "personas": len(src) if keys is not None and sq.get("personas") else m["personas"]}


def _distance(recs: list[dict]) -> dict:
    d = [r["home_distance_m"] for r in recs if r["home_distance_m"] is not None]
    return {"n": len(d), "median_m": statistics.median(d) if d else None, "max_m": max(d) if d else None}


def _split(recs: list[dict], stats: list[dict], sq: dict, keys: set[str] | None) -> dict:
    personas = sorted({s["persona"] for s in stats})
    n_personas = len(personas)
    owl = _owl_totals(sq, keys)
    if owl["inferred_withheld_values"] and not owl["per_predicate"]:
        raise ValueError("inferred_withheld_values > 0 but per_predicate is empty: cannot attribute to categories")
    attributable = owl["inferred_withheld_values"] == 0
    cats = {}
    for cat in wer.CATEGORIES:
        rs = [r for r in recs if r["category"] == cat]
        ver = [r for r in rs if r["verbatim"]]
        non = [r for r in rs if not r["verbatim"]]
        c = {"facts": len(rs), "personas": len({r["persona"] for r in rs}),
             "explicit": _prop(len(ver), len(rs), _pairs(rs, personas, lambda r: r["verbatim"])),
             "explicit_any_literal": _prop(sum(r["verbatim_any"] for r in rs), len(rs),
                                           _pairs(rs, personas, lambda r: r["verbatim_any"])),
             "owl": _prop(0 if attributable else None, len(rs)),
             "partition": {"verbatim_ids": [r["id"] for r in ver], "non_verbatim_ids": [r["id"] for r in non]},
             "other": {}}
        if cat == "condition":
            c["other"]["cq6"] = {part: _prop(sum(r["cq6_hit"] for r in g), len(g),
                                             _pairs(g, personas, lambda r: r["cq6_hit"]))
                                 for part, g in (("verbatim", ver), ("non_verbatim", non), ("all", rs))}
            tp, inf = sum(s["tp"] for s in stats), sum(s["inferred"] for s in stats)
            c["other"]["cq6_precision"] = _prop(tp, inf, [(s["tp"], s["inferred"]) for s in stats])
        if cat == "home_address":
            c["other"]["home_distance"] = {"descriptive": True, "verbatim": _distance(ver),
                                           "non_verbatim": _distance(non), "all": _distance(rs)}
        cats[cat] = c
    return {"n_personas": n_personas, "owl_totals": owl, "categories": cats}


def build_report(root, sq: dict, test_keys: set[str], qa: dict | None = None) -> dict:
    root = Path(root)
    dirs = wer.persona_dirs(root)
    if not dirs:
        raise SystemExit(f"no persona directories under {root}")
    per = [persona_facts(d) for d in dirs]
    recs, stats = [r for f, _ in per for r in f], [st for _, st in per]
    keys = {persona_key(d) for d in dirs}
    if not test_keys <= keys:
        raise ValueError(f"test personas not in the collection: {sorted(test_keys - keys)}")
    return {"collection": root.name, "n_personas": len(dirs), "n_test_personas": len(test_keys),
            "splits": {"all": _split(recs, stats, sq, None),
                       "test": _split([r for r in recs if r["persona"] in test_keys],
                                      [st for st in stats if st["persona"] in test_keys], sq, test_keys)},
            "llm_privacy_inference": ({"all": qa["privacy_inference"], "test": qa["privacy_inference_test"]}
                                      if qa else "pending: qa_results.json"),
            "note": "proportions: facts, 95% Clopper-Pearson; llm_privacy_inference taxonomy (condition/salary/behaviour) "
                    "is the QA withheld-question taxonomy"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("collection", type=Path)
    ap.add_argument("--sq", type=Path, required=True, help="semantic_quality.json")
    ap.add_argument("--sq-key", help="collection key in the sq file (default: the collection directory name)")
    ap.add_argument("--qa", type=Path, help="qa_results.json for the LLM privacy-inference level (optional)")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    sq = json.loads(a.sq.read_text())[a.sq_key or a.collection.name]
    qa = json.loads(a.qa.read_text()) if a.qa else None
    keys = {persona_key(d) for d in wer.persona_dirs(a.collection)}
    test = set(persona_splits(sorted(keys))["test"]) if len(keys) > 2 else set()
    rep = build_report(a.collection, sq, test, qa)
    a.out.write_text(json.dumps(rep, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
