#!/usr/bin/env python3
"""Spot-check of the masked-label ER setting on one real persona.

    SYNTHPKG_DATA=<extracted archive> python scripts/er_mask_spotcheck.py [PERSONA_KEY] [--cache out/eval-r3/er/cache]

Builds the instance exactly as the run did (harder setting + mask, rate 0), captures the prompt the LLM resolver sends with
context on, and verifies (1) ``[NAME]`` occurs in it, (2) no name token of an item's gold person occurs in the neighbour
labels of the context lines, (3) the prompt hash is a key of the LLM cache of the run, i.e. this is the prompt that was sent.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def captured_prompt(inst, use_context: bool) -> str:
    """The prompt LLMResolver sends for ``inst`` (the completion call is intercepted; nothing leaves the process)."""
    import experiments.eswc.er_resolvers as R
    seen: list[str] = []
    real = R.complete
    R.complete = lambda spec, prompt, max_tokens, **kw: seen.append(prompt) or R.Completion('{"clusters": []}', 0, 0, "dry", None, {})
    try:
        R.LLMResolver(attempts=1)(inst, use_context)
    finally:
        R.complete = real
    return seen[0]


def gold_token_leaks(inst) -> list[tuple[str, str, str]]:
    """(alias, token, neighbour label) for every name token of the alias' own / gold labels found in a context label."""
    out = []
    for a, lines in inst.context.items():
        if a not in inst.gold:
            continue
        toks = {t for lab in inst.labels.get(inst.gold[a], []) + inst.labels.get(a, [])
                for t in re.findall(r"\w+", " ".join(w for w in lab.split() if not w.endswith("."))) if len(t) > 1}
        for _p, lab, _t in lines:
            for t in toks:
                if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", lab, re.I):
                    out.append((a, t, lab))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("persona", nargs="?", default="DE_expat/persona_001")
    ap.add_argument("--cache", type=Path, default=REPO / "out" / "eval-r3" / "er" / "cache")
    a = ap.parse_args()
    from experiments.eswc.er_benchmark import load_er_instance, persona_seed
    from experiments.eswc.lib.layout import collection_dir, data_root
    pd = collection_dir(data_root(REPO / "collections"), "synthpkg-60-alias") / a.persona
    inst = load_er_instance(pd, 0.0, persona_seed(pd), hard=True, mask=True)
    prompt = captured_prompt(inst, True)
    ctx = [lab for lines in inst.context.values() for _p, lab, _t in lines]
    leaks = gold_token_leaks(inst)
    key = hashlib.sha256(prompt.encode()).hexdigest()
    res = {"persona": a.persona, "entities": len(inst.aliases), "context_labels": len(ctx),
           "name_markers_in_prompt": prompt.count("[NAME]"), "gold_token_leaks": len(leaks),
           "leak_examples": [list(x) for x in leaks[:5]],
           "prompt_in_run_cache": (a.cache / f"{key}.json").is_file(), "prompt_sha256": key}
    res["ok"] = res["name_markers_in_prompt"] > 0 and not leaks and res["prompt_in_run_cache"]
    print(json.dumps(res, indent=1))
    sample = next((x for x in prompt.splitlines() if "[NAME]" in x), "")
    print("sample entry:", sample[:400])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
