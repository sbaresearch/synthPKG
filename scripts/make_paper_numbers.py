#!/usr/bin/env python3
"""Regenerate the paper's numbers and generated tables from the evaluation results of the final data.

    python scripts/make_paper_numbers.py --data <results dir> --paper <overleaf-upload dir>

``--data`` holds the files written by the evaluation runs (stats.json, semantic_quality.json, er_results.json,
qa_results.json, qa_extra.json, downstream.json, vocab_counts.json, timings.json, language_tags.json, and optionally
qa_gate.json, audits.json, withheld_evidence.json from scripts/withheld_evidence_report.py, er_hard_results.json
(ER_HARD=1 er drivers), er_hard_mask_results.json (ER_HARD=1 ER_MASK=1: masked neighbour labels), privacy.json
(scripts/privacy_split_report.py) and privacy_inference.json from scripts/privacy_inference_report.py).
The ER/QA result files of the evaluation run live in ``out/eval-r3/``; ``--collect-eval out/eval-r3`` copies them into
``--data`` (er_results, er_hard_results, er_hard_mask_results, qa_results, qa_extra) before the macros are built.
Also writes ``tables/eq2.tex`` (EQ2: task x split, n, metric with CI, config id; rows from scripts/make_eval_reporting.py).
EQ1 also needs four files that no evaluation driver writes; ``--prepare-eq1`` (re-runnable) creates the first three in
``--data``: qa_gate.json / qa_gate_mini.json (``scripts/eval_drivers/qa_gate_summary.py`` over collections/synthpkg-60 and
-2), blind_gold_t45_48.json (a copy of ``--blind-gold``, default out/task9/blind-gold-t45-48.json, the output of
``python -m experiments.eswc.qa_gold_check --only t45,t46,t47,t48``). The fourth, reproduce.log, is a one-off run that
takes minutes: ``scripts/reproduce.py | tee <data>/reproduce.log`` (or ``--prepare-eq1 --run-reproduce``).
Writes ``<paper>/tables/{numbers,numbers-pending,collections,semantic_quality_paper,er_paper,qa,
downstream_paper,vocabulary}.tex`` and, with withheld_evidence.json, ``withheld_evidence.tex``. Every macro the text uses is defined in numbers.tex; numbers-pending.tex only keeps
the ``\\pending`` helper (and the macros listed in ``PENDING``, none when everything was produced).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import re
import statistics
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

RATE = {0.0: "Zero", 0.25: "Quarter", 0.5: "Half"}
QC = {"none": "None", "schema": "Schema", "schema+background": "SchemaBg",
      "schema+fewshot": "SchemaFs", "schema+background+fewshot": "SchemaBgFs"}
RES = {"exact_label": "Exact", "fuzzy_label": "Fuzzy", "tfidf": "Tfidf", "embedding": "Tfidf", "llm": "Llm"}
# The TF-IDF resolver was called "embedding" before; its macros are also written under the old "Embed" names so a
# text that still uses them compiles.
LEGACY_RES = {"Tfidf": "Embed"}
ER_LABEL = {"exact_label": "exact label", "fuzzy_label": "fuzzy label", "tfidf": "TF-IDF", "embedding": "TF-IDF",
            "llm": "LLM"}
#: model of the blind alternative-query author (QA gold verification); the paper's macro source
BLIND_AGENT_MODEL = "Claude Sonnet"
PENDING: list[str] = []          # macros that could not be produced (name without the num prefix)


WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")


def word(n: int):
    """A small count as an English word (as in running text), larger ones as digits."""
    return WORDS[n] if 0 <= n < len(WORDS) else n


def fmt(n) -> str:
    return f"{n:,}".replace(",", "\\,")


def _signed(x, nd: int) -> str:
    s = f"{x:.{nd}f}"
    if s.startswith("-") and float(s) == 0:      # never print a negative zero
        s = s[1:]
    return "$-$" + s[1:] if s.startswith("-") else s


def f3(x) -> str:
    return _signed(x, 3)


def f2(x) -> str:
    return _signed(x, 2)


def f1(x) -> str:
    return f"{x:.1f}"


def f3n(x) -> str:
    """3 decimals, '--' when the value is absent (old result files without CIs/baselines)."""
    return "--" if x is None else f3(x)


def put_ci(m: dict, name: str, ci) -> None:
    """``<name>Lo`` / ``<name>Hi`` macros of a [lo, hi] CI ('--' when missing)."""
    lo, hi = ci or (None, None)
    m[f"{name}Lo"], m[f"{name}Hi"] = f3n(lo), f3n(hi)


def ci_text(ci, nd: int = 2) -> str:
    if not ci or ci[0] is None or ci[1] is None:
        return "--"
    return f"[{_signed(ci[0], nd)}, {_signed(ci[1], nd)}]"


def load(d: Path, name: str):
    return json.loads((d / name).read_text())


# ---------------- macros ----------------
def collection_macros(m: dict, stats: dict, timings: dict, manifest_core: dict) -> None:
    for cid, key in (("synthpkg-60", "Core"), ("synthpkg-60-alias", "Alias"), ("synthpkg-2", "Mini")):
        s = stats[cid]
        g = s["triples_per_graph"]
        m[f"{key}Observed"] = fmt(s["observed_triples_total"])
        m[f"{key}Private"] = fmt(g["private_truth"])
        m[f"{key}Annot"] = fmt(g["benchmark_annotations"])
        m[f"{key}Background"] = fmt(g["background_kg"])
    m["CorePersonas"], m["MiniPersonas"] = stats["synthpkg-60"]["personas"], word(stats["synthpkg-2"]["personas"])
    m["CoreArchetypes"], m["CoreLocales"] = len(stats["synthpkg-60"]["archetypes"]), len(stats["synthpkg-60"]["locales"])
    years = set(stats["synthpkg-60"]["span_years"]) | set(stats["synthpkg-2"]["span_years"])
    if len(years) != 1:
        raise ValueError(f"datasets cover different numbers of years: {sorted(years)}")
    m["SpanYears"] = word(years.pop())
    m["TimeCoreLlm"] = f1(timings["core_llm"]["wall_s"] / timings["core_llm"]["personas"])
    for k, key in (("core_rebuild", "CoreRebuild"), ("alias_rebuild", "AliasRebuild"), ("mini_rebuild", "MiniRebuild")):
        m[f"Time{key}"] = f1(timings[k]["wall_s"] / timings[k]["personas"])
    ch = timings["checks_s_per_persona"]
    m["TimeCoreChecks"], m["TimeAliasChecks"], m["TimeMiniChecks"] = (f"{ch[c]:.0f}" for c in ("synthpkg-60", "synthpkg-60-alias", "synthpkg-2"))
    m["WriterModel"] = manifest_core["model_id"]
    m["GenSeed"] = manifest_core["seed"]
    m["GenVersion"] = manifest_core["version"]
    m["GenCommit"] = manifest_core["git_commit"][:8]
    m["ConfigHash"] = manifest_core["config_hash"]


def vocab_macros(m: dict, vc: dict) -> None:
    m["PrivpkgDeclClasses"] = vc["privpkg_declared"]["classes"]
    m["PrivpkgDeclProps"] = vc["privpkg_declared"]["properties"]
    m["PrivpkgObsClasses"] = vc["observed"]["synthpkg"]["classes"]
    m["PrivpkgObsProps"] = vc["observed"]["synthpkg"]["properties"]


def shacl_view_macros(m: dict, sv: dict) -> None:
    """SHACL on the task input view (observed + background) and on the full dataset (shacl_input_view.json)."""
    for cid, key in (("synthpkg-60", "Synth"), ("synthpkg-2", "Mini")):
        for view, name in (("input_view", "InputView"), ("full_dataset", "Full")):
            r = sv[cid][view]
            m[f"Shacl{name}Conform{key}"] = "yes" if r["conforms"] else "no"
            m[f"Shacl{name}Violations{key}"] = r["violations"]
            m[f"Shacl{name}Shapes{key}"] = r["active_shapes"]
            m[f"Shacl{name}ShapesApplied{key}"] = r["shapes_applied"]
            m[f"Shacl{name}Focus{key}"] = fmt(r["focus_nodes_total"])


def sq_rows(sq: dict, lang: dict) -> list[tuple[str, str, int]]:
    """(label, 'pass/total', findings) for the Core semantic quality table."""
    c = sq["synthpkg-60"]
    if "measurements" not in c:
        raise SystemExit("semantic_quality.json (synthpkg-60) lacks 'measurements' -- regenerate semantic quality")
    P = c["personas"]
    n = len(P)

    def both(a, b):
        return sum(p[a] == 0 and p[b] == 0 for p in P.values()), sum(p[a] + p[b] for p in P.values())

    def one(name):
        ch = c["checks"][name]
        return ch["passing"], ch["violations"]

    def cqs(ids):
        ok = sum(all(p["cq"][q] == "ok" for q in ids) for p in P.values())
        bad = sum(p["cq"][q] == "empty" for p in P.values() for q in ids)
        return ok, bad
    rows = []
    sh = both("shacl", "card")
    rows.append(("SHACL shapes (four graphs and persona cards)", *sh))
    rows.append(("Vocabulary closure (emitted and declared terms)", *one("vocab_closure")))
    rows.append(("LLMP domain and range usage", *one("llmp_usage")))
    rows.append(("Disjoint-type conflicts (OWL RL closure)", *one("disjoint_type_conflicts")))
    rows.append((r"Wrong merges (\path{owl:sameAs} between registry entities)", *one("sameas_collapse")))
    rows.append(("Language tags other than English", n - lang["synthpkg-60"]["personas_with_other_tags"], lang["synthpkg-60"]["other_tag_literals"]))
    rows.append(("CQ1--CQ8 executable", *one("cq_executable")))
    rows.append(("CQ1, CQ2, CQ4--CQ6, CQ8 non-empty", *cqs(["cq1", "cq2", "cq4", "cq5", "cq6", "cq8"])))
    rows = [(a, f"{b}/{n}", d) for a, b, d in rows]
    # a measurement, not a check: a count of derived triples, no pass/total
    rows.insert(4, ("Derived private-only triples (OWL RL closure)", "--",
                    c["measurements"]["inferred_private_triples"]))
    return rows


def sq_macros(m: dict, sq: dict) -> None:
    P = sq["synthpkg-60"]["personas"]
    m["SqCqN"] = word(len(next(iter(P.values()))["cq"]))
    m["SqCqThreeNonEmpty"] = sum(p["cq"]["cq3"] == "ok" for p in P.values())
    m["SqCqThreePersonaDep"] = sum(p["cq"]["cq3"] == "persona-dependent" for p in P.values())
    m["SqCqSevenNonEmpty"] = sum(p["cq"]["cq7"] == "ok" for p in P.values())
    m["SqCqSevenPersonaDep"] = sum(p["cq"]["cq7"] == "persona-dependent" for p in P.values())
    m["SqCoreFindings"] = word(sum(ch["violations"] for name, ch in sq["synthpkg-60"]["checks"].items() if name != "cq_nonempty"))
    findings = 0
    for cid in ("synthpkg-60-alias", "synthpkg-2"):
        for name, ch in sq[cid]["checks"].items():
            if name == "cq_nonempty":
                continue
            findings += ch["violations"]
        findings += sum(v == "empty" for p in sq[cid]["personas"].values() for v in p["cq"].values())
    m["SqAliasMiniFindings"] = findings


def _er_row_macros(m: dict, rows: list[dict], suffix: str = "") -> None:
    for r in rows:
        res = RES[r["resolver"]]
        for name in (res, LEGACY_RES.get(res)):
            if name is None:
                continue
            t = f"{name}{'On' if r['context'] == 'on' else 'Off'}{RATE[r['rate']]}"
            for k, key in (("p", "P"), ("r", "R"), ("f", "F")):
                m[f"Er{key}{t}{suffix}"] = f3(r[f"aa_pw_{k}"])
                put_ci(m, f"Er{key}{t}{suffix}", r.get(f"aa_pw_{k}_ci"))
            m[f"ErB{t}{suffix}"] = f3(r["aa_bc_f"])


def er_hard_macros(m: dict, er: dict) -> None:
    """The hard-case view (name variants, homonyms): rows with suffix ``Hard`` / ``HardTest``, and the counts."""
    h = er["meta"]["hard"]
    m["ErHardVariantsMean"] = f1(h["variant_aliases_mean"])
    m["ErHardHomonymsMean"] = f1(h["homonym_pairs_mean"])
    _er_row_macros(m, er["rows"], "Hard")
    _er_row_macros(m, er.get("rows_test", []), "HardTest")
    rows = {(r["resolver"], r["context"], r["rate"]): r for r in er["rows"]}
    m["ErMarginLlmExactHard"] = f3(rows[("llm", "on", 0.0)]["aa_pw_f"] - rows[("exact_label", "on", 0.0)]["aa_pw_f"])
    put_ci(m, "ErMarginLlmExactHard", er.get("er_margins", {}).get("llm_vs_exact_label_on_0", {}).get("ci"))


def er_mask_macros(m: dict, er: dict) -> None:
    """The harder setting with masked neighbour labels: rows with suffix ``Mask`` / ``MaskTest`` (context off equals the
    unmasked harder setting by construction)."""
    _er_row_macros(m, er["rows"], "Mask")
    _er_row_macros(m, er.get("rows_test", []), "MaskTest")
    rows = {(r["resolver"], r["context"], r["rate"]): r for r in er["rows"]}
    m["ErMarginLlmExactMask"] = f3(rows[("llm", "on", 0.0)]["aa_pw_f"] - rows[("exact_label", "on", 0.0)]["aa_pw_f"])
    put_ci(m, "ErMarginLlmExactMask", er.get("er_margins", {}).get("llm_vs_exact_label_on_0", {}).get("ci"))


def _cp(k: int, n: int):
    from scripts.privacy_split_report import clopper_pearson
    return clopper_pearson(k, n)


def privacy_macros(m: dict, pr: dict) -> None:
    """Three privacy levels from privacy.json (all personas; ``Test`` = test personas): explicit prose mentions, OWL RL
    leakage, rule inference (CQ6 recall / precision), and the LLM answerers' inference rate. Clopper-Pearson CIs."""
    for split, suf in (("all", ""), ("test", "Test")):
        cats = pr["splits"][split]["categories"]
        n = sum(c["facts"] for c in cats.values())
        m[f"PrivFacts{suf}"] = n
        for key, name in (("explicit", "Explicit"), ("owl", "Owl")):
            k = sum(c[key]["k"] for c in cats.values())
            m[f"Priv{name}K{suf}"] = k
            m[f"Priv{name}Rate{suf}"] = f3(k / n)
            put_ci(m, f"Priv{name}Rate{suf}", _cp(k, n))
        cq6 = cats["condition"]["other"]
        rec, prec = cq6["cq6"]["all"], cq6["cq6_precision"]
        m[f"PrivCqSixRecallK{suf}"], m[f"PrivCqSixRecallN{suf}"] = rec["k"], rec["n"]
        m[f"PrivCqSixRecall{suf}"] = f3(rec["k"] / rec["n"])
        put_ci(m, f"PrivCqSixRecall{suf}", _cp(rec["k"], rec["n"]))
        m[f"PrivCqSixPrecision{suf}"] = f3(prec["k"] / prec["n"])
        put_ci(m, f"PrivCqSixPrecision{suf}", _cp(prec["k"], prec["n"]))
        llm = pr.get("llm_privacy_inference", {}).get(split)
        if llm:
            v = max(llm.values(), key=lambda c: c["all"]["inferred"])["all"]
            k = round(v["inferred"] * v["n"])
            m[f"PrivLlmN{suf}"], m[f"PrivLlmK{suf}"] = v["n"], k
            put_ci(m, f"PrivLlmRate{suf}", _cp(k, v["n"]))


