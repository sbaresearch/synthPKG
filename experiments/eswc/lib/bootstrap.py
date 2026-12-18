"""Persona-cluster percentile bootstrap for the evaluation tables (QA and ER).

The persona is the resampling unit: the questions (or alias clusters) of one persona are correlated, so personas are
drawn with replacement and every item of a drawn persona is kept. Deterministic: ``random.Random(seed)``, personas
sorted by key.

    python -m experiments.eswc.lib.bootstrap --er <er_hard_results.json> --out <er_hard_results_with_ci.json>
"""
from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

B_DEFAULT, SEED_DEFAULT, ALPHA_DEFAULT = 2000, 0, 0.05
ER_BASE = ("exact_label", "on", 0.0)
ER_LLM = ("llm", "on", 0.0)


def _quantile(sorted_xs: list[float], q: float) -> float:
    pos = q * (len(sorted_xs) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_xs) - 1)
    return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


def cluster_ci(values_by_persona: dict[str, list[float]], B: int = B_DEFAULT, seed: int = SEED_DEFAULT,
               alpha: float = ALPHA_DEFAULT, stat: str = "micro") -> tuple[float | None, float | None]:
    """Percentile CI of the mean over personas resampled with replacement.

    ``micro``: mean of the pooled items of the resampled personas; ``macro``: mean of the per-persona means.
    (None, None) when there is no data."""
    if stat not in ("micro", "macro"):
        raise ValueError(f"stat must be 'micro' or 'macro', got {stat!r}")
    keys = sorted(k for k, v in values_by_persona.items() if len(v))
    if not keys:
        return None, None
    sums = [float(sum(values_by_persona[k])) for k in keys]
    ns = [len(values_by_persona[k]) for k in keys]
    means = [s / n for s, n in zip(sums, ns)]
    n, rng = len(keys), random.Random(seed)
    stats = []
    for _ in range(B):
        idx = [rng.randrange(n) for _ in range(n)]
        stats.append(sum(sums[i] for i in idx) / sum(ns[i] for i in idx) if stat == "micro"
                     else sum(means[i] for i in idx) / n)
    stats.sort()
    return _quantile(stats, alpha / 2), _quantile(stats, 1 - alpha / 2)


def ci_list(pairs, stat: str = "micro") -> list:
    """[lo, hi] persona-bootstrap CI of (persona, value) pairs ([None, None] without data)."""
    by: dict[str, list[float]] = defaultdict(list)
    for p, v in pairs:
        by[p].append(v)
    return list(cluster_ci(by, stat=stat))


# ---------- ER ----------
def _aa(p: dict, metric: str, i: int) -> float:
    return p["alias_anchored"][metric][i]


def add_er_cis(res: dict) -> dict:
    """Add macro-over-personas CIs to every row of an ER result (``aa_pw_{p,r,f}_ci``, ``aa_bc_f_ci``, [lo, hi])
    and ``res["er_margins"]``: the paired per-persona difference F1(llm, on, 0) - F1(exact_label, on, 0)."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for p in res["per_persona"]:
        groups[(p["resolver"], p["context"], p["rate"])].append(p)
    specs = {"aa_pw_p_ci": ("pairwise", 0), "aa_pw_r_ci": ("pairwise", 1), "aa_pw_f_ci": ("pairwise", 2),
             "aa_bc_f_ci": ("bcubed", 2)}
    for row in res["rows"]:
        sc = groups.get((row["resolver"], row["context"], row["rate"]), [])
        for name, (metric, i) in specs.items():
            row[name] = list(cluster_ci({p["persona"]: [_aa(p, metric, i)] for p in sc}, stat="macro"))
    a = {p["persona"]: _aa(p, "pairwise", 2) for p in groups.get(ER_LLM, [])}
    b = {p["persona"]: _aa(p, "pairwise", 2) for p in groups.get(ER_BASE, [])}
    diffs = {k: [a[k] - b[k]] for k in sorted(set(a) & set(b))}
    lo, hi = cluster_ci(diffs, stat="macro")
    mean = sum(v[0] for v in diffs.values()) / len(diffs) if diffs else None
    res["er_margins"] = {"llm_vs_exact_label_on_0": {"metric": "aa_pw_f", "mean": mean, "ci": [lo, hi], "n_personas": len(diffs)}}
    res.setdefault("meta", {})["bootstrap"] = {"B": B_DEFAULT, "seed": SEED_DEFAULT, "unit": "persona", "stat": "macro"}
    return res


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--er", required=True, type=Path, help="er_hard_results.json to add CIs to")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    res = add_er_cis(json.loads(a.er.read_text()))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
