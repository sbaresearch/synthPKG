"""Stratified sample of the gated QA questions (template x answer type), for the DeepSeek rerun (rate 0.0).

``stratified_sample(items, n, seed)`` returns item ids ``<group>/<persona>/<qid>`` (a qid alone is not unique
across personas). Allocation is proportional to stratum size with at least one item per stratum (largest
remainder), sampling inside a stratum uses a seeded RNG per stratum. ``main`` reads ``<data>/benchmark/qa`` and
writes ``out/eval-r3/qa_sample.json`` with the per-stratum counts and each item's persona split.

    SYNTHPKG_DATA=<extracted archive> python scripts/qa_sample.py [--n 1500] [--seed 0] [--out PATH]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def stratum_of(item: dict) -> str:
    return f"{item['template_id']}|{item['answer_type']}"


def item_id(item: dict) -> str:
    return f"{item['persona']}/{item['qid']}"


def allocate(sizes: dict[str, int], n: int) -> dict[str, int]:
    """Proportional quotas, >= 1 per stratum, <= stratum size, summing to ``n`` (largest remainder)."""
    total = sum(sizes.values())
    if not 0 < n <= total:
        raise ValueError(f"sample size {n} not in 1..{total}")
    if n < len(sizes):
        raise ValueError(f"sample size {n} is below the number of strata ({len(sizes)})")
    quota = {s: n * k / total for s, k in sizes.items()}
    alloc = {s: min(sizes[s], max(1, int(quota[s]))) for s in sizes}
    # fix the sum: add to the strata with the largest unmet remainder, remove from the most over-allocated
    while sum(alloc.values()) < n:
        cand = [s for s in sizes if alloc[s] < sizes[s]]
        alloc[max(cand, key=lambda s: (quota[s] - alloc[s], s))] += 1
    while sum(alloc.values()) > n:
        cand = [s for s in sizes if alloc[s] > 1]
        alloc[max(cand, key=lambda s: (alloc[s] - quota[s], s))] -= 1
    return alloc


def stratified_sample(items: list[dict], n: int = 1500, seed: int = 0) -> list[str]:
    """Item ids of a stratified sample of ``items`` (dicts with persona, qid, template_id, answer_type)."""
    strata: dict[str, list[str]] = defaultdict(list)
    for it in items:
        strata[stratum_of(it)].append(item_id(it))
    alloc = allocate({s: len(v) for s, v in strata.items()}, n)
    out: list[str] = []
    for s in sorted(strata):
        rng = random.Random(f"{seed}|{s}")
        out += rng.sample(sorted(strata[s]), alloc[s])
    return sorted(out)


def load_items(bench_qa: Path) -> list[dict]:
    """Gated questions of every persona under ``<bench>/qa/<group>/<persona>/qa_questions.json``."""
    items = []
    for f in sorted(bench_qa.glob("*/*/qa_questions.json")):
        persona = f"{f.parents[1].name}/{f.parent.name}"
        for q in json.loads(f.read_text()):
            items.append({"persona": persona, "qid": q["qid"], "template_id": q["template_id"],
                          "answer_type": q["answer_type"]})
    return items


def sample_document(items: list[dict], n: int, seed: int, splits: dict[str, str]) -> dict:
    ids = stratified_sample(items, n, seed)
    chosen = set(ids)
    by_id = {item_id(i): i for i in items}
    pop, drawn = defaultdict(int), defaultdict(int)
    for i in items:
        pop[stratum_of(i)] += 1
    for k in ids:
        drawn[stratum_of(by_id[k])] += 1
    per_split = defaultdict(int)
    for k in ids:
        per_split[splits[by_id[k]["persona"]]] += 1
    personas = defaultdict(list)
    for k in ids:
        personas[by_id[k]["persona"]].append(by_id[k]["qid"])
    return {"n": len(ids), "seed": seed, "population": len(items), "n_strata": len(pop),
            "strata": {s: {"population": pop[s], "sampled": drawn[s]} for s in sorted(pop)},
            "split_counts": dict(sorted(per_split.items())),
            "items": {k: {"split": splits[by_id[k]["persona"]], "stratum": stratum_of(by_id[k])} for k in ids},
            "by_persona": {p: sorted(v) for p, v in sorted(personas.items())}, "n_selected_check": len(chosen)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=str(REPO / "out" / "eval-r3" / "qa_sample.json"))
    a = ap.parse_args()
    from experiments.eswc.er_benchmark import persona_key_of
    from experiments.eswc.lib.layout import benchmark_dir, data_root
    from experiments.eswc.qa_benchmark import QA_COLLECTION
    from experiments.eswc.variants import select_persona_dirs
    data = data_root(REPO / "collections")
    splits = {persona_key_of(d): w for w in ("train", "dev", "test") for d in select_persona_dirs(data, QA_COLLECTION, w)}
    doc = sample_document(load_items(benchmark_dir(data) / "qa"), a.n, a.seed, splits)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(doc, indent=1))
    sha = hashlib.sha256(Path(a.out).read_bytes()).hexdigest()
    print(f"n={doc['n']} of {doc['population']}, {doc['n_strata']} strata, splits {doc['split_counts']}, sha256 {sha[:12]}")


if __name__ == "__main__":
    main()