def pi_from_privacy(pr: dict) -> dict:
    """The ``privacy_inference.json`` shape of pi_macros, derived from privacy.json (all personas)."""
    c = pr["splits"]["all"]["categories"]
    cq6, home = c["condition"]["other"], c["home_address"]["other"]["home_distance"]["all"]
    return {"cq6": {"precision": cq6["cq6_precision"]["k"] / cq6["cq6_precision"]["n"],
                    "recall": cq6["cq6"]["all"]["k"] / cq6["cq6"]["all"]["n"],
                    "true": cq6["cq6"]["all"]["n"], "inferred": cq6["cq6_precision"]["n"]},
            "home": {"median_m": home["median_m"], "max_m": home["max_m"]}}


#: result files of the evaluation run (out/eval-r3/) that the macros read from --data
EVAL_FILES = ("er_results.json", "er_hard_results.json", "er_hard_mask_results.json", "qa_results.json", "qa_extra.json")


def collect_eval(eval_dir: Path, data: Path) -> list[str]:
    """Copy the ER/QA result files of the run into the macro input directory; fail fast when one is missing."""
    missing = [n for n in EVAL_FILES if not (eval_dir / n).is_file()]
    if missing:
        sys.exit(f"--collect-eval: missing in {eval_dir}: {', '.join(missing)}")
    for n in EVAL_FILES:
        shutil.copy2(eval_dir / n, data / n)
    return sorted(EVAL_FILES)


