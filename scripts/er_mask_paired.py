#!/usr/bin/env python3
"""Paired persona-level difference of alias-anchored pairwise F1 between two ER settings.

Default: LLM, masked context on minus context off, harder setting, removal rate 0
(results/eval-r3/er_hard_mask_results.json). 95% percentile bootstrap over personas
(2000 draws, random.Random seed 0). Prints JSON and, with --macros, LaTeX macros.
Usage: python scripts/er_mask_paired.py [--file F] [--resolver llm] [--a on] [--b off] [--macros]
"""
import argparse
import json

import random
import statistics

ap = argparse.ArgumentParser()
ap.add_argument("--file", default="results/eval-r3/er_hard_mask_results.json")
ap.add_argument("--resolver", default="llm")
ap.add_argument("--a", default="on")
ap.add_argument("--b", default="off")
ap.add_argument("--macros", action="store_true")
a = ap.parse_args()

pp = json.load(open(a.file))["per_persona"]


def f1(ctx):
    return {r["persona"]: r["alias_anchored"]["pairwise"][2] for r in pp
            if r["resolver"] == a.resolver and r["context"] == ctx and r["rate"] == 0.0}


x, y = f1(a.a), f1(a.b)
keys = sorted(set(x) & set(y))
assert keys, "no common personas"
d = [x[k] - y[k] for k in keys]
rng = random.Random(0)
boots = sorted(statistics.fmean(rng.choices(d, k=len(d))) for _ in range(2000))
lo, hi = boots[49], boots[1949]
out = {"n_personas": len(keys), "mean_a": statistics.fmean(x[k] for k in keys),
       "mean_b": statistics.fmean(y[k] for k in keys), "diff": statistics.fmean(d), "ci": [lo, hi]}
print(json.dumps(out, indent=1))
if a.macros:
    f = lambda v: ("$-$" if v < 0 else "") + f"{abs(v):.3f}"
    print(f"\\newcommand{{\\numErLlmMaskVsOff}}{{{f(out['diff'])}}}\n"
          f"\\newcommand{{\\numErLlmMaskVsOffLo}}{{{f(lo)}}}\n\\newcommand{{\\numErLlmMaskVsOffHi}}{{{f(hi)}}}")
