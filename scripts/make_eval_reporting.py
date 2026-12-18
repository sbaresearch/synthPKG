#!/usr/bin/env python3
"""EQ2 reporting ("What can researchers do with the resource?"): docs/eval-reporting.md and the rows of tables/eq2.tex.

    python scripts/make_eval_reporting.py [--eval out/eval-r3] [--results out/eval-r3/results] [--out docs/eval-reporting.md]

Reads er_hard_results.json (headline "harder ER setting"), er_hard_mask_results.json (masked neighbour labels),
qa_results.json and results/privacy.json. Per task and split (all personas / test personas): n, metric with its 95% CI,
config id; the exact model configurations are listed once per config id. ``eq2_rows`` / ``eq2_table`` are also used by
scripts/make_paper_numbers.py (the paper's tables/eq2.tex).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

SPLITS = ("all", "test")
SPLIT_LABEL = {"all": "all", "test": "test"}
ER_LABEL = {"exact_label": "exact label", "fuzzy_label": "fuzzy label", "tfidf": "TF-IDF", "llm": "LLM"}


def llm_config_id(model: str, prompt_sha: str) -> str:
    return f"{model}/{prompt_sha[:8]}"


def _rate0(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r["rate"] == 0.0]


def _row(task, split, n, unit, metric, value, ci, config, compact=False, **extra) -> dict:
    return {"task": task, "split": split, "n": n, "unit": unit, "metric": metric, "value": value, "ci": ci,
            "config": config, "compact": compact, **extra}


def qa_rows(qa: dict) -> list[dict]:
    """One row per condition on the 48 evaluation personas (the 12 example personas are excluded).

    F1 over the non-empty answerable questions of each condition, persona-level bootstrap CI (2000 draws, seed 0).
    The compact table keeps the best condition."""
    from experiments.eswc.lib.bootstrap import cluster_ci
    m = qa["meta"]
    cid = llm_config_id(m["sample"]["model_config"]["model"], m["sample"]["model_config"]["prompt_template_sha256"])
    if not m.get("dev_personas"):
        raise SystemExit("qa_results.json meta lacks `dev_personas` (the example personas to exclude); regenerate it with "
                         "scripts/eval_drivers/qa_agg.py instead of scoring the example personas as evaluation personas")
    example = set(m["dev_personas"])
    by_cond: dict[str, dict] = {}
    for run in qa["per_persona"]:
        if run["rate"] != 0.0 or run["persona"] in example:
            continue
        c = by_cond.setdefault(run["condition"], {"n": 0, "f1": {}})
        c["n"] += len(run["results"])
        vals = [q["f1"] for q in run["results"] if q["answerable_by_condition"] and not q["gold_empty"]]
        c["f1"].setdefault(run["persona"], []).extend(vals)
    summ = {k: (sum(sum(v) for v in c["f1"].values()) / sum(len(v) for v in c["f1"].values()), sum(len(v) for v in c["f1"].values()))
            for k, c in by_cond.items()}
    best = max(summ, key=lambda k: summ[k][0])
    return [_row(f"QA {k}", "48 evaluation personas", c["n"], "questions", "F1 (non-empty answerable)", summ[k][0],
                 list(cluster_ci(c["f1"])), cid, compact=k == best, n_scored=summ[k][1]) for k, c in by_cond.items()]


def er_rows(er: dict, label: str, compact_contexts: tuple[str, ...]) -> list[dict]:
    """Per resolver and context; the compact table keeps the best resolver (highest F1 on all personas) of each context."""
    cid = llm_config_id(er["meta"]["llm_config"]["model"], er["meta"]["llm_config"]["prompt_head_sha256"])
    out = []
    for ctx in ("on", "off"):
        best = max((r for r in _rate0(er["rows"]) if r["context"] == ctx), key=lambda r: r["aa_pw_f"])["resolver"]
        for split, rows in (("all", er["rows"]), ("test", er["rows_test"])):
            for r in _rate0(rows):
                if r["context"] != ctx:
                    continue
                out.append(_row(f"{label}, pairwise F1, context {ctx}, {ER_LABEL[r['resolver']]}", split, r["n_personas"], "personas",
                                "pairwise F1 (alias-anchored)", r["aa_pw_f"], r["aa_pw_f_ci"],
                                cid if r["resolver"] == "llm" else f"rule:{r['resolver']}",
                                compact=r["resolver"] == best and ctx in compact_contexts, resolver=r["resolver"]))
    return out


def privacy_rows(pr: dict, qa_config: str = "qa-config") -> list[dict]:
    from scripts.privacy_split_report import clopper_pearson
    out = []
    for split in SPLITS:
        cats = pr["splits"][split]["categories"]
        n = sum(c["facts"] for c in cats.values())
        k_explicit = sum(c["explicit"]["k"] for c in cats.values())
        k_owl = sum(c["owl"]["k"] for c in cats.values())
        cq6 = cats["condition"]["other"]
        rec, prec = cq6["cq6"]["all"], cq6["cq6_precision"]
        for task, k, nn, cfg, compact, ci in (
                ("Privacy: explicit prose mention", k_explicit, n, "term-match", True, None),
                ("Privacy: OWL RL leakage", k_owl, n, "OWL-RL", True, None),
                ("Privacy: rule inference (CQ6 recall)", rec["k"], rec["n"], "CQ6-rule", True, None),
                ("Privacy: rule inference (CQ6 precision)", prec["k"], prec["n"], "CQ6-rule", False, None)):
            ci = list(clopper_pearson(k, nn)) if nn else [None, None]
            out.append(_row(task, split, nn, "facts" if "CQ6" not in task else "conditions", "proportion",
                            k / nn if nn else None, ci, cfg, compact=compact, k=k))
        llm = pr.get("llm_privacy_inference", {}).get(split, {})
        if llm:
            cond, v = max(llm.items(), key=lambda kv: kv[1]["all"]["inferred"])
            n_q, k_q = v["all"]["n"], round(v["all"]["inferred"] * v["all"]["n"])
            out.append(_row(f"Privacy: LLM answerers ({cond})", split, n_q, "questions", "inference rate",
                            k_q / n_q, list(clopper_pearson(k_q, n_q)), qa_config, k=k_q))
    return out


def eq2_rows(er_hard: dict, er_mask: dict, qa: dict, pr: dict) -> list[dict]:
    m = qa["meta"]["sample"]["model_config"]
    return (qa_rows(qa) + er_rows(er_hard, "ER harder", ("on", "off")) + er_rows(er_mask, "ER harder masked", ("on",))
            + privacy_rows(pr, llm_config_id(m["model"], m["prompt_template_sha256"])))


def _fmt(row: dict) -> str:
    v, ci = row["value"], row["ci"]
    if v is None:
        return "--"
    s = f"{v:.3f}"
    return s + (f" [{ci[0]:.3f}, {ci[1]:.3f}]" if ci and ci[0] is not None else "")


def _tex(s: str) -> str:
    return s.replace("_", "\\_").replace("&", "\\&").replace("%", "\\%")


def eq2_table(rows: list[dict]) -> str:
    lines = ["\\begin{tabular}{llrlr}", "\\toprule", "Task & Split & $n$ & Metric (95\\% CI) & Config \\\\", "\\midrule"]
    for r in (x for x in rows if x["compact"]):
        k = f"{r['k']}/{r['n']}" if "k" in r else f"{r['n']:,}".replace(",", "\\,")
        lines.append(f"{_tex(r['task'])} & {r['split']} & {k} & {_fmt(r)} & {_tex(r['config'])} \\\\")
    return "\n".join(lines + ["\\bottomrule", "\\end{tabular}", ""])


def config_registry(er_hard: dict, er_mask: dict, qa: dict) -> dict:
    reg = {}
    for er in (er_hard, er_mask):
        c = er["meta"]["llm_config"]
        reg[llm_config_id(c["model"], c["prompt_head_sha256"])] = {"use": "ER LLM resolver (clusters all aliases of a persona in one call)", **c}
    q = qa["meta"]["sample"]["model_config"]
    reg[llm_config_id(q["model"], q["prompt_template_sha256"])] = {
        "use": "QA answerer (SPARQL generation), 5 conditions", **{k: v for k, v in q.items() if k != "spec"}, **q["spec"],
        "temperature_note": "not sent (provider default)" if q.get("temperature") is None else ""}
    return reg


def render_markdown(rows: list[dict], reg: dict, prov: dict, extra: dict | None = None) -> str:
    x = extra or {}
    L = ["# Evaluation reporting (EQ2)", "",
         "Generated by `scripts/make_eval_reporting.py`; do not edit. EQ2: what can researchers do with the resource?", "",
         "QA rows below cover the 48 evaluation personas on the full 1,500-question sample, in five conditions (12 randomly selected example personas provide the few-shot examples and are not evaluated; they are labelled `dev` in the archived `benchmark/splits.json`, other labels are not used for QA). The paper reports nine templates (214 questions) on the same 48 personas in the schema and schema+fewshot conditions: results/eval-r3/qa-eval-48/ . Result files name the retrieval-rule competency question `cq6`; the paper calls it CQ7 (`queries/competency-v2/` numbering).", "",
         f"Results stamp: git `{prov.get('git_commit', '?')}`, data digest `{prov.get('data_sha256', '?')}` "
         "(the first build of `synthpkg-60-v1.0.tar.gz`; the pinned archive was later repacked. "
         "Benchmark and dataset RDF files are byte-identical to the evaluated build (`EVALUATED-SHA256SUMS` lists their digests). Differences are limited to `README.md`, `LICENSE`, `LICENSE-DATA`, `CITATION.cff`, the repository URL in `void.ttl`, and the narrative-cache story entries, whose Azure endpoint was replaced by a placeholder (cache key renamed accordingly). See `scripts/download_core.py`). Datasets: SynthPKG-60 (ER runs on its `synthpkg-60-alias` view, the same 60 personas) "
         "and SynthPKG-2 (not used by EQ2). The harder ER setting is a setting of the ER task, not a dataset.", "",
         "Every CI is 95%: persona-level bootstrap (2000 draws, seed 0) for QA and ER; Clopper-Pearson over facts for the pooled privacy "
         "proportions (facts of one persona are not independent, so these intervals ignore persona clustering and are optimistic; "
         "the per-category persona-cluster intervals `ci_main` / `ci_cluster` are in `privacy.json`). Splits: `all` = the 60 personas, "
         "`test` (ER and privacy rows only) = a subset of 12 of them (`experiments/eswc/variants.persona_splits`); its ER value differs from the 60-persona value the paper reports (LLM, harder, context on: 0.658 on these 12 personas, 0.657 on all 60).", ""]
    if x.get("collections"):
        c = x["collections"]
        L += [f"Data generation (`experiments/eswc/collections.yaml`): writer model `{c['llm']['model']}` ({c['llm']['provider']}), "
              f"seed {c['seed']}, locales {', '.join(c['locales'])}; the evaluated answerer/resolver is a different model "
              "(configs below).", ""]
    L += ["## Tasks: n, scoring rule, example selection", "",
          "### QA (answerer generates SPARQL)", ""]
    s = x.get("qa_sample", {})
    L += [f"- Example selection: stratified sample of {s.get('n', '?')} of {s.get('population', '?')} gated questions "
          f"(template x answer type, {s.get('n_strata', '?')} strata, proportional allocation, at least one per stratum, seed {s.get('seed', '?')}); "
          f"{s.get('split_counts', {}).get('dev', '?')} questions of the 12 example personas. Five conditions: none, schema, schema+background, schema+fewshot (3 examples from the example personas), "
          "schema+background+fewshot.",
          "- Scoring rule: F1 on the non-empty answerable subset of each condition (answerable: the canonical query on the observed graph "
          "reproduces a non-empty gold answer; yes/no questions are answers, scored by exact match). Scored n is in the table.",
          "- Templates t45-t48 (background-knowledge) are hard multi-hop questions: ~0 F1 without examples in every run, schema-linking "
          "failure with the flat schema summary, not a regression.", "",
          "### ER (cluster the per-domain aliases of one person)", "",
          "- Instances: every `foaf:Person` of a persona's observed graph (contacts plus per-domain alias stubs); gold = alias IRI with the "
          "domain suffix stripped. Harder ER setting: deterministic name variants (nickname, initial, surname first, transliteration, typo, "
          "changed surname) and homonym pairs (same / similar name), seeded per persona (`experiments/eswc/er_hard_cases.py`).",
          "- Masked labels: in every context line the name tokens of the item's gold person become `[NAME]` (context off is identical).",
          "- Mask limits (not fixed in 1.0): `[NAME]` replaces the name tokens of the gold person only. It does not catch a name concatenated "
          "with other text (a handle such as `jsmith`), alias variants that are not whole tokens of the name, or tokens of 1 character (initials), "
          "so some masked context lines still leak part of the name. Masked ER numbers are therefore an upper bound on what a name-blind resolver achieves.",
          "- Resolvers: exact label, fuzzy label, TF-IDF (char 3-gram), LLM; context on/off; removal rate 0. "
          "Scoring rule and headline metric: alias-anchored pairwise F1 (`aa_pw_f`: pairs anchored on the alias items, macro over personas), the field "
          "the paper macros `ErF*` use. Pairwise P/R and B-cubed F1 (`aa_bc_f`, macros `ErB*`) are reported alongside in the paper's ER tables; "
          "the all-entity pairwise F1 (`pw_f`, includes contact-contact pairs) is lower (LLM, harder, context on/off/masked: 0.639/0.566/0.560) and is not the headline.", "",
          "### Privacy (three levels per withheld category)", "",
          "- Partition: withheld facts of the 15 categories of `scripts/withheld_evidence_report.py`; explicit = value occurs verbatim in "
          "observed free text (prose predicates only; a mention is not proof of disclosure), OWL = private-only triples derived by the OWL RL "
          "reasoner, inference = CQ6 rule (conditions from observed medications) recall and precision. The dietary preference 0/60 is a lower bound.",
          "- LLM answerers reach 0 by construction: private-only facts are not retrievable by SPARQL (retrieval-only floor).", ""]
    L += ["## Results", "", "| Task | Split | n | scored | Metric | Value [95% CI] | Config |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        k = f" (k={r['k']})" if "k" in r else ""
        L.append(f"| {r['task']} | {r['split']} | {r['n']} {r['unit']} | {r.get('n_scored', '')} | {r['metric']}{k} "
                 f"| {_fmt(r)} | `{r['config']}` |")
    L += ["", "Rows marked in the paper table (compact): " + "; ".join(f"{r['task']} / {r['split']}" for r in rows if r["compact"]), "",
          "## Model configurations", ""]
    for cid, c in reg.items():
        L += [f"### `{cid}`", ""] + [f"- {k}: `{v}`" for k, v in c.items()] + [""]
    L += ["Temperature is not sent to DeepSeek-V4-Pro (provider default); this is recorded in every result file.", "",
          "Rule-based configs: `rule:<resolver>` (no model), `OWL-RL` (owlrl reasoner over the observed graph and ontology), "
          "`CQ6-rule` (`queries/competency/cq6.rq`), `term-match` (verbatim value in observed prose).", ""]
    return "\n".join(L)


def load_inputs(ev: Path, res: Path) -> tuple[dict, dict, dict, dict]:
    j = lambda p: json.loads(p.read_text())
    return j(ev / "er_hard_results.json"), j(ev / "er_hard_mask_results.json"), j(ev / "qa_results.json"), j(res / "privacy.json")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--eval", type=Path, default=REPO / "out" / "eval-r3")
    ap.add_argument("--results", type=Path)
    ap.add_argument("--out", type=Path, default=REPO / "docs" / "eval-reporting.md")
    a = ap.parse_args()
    er, mask, qa, pr = load_inputs(a.eval, a.results or a.eval / "results")
    rows = eq2_rows(er, mask, qa, pr)
    prov = {k: qa["meta"].get(k) for k in ("git_commit", "data_sha256")}
    import yaml
    coll = yaml.safe_load((REPO / "experiments" / "eswc" / "collections.yaml").read_text())
    a.out.write_text(render_markdown(rows, config_registry(er, mask, qa), prov,
                                     {"qa_sample": qa["meta"]["sample"], "collections": coll}))
    print(f"{len(rows)} rows -> {a.out}")


if __name__ == "__main__":
    main()