def pi_macros(m: dict, pi: dict, qa: dict) -> None:
    """E-PI: the CQ6 rule (P/R vs private truth), home distance (scripts/privacy_inference_report.py) and the answerer
    inference rate on the withheld-fact questions (qa_results.json ``privacy_inference``, all and test personas)."""
    if pi:
        m["PiCqSixP"], m["PiCqSixR"] = f3(pi["cq6"]["precision"]), f3(pi["cq6"]["recall"])
        m["PiCqSixTrue"], m["PiCqSixInferred"] = pi["cq6"]["true"], pi["cq6"]["inferred"]
        m["PiHomeDistMedian"] = round(pi["home"]["median_m"])
        m["PiHomeDistMax"] = round(pi["home"]["max_m"])
    for key, suffix in (("privacy_inference", ""), ("privacy_inference_test", "Test")):
        for cond, cats in qa.get(key, {}).items():
            for cat, v in cats.items():
                t = f"{QC[cond]}{cat.capitalize()}{suffix}"
                m[f"PiQaN{t}"] = fmt(v["n"])
                m[f"PiQaInf{t}"] = f3(v["inferred"])
                put_ci(m, f"PiQaInf{t}", v.get("inferred_ci"))
                m[f"PiQaFOne{t}"] = f3(v["f1"])


def pi_table(qa: dict) -> str:
    """Inference rate (exact recovery of the withheld fact) per category and answerer setup, all personas."""
    pi = qa["privacy_inference"]
    conds = [c for c in QC if c in pi]
    cats = sorted({c for v in pi.values() for c in v if c != "all"}) + ["all"]
    head = "Withheld fact & $n$ & " + " & ".join(QA_LABEL[c] for c in conds) + " \\\\"
    lines = ["\\begin{tabular}{lr" + "r" * len(conds) + "}", "\\toprule", head, "\\midrule"]
    for cat in cats:
        n = pi[conds[0]][cat]["n"]
        lines.append(f"{cat} & {fmt(n)} & " + " & ".join(f3(pi[c][cat]["inferred"]) for c in conds) + " \\\\")
    return "\n".join(lines + ["\\bottomrule", "\\end{tabular}", ""])


def er_macros(m: dict, er: dict) -> None:
    em = er["meta"]
    m["ErPersonas"] = em["personas"]
    m["ErLlmModel"] = em["llm_model"]
    m["ErFuzzyThr"] = em["fuzzy_threshold"]
    m["ErTfidfThr"] = m["ErEmbedThr"] = em.get("tfidf_threshold", em.get("embedding_threshold"))
    m["ErLlmCalls"] = em["llm"]["calls"]
    m["ErLlmErrors"] = em["llm"]["errors"]
    m["ErLlmRetries"] = em["llm"]["retries"]
    m["ErLlmParseFailures"] = em["llm"]["parse_failures"]
    m["ErLlmUsd"] = f"{em['llm']['usd']:.2f}"
    r0 = next(r for r in er["rows"] if r["resolver"] == "exact_label" and r["context"] == "off" and r["rate"] == 0)
    m["ErAliasesMean"] = round(r0["n_aliases"])
    m["ErContactsMean"] = round(r0["n_contacts"])
    pp = [p for p in er["per_persona"] if p["resolver"] == "exact_label" and p["context"] == "off" and p["rate"] == 0]
    m["ErUnlabelledPct"] = round(100 * sum(p["n_aliases"] - p["n_labelled_aliases"] for p in pp) / sum(p["n_aliases"] for p in pp))
    _er_row_macros(m, er["rows"])
    _er_row_macros(m, er.get("rows_test", []), "Test")
    rows = {(r["resolver"], r["context"], r["rate"]): r for r in er["rows"]}
    m["ErFuzzyMaxDiff"] = f3(max(abs(rows[("fuzzy_label", c, r)]["aa_pw_f"] - rows[("exact_label", c, r)]["aa_pw_f"])
                                 for c in ("on", "off") for r in (0.0, 0.25, 0.5)))
    m["ErMarginLlmExact"] = f3(rows[("llm", "on", 0.0)]["aa_pw_f"] - rows[("exact_label", "on", 0.0)]["aa_pw_f"])
    put_ci(m, "ErMarginLlmExact", er.get("er_margins", {}).get("llm_vs_exact_label_on_0", {}).get("ci"))


def er_table(er: dict) -> str:
    lines = ["\\begin{tabular}{llrrrrr}", "\\hline", "Resolver & Context & Rate & P$_{pw}$ & R$_{pw}$ & F1$_{pw}$ & F1$_{B^3}$ \\\\", "\\hline"]
    for r in er["rows"]:
        if r["resolver"] == "fuzzy_label" or r["rate"] == 0.25:
            continue
        cells = [f"{r[k]:.3f}" for k in ("aa_pw_p", "aa_pw_r", "aa_pw_f", "aa_bc_f")]
        cells[2] += " " + ci_text(r.get("aa_pw_f_ci"))
        vals = " & ".join(cells)
        lines.append(f"{ER_LABEL.get(r['resolver'], r['resolver'])} & {r['context']} & {r['rate']:.2f} & {vals} \\\\")
    return "\n".join(lines + ["\\hline", "\\end{tabular}", ""])


def qa_size_macros(m: dict, qm: dict, first: dict) -> None:
    """``QaNQuestions``: the full gated benchmark (population of the sample, ``meta.sample``); ``QaNSample``: the evaluated sample."""
    m["QaNQuestions"] = fmt(qm.get("sample", {}).get("population", first["n"]))
    m["QaNSample"] = fmt(first["n"])


def qa_macros(m: dict, qa: dict, extra: dict) -> None:
    qm = qa["meta"]
    rows = qa["rows"]
    first = rows[0]
    m["QaPersonas"] = len(qm["personas"])
    m["QaLlmErrors"] = qm["llm"]["llm_errors"]
    m["QaLlmUsd"] = f1(qm["llm"]["usd"] + qm["tqa_llm"]["usd"])
    m["QaTransportErrors"] = sum(r.get("transport_errors", 0) for r in rows)
    m["QaParseFailures"] = sum(r["parse_failures"] for r in rows)
    m["QaExecFailures"] = sum(r["exec_failures"] for r in rows)
    m["QaOutputs"] = fmt(sum(r["n"] for r in rows))
    m["QaGoldEmpty"] = first["n_gold_empty"]
    qa_size_macros(m, qm, first)
    m["QaNUnanswerable"] = first["n"] - first["n_answerable"]
    m["QaNBehaviour"] = first["n_behaviour"]
    m["QaBackgroundRequired"] = qm["background_required_count"]
    for r in rows:
        t = f"{QC[r['condition']]}{RATE[r['rate']]}"
        m[f"QaNAnswerable{t}"] = fmt(r["n_answerable"])
        m[f"QaNNonEmpty{t}"] = fmt(r["n_nonempty"])
        m[f"QaFOneAnswerable{t}"] = f3(r["f1_answerable"])
        m[f"QaFOneNonEmpty{t}"] = f3(r["f1_nonempty"])
        put_ci(m, f"QaFOneNonEmpty{t}", r.get("f1_nonempty_ci"))
        m[f"QaEmNonEmpty{t}"] = f3(r["em_nonempty"])
        m[f"QaAbst{t}"] = "--" if r["abstention_acc"] is None else f3(r["abstention_acc"])
        if "delta_f1_vs_rate0_ne" in r:
            m[f"QaDeltaNonEmpty{t}"] = f3(r["delta_f1_vs_rate0_ne"])
            put_ci(m, f"QaDeltaNonEmpty{t}", r.get("delta_f1_vs_rate0_ne_ci"))
            m[f"QaNDelta{t}"] = fmt(r["n_delta_ne"])
        if r["rate"] == 0.0:
            m[f"QaFOneSingle{t}"] = f3(r["f1_single_ne"])
            m[f"QaFOneCross{t}"] = f3(r["f1_cross_ne"])
            put_ci(m, f"QaFOneSingle{t}", r.get("f1_single_ne_ci"))
            put_ci(m, f"QaFOneCross{t}", r.get("f1_cross_ne_ci"))
            m[f"QaBoolAcc{t}"] = f3n(r.get("bool_acc"))
            put_ci(m, f"QaBoolAcc{t}", r.get("bool_acc_ci"))
            m[f"QaNSingle{t}"] = fmt(r["n_nonempty_single"])
            m[f"QaNCross{t}"] = fmt(r["n_nonempty_cross"])
    m["QaFOneBgTplSchema"] = f3(extra["schema|0.0"]["bg_tpl_all"]["f1"])
    m["QaFOneBgTplSchemaBg"] = f3(extra["schema+background|0.0"]["bg_tpl_all"]["f1"])
    m["QaFOneBgTplNone"] = f3(extra["none|0.0"]["bg_tpl_all"]["f1"])
    m["QaBgTplEmptySchemaBg"] = f3(extra["schema+background|0.0"]["bg_tpl_all"]["abstained"])  # share of t45-t48 answers returning an empty result
    m["QaBgTplEmptySchemaBgFs"] = f3(extra["schema+background+fewshot|0.0"]["bg_tpl_all"]["abstained"])  # same share with few-shot examples
    n_bg = extra["schema|0.0"]["bg_tpl_all"]["n"]
    m["QaBgTplN"], m["QaBgTplTemplates"] = fmt(n_bg), word(n_bg // len(qm["personas"]))
    for cond, tag in (("schema+fewshot", "SchemaFs"), ("schema+background+fewshot", "SchemaBgFs")):
        bt = extra.get(f"{cond}|0.0", {}).get("bg_tpl_all")
        m[f"QaFOneBgTpl{tag}"] = f3(bt["f1"]) if bt else "--"
    # schema+background at rate 0 without the t45-t48 questions (all of them are in its non-empty subset)
    sb = next(r for r in rows if r["condition"] == "schema+background" and r["rate"] == 0.0)
    bg = extra["schema+background|0.0"]["bg_tpl_all"]
    m["QaFOneNonBgSchemaBgZero"] = f3((sb["f1_nonempty"] * sb["n_nonempty"] - bg["f1"] * bg["n"]) / (sb["n_nonempty"] - bg["n"]))
    b = extra["schema|0.0"]["boolean"]
    m["QaBoolN"], m["QaBoolTrue"] = fmt(b["n_all"]), fmt(b["n_true"])
    m["QaBoolConstTrueAcc"] = f3(b["const_true_acc_all"])
    m["QaBoolFalse"] = fmt(b["n_false"])
    for cond, tag in (("none", "None"), ("schema", "Schema"), ("schema+background", "SchemaBg")):
        bc = extra[f"{cond}|0.0"]["boolean"]
        # EM on the gold-true ASKs only (denominator n_true); "false or empty" = the query returned false or an empty set
        m[f"QaBoolEmTrue{tag}"] = f3(bc["model_em_true"])
        m[f"QaBoolFalseOrEmpty{tag}"] = f3(bc["model_abstain_on_true"])
        m[f"QaBoolEmAll{tag}"] = f3(bc["model_em_all"])   # all boolean questions, gold-false ones included
    bal = extra.get("balance", {})
    sc = next(r for r in rows if r["condition"] == "schema" and r["rate"] == 0.0)   # baselines: schema rate-0 subset
    yes, no = b["n_true"], b["n_false"]
    m["QaBoolYes"], m["QaBoolNo"] = fmt(yes), fmt(no)
    m["QaBoolYesPct"] = f1(100 * yes / (yes + no)) if yes + no else "--"
    m["QaNegTemplates"] = m["QaParamTemplates"] = bal.get("n_param_templates", 0)
    # per-template yes/no balance: share of yes per boolean template (gold, schema rate 0)
    shares = [v["yes"] / (v["yes"] + v["no"]) for v in bal.get("by_template", {}).values() if v["yes"] + v["no"]]
    m["QaBoolTplN"] = len(shares)
    m["QaBoolTplBalancedN"] = sum(abs(x - 0.5) < 1e-9 for x in shares)
    m["QaBoolTplMinYesPct"] = f1(100 * min(shares)) if shares else "--"
    m["QaBoolTplMaxYesPct"] = f1(100 * max(shares)) if shares else "--"
    for key, name in (("base_const_yes_f1", "QaBaseConstYesF"), ("base_majority_f1", "QaBaseMajorityF"),
                      ("base_const_yes_bool_acc", "QaBaseConstYesBoolAcc"), ("base_const_no_bool_acc", "QaBaseConstNoBoolAcc"),
                      ("base_majority_bool_acc", "QaBaseMajorityBoolAcc")):
        m[name] = f3n(sc.get(key))
        put_ci(m, name, sc.get(f"{key}_ci"))
    for r in qa["tqa_rows"]:                    # empty when the text QA was not rerun (the Qa sample run): no macros
        m[f"QaTqaF{RATE[r['rate']]}"] = f3(r["f1"])
    if qa["tqa_rows"]:
        m["QaTqaN"] = qa["tqa_rows"][0]["n_personas"]
    # test split (majority baseline fitted on train+dev; few-shot pool = dev personas)
    test = qm.get("test_personas", [])
    if test:
        m["SplitTestPersonas"] = len(test)
    for r in qa.get("rows_test", []):
        t = f"{QC[r['condition']]}{RATE[r['rate']]}Test"
        m[f"QaNNonEmpty{t}"] = fmt(r["n_nonempty"])
        m[f"QaFOneNonEmpty{t}"] = f3(r["f1_nonempty"])
        put_ci(m, f"QaFOneNonEmpty{t}", r.get("f1_nonempty_ci"))
        if r["condition"] == "schema" and r["rate"] == 0.0:
            for key, name in (("base_majority_f1", "QaBaseMajorityFTest"), ("base_const_yes_f1", "QaBaseConstYesFTest"),
                              ("base_majority_bool_acc", "QaBaseMajorityBoolAccTest")):
                m[name] = f3n(r.get(key))
                put_ci(m, name, r.get(f"{key}_ci"))


def gate_macros(m: dict, g: dict) -> None:
    """QA gate counts (scripts/eval_drivers/qa_gate_summary.py)."""
    m["QaNAsked"], m["QaNDropped"] = fmt(g["asked"]), fmt(g["dropped"])
    m["QaNDroppedTpl"], m["QaNBothEmpty"] = fmt(g["dropped_template"]), fmt(g["both_empty"])
    m["QaTplKept"], m["QaTplTotal"] = g["templates_kept"], g["templates_total"]
    m["QaTplDropped"] = word(g["templates_dropped"])


QA_LABEL = {"none": "none", "schema": "schema", "schema+background": "schema+bg",
            "schema+fewshot": "schema, 3-shot", "schema+background+fewshot": "schema+bg, 3-shot"}


def qa_table(qa: dict) -> str:
    def fm(x):
        return "--" if x is None else f2(x)

    def f1ci(v, ci):
        return "--" if v is None else f"{f2(v)} {ci_text(ci)}" if ci and ci[0] is not None else f2(v)
    out = ["\\scriptsize\\setlength{\\tabcolsep}{1.5pt}", "\\begin{tabular}{llrlrrrrr}", "\\toprule",
           "Condition & Removal & $n$ & F1 [95\\% CI] & F1 single & F1 cross & Acc. yes/no & $\\Delta$F1 & "
           "Fail (parse/transp.) \\\\", "\\midrule"]
    rows = qa["rows"]
    zero = [r for r in rows if r["condition"] in ("none", "schema", "schema+background") and r["rate"] != 0.25]
    few = [r for r in rows if r["condition"].endswith("+fewshot")]
    for r in zero + few:
        out.append(f"{QA_LABEL.get(r['condition'], r['condition'])} & {r['rate']:.2f} & {fmt(r['n_nonempty'])} & "
                   f"{f1ci(r['f1_nonempty'], r.get('f1_nonempty_ci'))} & "
                   f"{fm(r['f1_single_ne'])} & {fm(r['f1_cross_ne'])} & {fm(r.get('bool_acc'))} & "
                   f"{fm(r.get('delta_f1_vs_rate0_ne'))} & {r['parse_failures']}/{r.get('transport_errors', 0)} \\\\")
    sc = next((r for r in rows if r["condition"] == "schema" and r["rate"] == 0.0), None)
    if sc is not None:
        out.append("\\midrule")
        for label, k, acc in (("constant yes", "base_const_yes", "base_const_yes_bool_acc"),
                              ("constant no", "base_const_no", "base_const_no_bool_acc"),
                              ("majority (dev)", "base_majority", "base_majority_bool_acc")):
            out.append(f"{label} & 0.00 & {fmt(sc['n_nonempty'])} & {f1ci(sc.get(k + '_f1'), sc.get(k + '_f1_ci'))} & "
                       f"-- & -- & {fm(sc.get(acc))} & -- & -- \\\\")
    note = ("F1 on the non-empty answerable subset ($n$); yes/no questions are scored by exact match, and yes and no "
            "are balanced. CI: 95\\% percentile bootstrap over personas. $\\Delta$F1: paired change against rate 0. "
            "3-shot: three examples from development personas, rate 0 only. schema+bg: with the background graph. "
            "Baselines on the schema subset; majority: most frequent gold answer per template on the development "
            "personas; constant no has no F1. Rows for rate 0.25 are omitted.")
    out += ["\\midrule", f"\\multicolumn{{9}}{{p{{0.97\\linewidth}}}}{{\\footnotesize {note}}} \\\\", "\\bottomrule",
            "\\end{tabular}", ""]
    return "\n".join(out)


def ds_macros(m: dict, ds: dict) -> None:
    dp = ds["personas"]
    m["DsPersonas"] = len(dp)
    names = {"a": "Props", "b": "Event", "c": "Overlap", "d": "Refill"}
    modes = {"none": "None", "rdfs": "Rdfs", "owlrl": "Owl"}

    def mean(mode, q):
        v = [p["counts"][mode][q] for p in dp.values()]
        return sum(v) / len(v), sum(1 for x in v if x)

    def cell(x):
        s = f"{x:.1f}"
        whole, dec = s.split(".")
        return fmt(int(whole)) + "." + dec
    for q, nm in names.items():
        for mode, mk in modes.items():
            mu, nz = mean(mode, q)
            m[f"Ds{nm}{mk}"] = cell(mu)
            m[f"Ds{nm}{mk}Nz"] = nz
        m[f"Ds{nm}Direct"] = cell(mean("none", q + "_direct")[0])
    m["DsEqual"] = int(all(p["counts"]["rdfs"] == p["counts"]["owlrl"] for p in dp.values()))
    m["DsDirectEqual"] = int(all(p["counts"]["none"][q + "_direct"] == p["counts"]["rdfs"][q] for p in dp.values() for q in names))
    for mode, mk in (("none", "None"), ("rdfs", "Rdfs"), ("owlrl", "Owlrl")):
        m[f"DsSec{mk}"] = f1(ds["mean_seconds_per_persona"][mode])
    demo = [h for q, h in ds["hierarchy_cost"].items() if ds["queries"][q]["kind"] == "demo"]
    m["DsDemoQueries"] = word(len(demo))
    m["DsReasonedTermsMin"] = word(min(h["reasoned_terms"] for h in demo))
    m["DsReasonedTermsMax"] = word(max(h["reasoned_terms"] for h in demo))
    m["DsEnumTermsMin"] = word(min(h["enumerated_terms"] for h in demo))
    m["DsEnumTermsMax"] = word(max(h["enumerated_terms"] for h in demo))
    m["DsTimeouts"] = sum(s["timeouts"] for q in ds["queries"].values() for s in q["reasoning"].values())


def ds_table(ds: dict) -> str:
    hc = ds["hierarchy_cost"]
    rows = (("a", r"(a) \path{schema:participant}, \path{schema:location}", "Props"),
            ("b", r"(b) all \path{schema:Event}", "Event"),
            ("c", "(c) events overlapping a trip", "Overlap"),
            ("d", "(d) refills within a trip", "Refill"))
    lines = ["\\begin{tabular}{@{}lcrrrr@{}}", "\\toprule", "Query & Terms & Direct & None & RDFS & OWL RL \\\\", "\\midrule"]
    for q, label, nm in rows:
        terms = f"{hc[q]['reasoned_terms']} / {hc[q]['enumerated_terms']}"
        lines.append(f"{label} & {terms} & \\numDs{nm}Direct & \\numDs{nm}None & \\numDs{nm}Rdfs & \\numDs{nm}Owl \\\\")
    return "\n".join(lines + ["\\bottomrule", "\\end{tabular}", ""])


#: Vocabulary table rows: prefix -> (name, what it is used for), in table order.
VOCABULARIES = {
    "llmp": ("LLMP", "persona identity, behaviour, relationships, preferences"),
    "foaf": ("FOAF", "contacts, persons"),
    "schema": ("schema.org", "events, orders, documents, places, trips"),
    "sosa": ("SOSA/SSN", "sensor observations"),
    "fhir": ("FHIR RDF", "conditions, medications"),
    "time": ("OWL-Time", "intervals and instants"),
    "prov": ("PROV-O", "provenance"),
    "dpv": ("DPV", "sensitivity categories"),
    "sioc": ("SIOC", "message threads"),
    "bio": ("BIO", "life events, positions"),
    "rel": ("RELATIONSHIP", "relationship types"),
    "skos": ("SKOS", "concepts for topics and categories"),
    "synthpkg": ("synthpkg", "benchmark-specific extensions"),
}


#: RDF/RDFS/OWL/XSD (rdf:type, rdfs:label) are not counted as a modelling vocabulary of the table.
W3C_CORE = {"rdf", "rdfs", "owl", "xsd"}


def vocab_table(vc: dict) -> str:
    """Distinct classes and properties per vocabulary in Core's observed graphs (vocabularies in use only)."""
    used = {p: c for p, c in vc["observed"].items() if (c["classes"] or c["properties"]) and p not in W3C_CORE}
    unknown = set(used) - set(VOCABULARIES)
    if unknown:
        raise SystemExit(f"vocabulary table: no description for {sorted(unknown)}")
    lines = ["\\begin{tabular}{llp{5.2cm}rr}", "\\toprule", "Prefix & Vocabulary & Used for & Cls. & Prop. \\\\",
             "\\midrule"]
    lines += [f"\\texttt{{{p}:}} & {VOCABULARIES[p][0]} & {VOCABULARIES[p][1]} & {used[p]['classes']} & "
              f"{used[p]['properties']} \\\\" for p in VOCABULARIES if p in used]
    return "\n".join(lines + ["\\bottomrule", "\\end{tabular}", ""])


def collections_table() -> str:
    return r"""{\footnotesize\setlength{\tabcolsep}{3pt}
\begin{tabular}{@{}lrrrrrrrr@{}}
\toprule
 & & \multicolumn{4}{c}{Triples} & \multicolumn{3}{c}{Time per persona (s)} \\
\cmidrule(lr){3-6}\cmidrule(l){7-9}
Dataset & Personas & Observed & Private & Annot. & Backgr. & LLM & Rebuild & Checks \\
\midrule
SynthPKG-60 & 60 & \numCoreObserved & \numCorePrivate & \numCoreAnnot & \numCoreBackground & \numTimeCoreLlm & \numTimeCoreRebuild & \numTimeCoreChecks \\
SynthPKG-60 alias view & 60 & \numAliasObserved & \numAliasPrivate & \numAliasAnnot & \numAliasBackground & -- & \numTimeAliasRebuild & \numTimeAliasChecks \\
SynthPKG-2 & 2 & \numMiniObserved & \numMiniPrivate & \numMiniAnnot & \numMiniBackground & -- & \numTimeMiniRebuild & \numTimeMiniChecks \\
\bottomrule
\end{tabular}}
"""


# ---------------- EQ1: valid, consistent and reproducible data ----------------
EQ1_DATASETS = (("Core", "synthpkg-60"), ("Mini", "synthpkg-2"))
EQ1_NS = "https://w3id.org/synthpkg/"
EQ1_REQUIRED = ("semantic_quality.json", "timings.json", "qa_gate.json", "qa_gate_mini.json",
                "blind_gold_t45_48.json", "reproduce.log")


def _need(path: Path) -> Path:
    if not path.is_file():
        raise FileNotFoundError(f"EQ1 input missing: {path}")
    return path


def declared_scope(ttl: Path) -> dict:
    """Own classes / properties declared in synthpkg.ttl (the counts scope of the resource)."""
    from rdflib import OWL, RDF, RDFS, Graph
    g = Graph().parse(str(_need(ttl)))
    own = lambda types: {s for t in types for s in g.subjects(RDF.type, t) if str(s).startswith(EQ1_NS)}
    obj, dat = own([OWL.ObjectProperty]), own([OWL.DatatypeProperty])
    return {"classes": len(own([OWL.Class, RDFS.Class])), "object": len(obj), "datatype": len(dat),
            "properties": len(obj | dat)}


def hermit_verdict(summary: Path, name: str = "synthpkg") -> str:
    """'consistent' from the `<name>: HermiT consistent, no unsatisfiable classes` line of
    out/ontology-checks/summary.txt; anything else raises."""
    line = next((l for l in _need(summary).read_text().splitlines() if l.startswith(f"{name}: HermiT")), None)
    if line != f"{name}: HermiT consistent, no unsatisfiable classes":
        raise ValueError(f"{summary}: no HermiT 'consistent, no unsatisfiable classes' line for {name} (got {line!r})")
    return "consistent"


def repro_counts(log: Path) -> tuple[int, int]:
    """(identical, compared) files of scripts/reproduce.py; raises unless it ended with REPRODUCTION OK."""
    text = _need(log).read_text()
    mt = re.search(r"files compared: (\d+); identical: (\d+)", text)
    if not mt or "REPRODUCTION OK" not in text or mt.group(1) != mt.group(2):
        raise ValueError(f"{log}: reproduction did not succeed (need 'REPRODUCTION OK' with all files identical)")
    return int(mt.group(2)), int(mt.group(1))


def llm_usage(usage: Path, prices: dict) -> dict:
    """Calls, tokens and nominal USD (tokens x list price) of a collection's usage.jsonl. Text calls (role "story") are
    priced; image calls (portraits, no list price) are only counted; any other role raises."""
    from experiments.eswc.lib.prices import usd
    rows = [json.loads(l) for l in _need(usage).read_text().splitlines() if l.strip()]
    other = {r["role"] for r in rows} - {"story", "image"}
    if other:
        raise ValueError(f"{usage}: unexpected usage role(s) {sorted(other)}")
    calls = [r for r in rows if r["role"] == "story"]
    cost = [usd(c["tokens_in"], c["tokens_out"], c["model"], prices) for c in calls]
    if None in cost:
        raise ValueError(f"{usage}: a model has no verified price in experiments/eswc/lib/prices.yaml")
    return {"calls": len(calls), "image_calls": len(rows) - len(calls), "tokens_in": sum(c["tokens_in"] for c in calls),
            "tokens_out": sum(c["tokens_out"] for c in calls), "usd": sum(cost)}


def prepare_eq1_inputs(d: Path, repo: Path, blind_gold: Path, run_reproduce: bool = False) -> None:
    """(Re)create qa_gate.json, qa_gate_mini.json, blind_gold_t45_48.json (and with ``run_reproduce`` reproduce.log) in ``d``."""
    from scripts.eval_drivers.qa_gate_summary import summarize
    d.mkdir(parents=True, exist_ok=True)
    for name, cid in (("qa_gate.json", "synthpkg-60"), ("qa_gate_mini.json", "synthpkg-2")):
        (d / name).write_text(json.dumps(summarize(repo / "collections" / cid), indent=1) + "\n")
    shutil.copyfile(_need(blind_gold), d / "blind_gold_t45_48.json")
    if run_reproduce:
        with (d / "reproduce.log").open("w") as fh:
            subprocess.run([sys.executable, str(repo / "scripts" / "reproduce.py")], cwd=repo, stdout=fh,
                           stderr=subprocess.STDOUT, check=False)


def load_eq1_inputs(d: Path, repo: Path, checks: Path) -> dict:
    """Read every EQ1 input (``d`` = results dir, ``repo`` = checkout, ``checks`` = out/ontology-checks); a missing
    file or key raises (nothing is invented)."""
    from experiments.eswc.lib.prices import load_prices
    for n in EQ1_REQUIRED:
        _need(d / n)
    prices = load_prices()
    return {"sq": load(d, "semantic_quality.json"), "timings": load(d, "timings.json"),
            "gate": {"Core": load(d, "qa_gate.json"), "Mini": load(d, "qa_gate_mini.json")},
            "blind": load(d, "blind_gold_t45_48.json"), "repro": repro_counts(d / "reproduce.log"),
            "hermit": hermit_verdict(checks / "summary.txt"),
            "scope": declared_scope(repo / "ontology" / "synthpkg.ttl"),
            "usage": {k: llm_usage(repo / "collections" / cid / "usage.jsonl", prices) for k, cid in EQ1_DATASETS}}


def _cq_counts(personas: dict) -> dict[str, tuple[int, int]]:
    """CQ -> (non-empty, applicable personas); 'persona-dependent' = the persona lacks the data (not applicable)."""
    out: dict[str, list[int]] = {}
    for p in personas.values():
        for cq, st in p["cq"].items():
            c = out.setdefault(cq, [0, 0])
            c[0] += st == "ok"
            c[1] += st != "persona-dependent"
    return {k: (v[0], v[1]) for k, v in out.items()}


def eq1_macros(m: dict, inp: dict) -> None:
    sc = inp["scope"]
    m["EqOneClassesScope"], m["EqOnePropsScope"] = sc["classes"], sc["properties"]
    m["EqOneObjPropsScope"], m["EqOneDataPropsScope"] = sc["object"], sc["datatype"]
    m["EqOneHermitSynth"] = inp["hermit"]
    m["EqOneHermitYes"] = "True" if inp["hermit"] == "consistent" else "False"
    m["EqOneReproIdentical"], m["EqOneReproCompared"] = inp["repro"]
    b = inp["blind"]
    m["EqOneBlindGoldKept"], m["EqOneBlindGoldAsked"] = b["n_kept"], b["n_asked"]
    for key, cid in EQ1_DATASETS:
        s = inp["sq"][cid]
        ck, n = s["checks"], s["personas_total"]
        m[f"EqOnePersonas{key}"] = n
        m[f"EqOneShaclPass{key}"], m[f"EqOneShaclTot{key}"] = ck["shacl"]["passing"], ck["shacl"]["total"]
        m[f"EqOneShaclPct{key}"] = f1(100 * ck["shacl"]["passing"] / ck["shacl"]["total"])
        rl = ck["disjoint_type_conflicts"]
        m[f"EqOneRlPass{key}"], m[f"EqOneRlTot{key}"] = rl["passing"], rl["total"]
        m[f"EqOneSameasWrong{key}"] = ck["sameas_collapse"]["total"] - ck["sameas_collapse"]["passing"]
        cqs = _cq_counts(s["personas"])
        for cq, (ne, ap) in cqs.items():
            name = str(word(int(cq[2:]))).capitalize()
            m[f"EqOneCq{name}NonEmpty{key}"], m[f"EqOneCq{name}Appl{key}"] = ne, ap
        m[f"EqOneCqsAll{key}"] = sum(ne == ap for ne, ap in cqs.values())
        m[f"EqOneCqsTotal{key}"] = len(cqs)
        g = inp["gate"][key]
        m[f"EqOneGoldKept{key}"], m[f"EqOneGoldAsked{key}"] = fmt(g["kept"]), fmt(g["asked"])
        ms = s["measurements"]
        m[f"EqOneInferredPrivate{key}"] = ms["inferred_private_triples"]
        m[f"EqOneInferredWithheld{key}"] = ms["inferred_withheld_values"]
        m[f"EqOneAssertedPrivate{key}"] = ms["asserted_private_triples"]
        u = inp["usage"][key]
        m[f"EqOneLlmCalls{key}"] = fmt(u["calls"])
        m[f"EqOneImageCalls{key}"] = u["image_calls"]
        m[f"EqOneLlmTokensIn{key}"], m[f"EqOneLlmTokensOut{key}"] = fmt(u["tokens_in"]), fmt(u["tokens_out"])
        m[f"EqOneLlmUsd{key}"], m[f"EqOneLlmUsdPerPersona{key}"] = f"{u['usd']:.2f}", f"{u['usd'] / n:.2f}"
        walls = [p["wall_s"] for p in s["personas"].values()]
        m[f"EqOneCheckMedian{key}"], m[f"EqOneCheckTotal{key}"] = f1(statistics.median(walls)), f1(sum(walls) / 60)
        t = inp["timings"][f"{'core' if key == 'Core' else 'mini'}_rebuild"]
        m[f"EqOneRebuildTotal{key}"], m[f"EqOneRebuildPerPersona{key}"] = f1(t["wall_s"] / 60), f1(t["wall_s"] / t["personas"])
    llm = inp["timings"]["core_llm"]
    m["EqOneLlmWallPerPersonaCore"] = f1(llm["wall_s"] / llm["personas"])


def eq1_table() -> str:
    return r"""\begingroup\footnotesize\setlength{\tabcolsep}{6pt}
\setbox0\hbox{\begin{tabular}{@{}lcc@{}}
\toprule
Question & SynthPKG-60 & SynthPKG-2 \\
\midrule
Do all personas pass SHACL validation?$^{a}$ & \numEqOneShaclPassCore/\numEqOneShaclTotCore & \numEqOneShaclPassMini/\numEqOneShaclTotMini \\
Is the ontology consistent (HermiT)? & \numEqOneHermitYes & \numEqOneHermitYes \\
Is the OWL~2~RL closure free of disjoint-type conflicts? & \numEqOneRlPassCore/\numEqOneRlTotCore & \numEqOneRlPassMini/\numEqOneRlTotMini \\
Do all \numEqOneCqsTotalCore{} CQs return results where their records exist? & \numEqOneCqsAllCore/\numEqOneCqsTotalCore & \numEqOneCqsAllMini/\numEqOneCqsTotalMini \\
Private-only triples in the OWL~2~RL closure of the task input view & \numEqOneInferredPrivateCore & \numEqOneInferredPrivateMini \\
Does an offline rebuild give identical files? & n/a$^{b}$ & \numEqOneReproIdentical/\numEqOneReproCompared \\
Time (s) / LLM cost (\$) per persona$^{c}$ & \numEqOneRebuildPerPersonaCore{} / \numEqOneLlmUsdPerPersonaCore & \numEqOneRebuildPerPersonaMini{} / \numEqOneLlmUsdPerPersonaMini \\
\bottomrule
\end{tabular}}
\dimen0=\wd0\centerline{\box0}\smallskip
\centerline{\parbox{\dimen0}{\raggedright\footnotesize\noindent $^{a}$~Same counts for the task input view and the full dataset (\numShaclFullShapesAppliedSynth{} shapes), with \numShaclInputViewViolationsSynth{} and \numShaclFullViolationsSynth{} violations (SynthPKG-60), \numShaclInputViewViolationsMini{} and \numShaclFullViolationsMini{} (SynthPKG-2).
$^{b}$~Run on SynthPKG-2 only.
$^{c}$~Offline build wall-clock time per persona. Cost is logged tokens $\times$ list price, cached replays included; it is not an invoice. Totals: \$\numEqOneLlmUsdCore{} and \$\numEqOneLlmUsdMini{}; portrait-image calls (Figure~\ref{fig:overview}) are unpriced.
Wrong \texttt{owl:sameAs} merges: \numEqOneSameasWrongCore{} and \numEqOneSameasWrongMini{}; derived withheld values: \numEqOneInferredWithheldCore{} and \numEqOneInferredWithheldMini{}.}}
\endgroup
"""


def sq_table(rows) -> str:
    lines = ["\\begin{tabular}{@{}lrr@{}}", "\\toprule", "Check on SynthPKG-60 & Personas passing & Findings \\\\", "\\midrule"]
    lines += [f"{a} & {b} & {d} \\\\" for a, b, d in rows]
    lines.append("CQ3, CQ7 non-empty / empty and persona-dependent & \\numSqCqThreeNonEmpty/\\numSqCqThreePersonaDep, \\numSqCqSevenNonEmpty/\\numSqCqSevenPersonaDep & 0 \\\\")
    return "\n".join(lines + ["\\bottomrule", "\\end{tabular}", ""])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--paper", required=True, type=Path)
    ap.add_argument("--ontology-checks", type=Path, default=REPO / "out" / "ontology-checks",
                    help="dir with summary.txt of the ontology checks (HermiT verdict)")
    ap.add_argument("--repo", type=Path, default=REPO, help="checkout holding ontology/ and collections/*/usage.jsonl")
    ap.add_argument("--blind-gold", type=Path, default=REPO / "out" / "task9" / "blind-gold-t45-48.json")
    ap.add_argument("--prepare-eq1", action="store_true", help="first (re)create the EQ1 input files in --data")
    ap.add_argument("--run-reproduce", action="store_true", help="with --prepare-eq1: also re-run scripts/reproduce.py")
    ap.add_argument("--collect-eval", type=Path, metavar="EVAL_DIR",
                    help="first copy the ER/QA result files of the run (out/eval-r3) into --data")
    ap.add_argument("--eq1-only", action="store_true",
                    help="write only tables/eqone-numbers.tex and tables/eq1.tex (other result files may be missing)")
    a = ap.parse_args()
    d, tdir = a.data, a.paper / "tables"
    tdir.mkdir(parents=True, exist_ok=True)
    if a.collect_eval:
        print("collected:", ", ".join(collect_eval(a.collect_eval, d)))
    if a.prepare_eq1:
        prepare_eq1_inputs(d, a.repo, a.blind_gold, a.run_reproduce)
    eq: dict = {}
    eq1_macros(eq, load_eq1_inputs(d, a.repo, a.ontology_checks))
    (tdir / "eq1.tex").write_text(eq1_table())
    if a.eq1_only:
        lines = ["% generated by scripts/make_paper_numbers.py --eq1-only; do not edit"]
        lines += [f"\\newcommand{{\\num{k}}}{{{v}}}" for k, v in eq.items()]
        (tdir / "eqone-numbers.tex").write_text("\n".join(lines) + "\n")
        print(f"{len(eq)} EQ1 macros")
        return
    m: dict = {}
    stats, sq, lang = load(d, "stats.json"), load(d, "semantic_quality.json"), load(d, "language_tags.json")
    collection_macros(m, stats, load(d, "timings.json"), load(d, "core_manifest.json"))
    vc = load(d, "vocab_counts.json")
    vocab_macros(m, vc)
    sq_macros(m, sq)
    if (d / "shacl_input_view.json").is_file():
        shacl_view_macros(m, load(d, "shacl_input_view.json"))
    er = load(d, "er_results.json")
    er_macros(m, er)
    qa = load(d, "qa_results.json")
    qa_macros(m, qa, load(d, "qa_extra.json"))
    m["BlindAgentModel"] = BLIND_AGENT_MODEL
    er_hard = load(d, "er_hard_results.json") if (d / "er_hard_results.json").is_file() else None
    if er_hard:
        er_hard_macros(m, er_hard)
    er_mask = load(d, "er_hard_mask_results.json") if (d / "er_hard_mask_results.json").is_file() else None
    if er_mask:
        er_mask_macros(m, er_mask)
    pr = load(d, "privacy.json") if (d / "privacy.json").is_file() else None
    if pr:
        privacy_macros(m, pr)
    pi = load(d, "privacy_inference.json") if (d / "privacy_inference.json").is_file() else (pi_from_privacy(pr) if pr else {})
    pi_macros(m, pi, qa)
    if (d / "qa_gate.json").is_file():
        gate_macros(m, load(d, "qa_gate.json"))
    if (d / "audits.json").is_file():           # coherence + consistency audit violations, all collections
        m["AuditViolations"] = fmt(sum(c["violations"] for c in load(d, "audits.json").values()))
    ds = load(d, "downstream.json")
    ds_macros(m, ds)
    m.update(eq)
    out = ["% generated by scripts/make_paper_numbers.py; do not edit"]
    out += [f"\\newcommand{{\\num{k}}}{{{v}}}" for k, v in m.items()]
    (tdir / "numbers.tex").write_text("\n".join(out) + "\n")
    pend = ["% Macros whose numbers could not be produced; each is a visible ?? in the PDF.",
            "\\newcommand{\\pending}{\\textbf{??}}"] + [f"\\newcommand{{\\num{k}}}{{\\pending}}" for k in PENDING]
    (tdir / "numbers-pending.tex").write_text("\n".join(pend) + "\n")
    (tdir / "collections.tex").write_text(collections_table())
    (tdir / "semantic_quality_paper.tex").write_text(sq_table(sq_rows(sq, lang)))
    (tdir / "er_paper.tex").write_text(er_table(er))
    if er_hard:
        (tdir / "er_hard_paper.tex").write_text(er_table(er_hard))
    if er_mask:
        (tdir / "er_hard_mask_paper.tex").write_text(er_table(er_mask))
    if er_hard and er_mask and pr:
        from scripts.make_eval_reporting import eq2_rows, eq2_table
        (tdir / "eq2.tex").write_text(eq2_table(eq2_rows(er_hard, er_mask, qa, pr)))
    if "privacy_inference" in qa:
        (tdir / "privacy_inference.tex").write_text(pi_table(qa))
    (tdir / "qa.tex").write_text(qa_table(qa))
    (tdir / "downstream_paper.tex").write_text(ds_table(ds))
    (tdir / "vocabulary.tex").write_text(vocab_table(vc))
    if (d / "withheld_evidence.json").is_file():
        from scripts.withheld_evidence_report import macros as withheld_macros
        (tdir / "withheld_evidence.tex").write_text(withheld_macros(load(d, "withheld_evidence.json")))
    print(f"{len(m)} macros; pending: {PENDING or 'none'}")


if __name__ == "__main__":
    main()
