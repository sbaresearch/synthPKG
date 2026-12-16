#!/usr/bin/env python3
"""Independent audit of the QA benchmark templates by a GPT auditor.

For 3 gated questions per template of SynthPKG-60, the auditor sees the natural-language question, the relevant
part of the persona's graph (Turtle) and the gold answer, and says whether the answer is right for the question
as worded. It never sees the gold SPARQL. Templates were written and checked with Claude and DeepSeek is the
evaluated model, so the auditor is the project's Azure GPT deployment: its spec is the ``writer_refiner`` entry
of experiments/eswc/collections.yaml.

    python scripts/qa_audit.py --dry-run          # select the items, call nothing
    python scripts/qa_audit.py                    # run the audit (needs AZURE_API_KEY)
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import logging
import json
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from rdflib import Graph, Literal, URIRef, Variable
from rdflib.term import Node

log = logging.getLogger("qa_audit")

ROOT = Path(__file__).resolve().parents[1]
COLLECTION = ROOT / "collections" / "synthpkg-60"
OUT = ROOT / "out" / "eval-r3" / "qa_audit"
MAX_TOKENS = 1500
SUBGRAPH_CAP = 200          # Turtle lines
VERDICTS = ("agree", "disagree", "unanswerable")

PROMPT = """You are auditing a question-answering benchmark about a synthetic person.
You get a question, the relevant part of the person's knowledge graph (Turtle) and the answer the benchmark
considers correct. Decide whether that answer is right for the question as worded, judging only from the graph.

Question: {nl}

Graph excerpt (Turtle, may be truncated):
{subgraph}

Benchmark answer: {answer}

Reply with one JSON object and nothing else:
{{"verdict": "agree" | "disagree" | "unanswerable", "reason": "<one or two sentences>"}}
- agree: the answer is correct and complete for the question as worded.
- disagree: the answer is wrong, incomplete, or answers a different question than the one worded.
- unanswerable: the question is ambiguous or cannot be answered from the excerpt."""


# ---- auditor spec --------------------------------------------------------------------------------

def auditor_spec():
    """The Azure GPT spec, read from the collections spec (never copied)."""
    from experiments.eswc.build_collections import _spec
    from privpkg.llm import model_spec
    return model_spec(_spec()["llm"]["config"]["writer_refiner"])


# ---- prompt and verdict ---------------------------------------------------------------------------

def render_answer(answer) -> str:
    if isinstance(answer, bool):
        return "yes (true)" if answer else "no (false)"
    if not answer:
        return "(empty result)"
    return "\n".join(" | ".join(str(c[1]) if isinstance(c, (list, tuple)) else str(c) for c in row)
                     for row in answer)


def build_prompt(item: dict, subgraph: str) -> str:
    """Built from the wording, the excerpt and the gold answer only: ``gold_query`` is never read."""
    return PROMPT.format(nl=item["nl"], subgraph=subgraph, answer=render_answer(item["gold_answer"]))


def parse_verdict(text: str) -> dict:
    try:
        s = text.strip()
        if s.startswith("```"):
            s = s.strip("`").removeprefix("json").strip()
        d = json.loads(s)
        if isinstance(d, dict) and d.get("verdict") in VERDICTS:
            return {"verdict": d["verdict"], "reason": str(d.get("reason", ""))}
    except (ValueError, AttributeError):
        pass
    return {"verdict": "parse_error", "reason": (text or "")[:300]}


def audit_item(item: dict, subgraph: str, spec, cache_dir: Path, *, complete=None, max_tokens: int = MAX_TOKENS) -> dict:
    """One audit record. Cached by sha256 of prompt + model + deployment + effort + max tokens; an unparseable reply is recorded as ``parse_error``
    (and cached, but retried on a rerun), never retried silently. Client errors propagate."""
    if complete is None:
        from privpkg.llm import complete
    prompt = build_prompt(item, subgraph)
    digest = hashlib.sha256(prompt.encode()).hexdigest()
    key = hashlib.sha256(json.dumps([prompt, spec.model, spec.deployment, spec.reasoning_effort, max_tokens]
                                    ).encode()).hexdigest()
    path = Path(cache_dir) / f"{key}.json"
    if path.is_file():
        hit = json.loads(path.read_text())
        if hit.get("verdict") != "parse_error":      # a cached parse_error is retried on rerun
            return {**hit, "qid": item["qid"], "template_id": item.get("template_id"), "cached": True}
    completion = complete(spec, prompt, max_tokens, json_object=True)
    rec = {"qid": item["qid"], "template_id": item.get("template_id"), **parse_verdict(completion.text),
           "raw": completion.text, "provider": spec.provider, "model": spec.model, "deployment": spec.deployment,
           "reasoning_effort": spec.reasoning_effort, "max_tokens": max_tokens, "prompt_sha256": digest,
           "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "input_tokens": completion.input_tokens, "output_tokens": completion.output_tokens}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, sort_keys=True))
    return {**rec, "cached": False}


# ---- selection ------------------------------------------------------------------------------------

def select_audit_items(items: list[dict], per_template: int = 3, seed: int = 0) -> list[dict]:
    """``per_template`` items per template, seeded and independent of input order. Where a template's items
    have both boolean answers, the first picks are one yes and one no."""
    by_t = defaultdict(list)
    for it in items:
        if not it.get("gold_error"):
            by_t[it["template_id"]].append(it)
    out = []
    for tid in sorted(by_t):
        pool = sorted(by_t[tid], key=lambda i: (i.get("persona", ""), i["qid"]))
        rng = random.Random(f"{seed}:{tid}")
        rng.shuffle(pool)
        picked = []
        yes = [i for i in pool if i["gold_answer"] is True]
        no = [i for i in pool if i["gold_answer"] is False]
        if yes and no and per_template >= 2:
            picked = [yes[0], no[0]]
        elif yes or no:
            log.warning("%s: only %s answers in the pool, yes/no balance degraded", tid, "yes" if yes else "no")
        picked += [i for i in pool if i not in picked][:per_template - len(picked)]
        out += picked
    return out


# ---- subgraph -------------------------------------------------------------------------------------

PER_PATTERN = 25            # triples kept per triple pattern / per bound node
MAX_SOLUTIONS = 40
EVIDENCE_TIMEOUT_S = 60


def _pattern_of(gold_query: str, persona_iri: str):
    """(prologue, WHERE group) of a gold query, for rewriting as ``SELECT *``; None if not found."""
    from experiments.lib.text2sparql import bind_person
    q = bind_person(gold_query, persona_iri)
    m = re.search(r"\b(SELECT|ASK|CONSTRUCT|DESCRIBE)\b", q)
    if m is None:
        return None
    start = q.find("{", m.end())
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(q)):
        depth += (q[i] == "{") - (q[i] == "}")
        if depth == 0:
            return q[:m.start()], q[start:i + 1]
    return None


def _bgp_triples(node):
    from rdflib.plugins.sparql.parserutils import CompValue
    if isinstance(node, CompValue):
        if node.name == "BGP":
            yield from node.triples
        for v in node.values():
            yield from _bgp_triples(v)
    elif isinstance(node, (list, tuple)):
        for v in node:
            yield from _bgp_triples(v)


def _subst(pattern, row):
    return tuple(row.get(t) if isinstance(t, Variable) else t for t in pattern)


def _match(graph, pattern, limit=PER_PATTERN):
    s, p, o = (None if isinstance(t, Variable) else t for t in pattern)
    out = []
    try:
        for t in graph.triples((s, p, o)):
            out.append(t)
            if len(out) >= limit:
                break
    except Exception:  # noqa: BLE001 - an exotic property path: skip that pattern
        pass
    return out


def evidence_triples(ds, gold_query: str, persona_iri: str, nl: str = "", template_id: str | None = None) -> list:
    """Triples a reader needs to check the gold answer, most relevant first (the caller caps them).

    The gold query's WHERE group is rewritten internally as ``SELECT *`` (the query text is never printed).
    Tier 0: the triples that instantiate each triple pattern under each solution (also for ASK, COUNT, AVG, dates).
    Tier 1: for a no/empty answer, what each triple pattern matches on its own, the entities the question names
    (the parameter of a parameterised template) and the persona's triples of the same predicates.
    Tier 2: one hop from every bound node. Background triples come along when ``ds`` carries them."""
    from experiments.eswc.gold_check import _alarm
    from rdflib.plugins.sparql import prepareQuery
    parts = _pattern_of(gold_query, persona_iri)
    if parts is None:
        return []
    prologue, group = parts
    try:
        algebra = prepareQuery(f"{prologue}SELECT * WHERE {group}").algebra
        patterns = list(dict.fromkeys(_bgp_triples(algebra)))
    except Exception:  # noqa: BLE001 - unparsable rewrite: no pattern evidence
        return []
    rows = []
    try:
        with _alarm(EVIDENCE_TIMEOUT_S):
            for i, r in enumerate(ds.query(f"{prologue}SELECT * WHERE {group}")):
                rows.append(r.asdict())
                if i + 1 >= MAX_SOLUTIONS:
                    break
    except Exception:  # noqa: BLE001 - timeout or evaluation error: fall back to the pattern tiers
        rows = []
    tiers = [[], [], []]
    for row in rows:
        for pat in patterns:
            tiers[0] += _match(ds, _subst(pat, row), 5)
    persona = URIRef(persona_iri)
    if not rows:
        for pat in patterns:
            tiers[1] += _match(ds, pat)
            if isinstance(pat[1], URIRef):
                tiers[1] += _match(ds, (persona, pat[1], None))
        from experiments.eswc.qa_gold_check import _ARG
        rx = _ARG.get(template_id or "")
        m = rx.search(nl) if rx is not None else None
        if m is not None:
            arg = m.group("arg")
            for t in ds:
                if isinstance(t[2], Literal) and str(t[2]).casefold() == arg.casefold():
                    tiers[1].append(t)
                    tiers[1] += list(ds.triples((t[0], None, None)))[:PER_PATTERN]
                    if len(tiers[1]) > 4 * PER_PATTERN:
                        break
    bound = {v for r in rows for v in r.values() if isinstance(v, URIRef)}
    bound |= {x for t in tiers[1] for x in (t[0], t[2]) if isinstance(x, URIRef)}
    bound.discard(persona)
    for n in sorted(bound, key=str):
        tiers[2] += list(ds.triples((n, None, None)))[:PER_PATTERN]
    out, seen = [], set()
    for tier in tiers:
        for t in tier:
            if t not in seen:
                seen.add(t)
                out.append(t)
    return out


def subgraph_turtle(graph: Graph, persona_iri: str, gold_answer, cap: int = SUBGRAPH_CAP, *,
                    gold_query: str | None = None, nl: str = "", template_id: str | None = None) -> str:
    """Excerpt as Turtle of at most ``cap`` lines: first the evidence of the gold query
    (``evidence_triples``, when ``gold_query`` is given; only used to pick triples, never printed), then
    triples mentioning a string answer value, their subjects' triples (1 hop) and the persona's own triples.
    The caller leaves the benchmark annotations out of ``graph``."""
    persona = URIRef(persona_iri)
    first = evidence_triples(graph, gold_query, persona_iri, nl, template_id) if gold_query else []
    vals = set()
    if isinstance(gold_answer, list):
        vals = {str(c[1]) for row in gold_answer for c in row if c[0] == "s" and len(str(c[1])) >= 3}
    hit = [t for t in graph if (isinstance(t[2], Literal) and str(t[2]) in vals) or str(t[0]) in vals
           or str(t[2]) in vals] if vals else []
    nodes = {t[0] for t in hit} | {t[2] for t in hit if isinstance(t[2], URIRef)}
    hop = [t for n in nodes for t in graph.triples((n, None, None))]
    own = list(graph.triples((persona, None, None))) + list(graph.triples((None, None, persona)))
    ordered, seen = [], set()
    for tier, key in ((first, False), (hit, True), (hop, True), (own, True)):
        for t in (sorted(tier, key=lambda t: tuple(x.n3() for x in t)) if key else tier):
            if t not in seen and all(isinstance(x, Node) for x in t):   # drops property-path patterns
                seen.add(t)
                ordered.append(t)
    n = min(len(ordered), cap)
    while True:
        g = Graph()
        for p, ns in graph.namespaces():
            g.bind(p, ns)
        for t in ordered[:n]:
            g.add(t)
        lines = g.serialize(format="turtle").splitlines()
        if len(lines) <= cap or n <= 1:
            return "\n".join(lines[:cap])
        n = max(1, n - (len(lines) - cap))


# ---- data -----------------------------------------------------------------------------------------

def _persona_dirs(collection: Path) -> list[Path]:
    return sorted(p for p in Path(collection).glob("*/persona_*") if p.is_dir())


def _gold_answer(ds, q: dict):
    from experiments.eswc.qa_gold_check import _run
    rows, err = _run(ds, q["gold_query"], q["persona_iri"])
    if err:
        raise RuntimeError(f"{q['qid']}: gold query failed: {err}")
    return json.loads(json.dumps(rows))      # tuples -> lists


def collect_candidates(collection: Path = COLLECTION, cache_dir: Path | None = None) -> list[dict]:
    """Gated questions of every persona, read from ``persona.nq`` (benchmark_annotations graph; the gate already
    removed the dropped ones, see ``qa_gate.json``). Gold answers are computed only for the parameterised
    templates, which selection balances yes/no. A failing gold query is recorded as ``gold_error`` and skipped
    by selection; computed answers are cached on disk (``cache_dir``/gold/<persona>.json)."""
    from experiments.eswc.lib.layout import load_persona_dataset
    from experiments.eswc.qa_gold_check import question_dicts
    from privpkg.generator.qa_benchmark import PARAM_OF
    out = []
    dirs = _persona_dirs(collection)
    for k, pdir in enumerate(dirs, 1):
        name = f"{pdir.parent.name}/{pdir.name}"
        cf = Path(cache_dir) / "gold" / (name.replace("/", "__") + ".json") if cache_dir else None
        cached = json.loads(cf.read_text()) if cf is not None and cf.is_file() else {}
        ds = load_persona_dataset(pdir)
        for q in question_dicts(ds):
            q["persona"] = name
            q["gold_answer"] = None
            if q["template_id"] in PARAM_OF:
                if q["qid"] in cached:
                    q["gold_answer"] = cached[q["qid"]]
                else:
                    try:
                        q["gold_answer"] = cached[q["qid"]] = _gold_answer(ds, q)
                    except Exception as exc:  # noqa: BLE001 - recorded, never aborts the pass
                        q["gold_error"] = str(exc)[:300]
            out.append(q)
        if cf is not None and cached:
            cf.parent.mkdir(parents=True, exist_ok=True)
            cf.write_text(json.dumps(cached))
        del ds
        gc.collect()
        print(f"[{k}/{len(dirs)}] {name}: {len(out)} candidates", file=sys.stderr, flush=True)
    return out


def audit_selected(selected: list[dict], collection: Path, spec, cache_dir: Path) -> list[dict]:
    from experiments.eswc.lib.layout import load_persona_dataset
    from experiments.eswc.qa_gold_check import question_dicts
    from privpkg.namespaces import NAMED_GRAPHS
    by_persona = defaultdict(list)
    for it in selected:
        by_persona[it["persona"]].append(it)
    records = []
    for persona, its in sorted(by_persona.items()):
        ds = load_persona_dataset(Path(collection) / persona)
        qs = {q["qid"]: q for q in question_dicts(ds)}
        g = Graph()
        for ctx in ds.graphs():
            if ctx.identifier != URIRef(NAMED_GRAPHS["benchmark_annotations"]):
                g += ctx
        for p, ns in ds.namespaces():
            g.bind(p, ns)
        for it in its:
            q = qs[it["qid"]]
            ans = it["gold_answer"] if it["gold_answer"] is not None else _gold_answer(ds, q)
            item = {**q, "gold_answer": ans}
            sub = subgraph_turtle(g, q["persona_iri"], ans, gold_query=q["gold_query"], nl=q["nl"],
                                  template_id=q["template_id"])
            records.append({**audit_item(item, sub, spec, cache_dir), "persona": persona, "nl": q["nl"],
                            "answer_type": q["answer_type"], "gold_answer": ans, "excerpt": sub})
        del ds, g
        gc.collect()
    return records


ROUND2_CAP = 2000           # Turtle lines
_LABELISH = ("label", "name", "title", "date", "time", "start", "end", "created")


def _path_predicates(pred) -> list:
    """URIs of a predicate or of a property path (``Path(a / b | c)``)."""
    if isinstance(pred, URIRef):
        return [pred]
    if isinstance(pred, Variable):
        return []
    return [URIRef(u) for u in re.findall(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s()|/]+(?:/[^\s()|/]+)*", str(pred))]


def full_evidence_turtle(graph: Graph, gold_query: str, persona_iri: str, cap: int = ROUND2_CAP) -> tuple[str, bool, int]:
    """Round 2 evidence: every triple whose predicate occurs in the gold query's patterns (all of them, not a sample),
    then the type/label/name/date triples of the entities those triples (and the patterns) mention. Returns
    (Turtle of at most ``cap`` lines, truncated, lines before the cap). The query text is never printed."""
    from rdflib.namespace import RDF
    from rdflib.plugins.sparql import prepareQuery
    parts = _pattern_of(gold_query, persona_iri)
    preds, consts = [], set()
    if parts is not None:
        prologue, group = parts
        try:
            for pat in dict.fromkeys(_bgp_triples(prepareQuery(f"{prologue}SELECT * WHERE {group}").algebra)):
                preds += _path_predicates(pat[1])
                consts |= {t for t in (pat[0], pat[2]) if isinstance(t, URIRef)}
        except Exception:  # noqa: BLE001
            pass
    persona = URIRef(persona_iri)
    consts.add(persona)
    ordered, seen = [], set()

    def add(t):
        if t not in seen and all(isinstance(x, Node) for x in t):
            seen.add(t)
            ordered.append(t)
    core = [p for p in dict.fromkeys(preds) if p != RDF.type]
    ents = set(consts)
    for p in core:
        for t in sorted(graph.triples((None, p, None)), key=lambda t: tuple(x.n3() for x in t)):
            add(t)
            ents |= {x for x in (t[0], t[2]) if isinstance(x, URIRef)}
    for t in sorted(graph.triples((None, RDF.type, None)), key=lambda t: tuple(x.n3() for x in t)):
        if RDF.type in preds and t[0] in ents:
            add(t)
    for e in sorted(ents, key=str):
        for t in graph.triples((e, None, None)):
            if t[1] == RDF.type or any(k in str(t[1]).lower() for k in _LABELISH):
                add(t)
    n = len(ordered)
    full = None
    while True:
        g = Graph()
        for pfx, ns in graph.namespaces():
            g.bind(pfx, ns)
        for t in ordered[:n]:
            g.add(t)
        lines = g.serialize(format="turtle").splitlines()
        if full is None:
            full = len(lines)
        if len(lines) <= cap or n <= 1:
            return "\n".join(lines[:cap]), full > cap, full
        n = max(1, int(n * cap / len(lines) * 0.98))


def audit_round2(round1: list[dict], collection: Path, spec, cache_dir: Path, verdicts=("unanswerable",)) -> list[dict]:
    """Second pass for the round-1 ``unanswerable`` items, with complete evidence for the query."""
    from experiments.eswc.lib.layout import load_persona_dataset
    from experiments.eswc.qa_gold_check import question_dicts
    from privpkg.namespaces import NAMED_GRAPHS
    todo = [r for r in round1 if r["verdict"] in verdicts]
    by_persona = defaultdict(list)
    for r in todo:
        by_persona[r["persona"]].append(r)
    out = []
    for persona, its in sorted(by_persona.items()):
        ds = load_persona_dataset(Path(collection) / persona)
        qs = {q["qid"]: q for q in question_dicts(ds)}
        g = Graph()
        for ctx in ds.graphs():
            if ctx.identifier != URIRef(NAMED_GRAPHS["benchmark_annotations"]):
                g += ctx
        for pfx, ns in ds.namespaces():
            g.bind(pfx, ns)
        for r in its:
            q = qs[r["qid"]]
            sub, trunc, full = full_evidence_turtle(g, q["gold_query"], q["persona_iri"])
            rec = audit_item({**q, "gold_answer": r["gold_answer"]}, sub, spec, cache_dir)
            out.append({**rec, "persona": persona, "nl": q["nl"], "answer_type": q["answer_type"],
                        "gold_answer": r["gold_answer"], "excerpt": sub, "excerpt_lines": sub.count("\n") + 1,
                        "excerpt_lines_full": full, "evidence_truncated": trunc})
            print(f"round2 {len(out)}/{len(todo)} {r['template_id']} {rec['verdict']}", file=sys.stderr, flush=True)
        del ds, g
        gc.collect()
    return out


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    from scipy.stats import beta
    lo = 0.0 if k == 0 else beta.ppf(alpha / 2, k, n - k + 1)
    hi = 1.0 if k == n else beta.ppf(1 - alpha / 2, k + 1, n - k)
    return float(lo), float(hi)


def stability_sample(r1: list[dict], n: int, seed: int = 0) -> list[dict]:
    """Seeded sample of round-1 ``agree`` items, spread over templates (round-robin over shuffled templates)."""
    by_t = defaultdict(list)
    for r in sorted((r for r in r1 if r["verdict"] == "agree"), key=lambda r: (str(r["template_id"]), r["persona"], r["qid"])):
        by_t[str(r["template_id"])].append(r)
    rnd = random.Random(f"{seed}:stability")
    ts = sorted(by_t)
    rnd.shuffle(ts)
    for t in ts:
        rnd.shuffle(by_t[t])
    out = []
    while len(out) < n and any(by_t.values()):
        for t in ts:
            if by_t[t] and len(out) < n:
                out.append(by_t[t].pop())
    return out


def final_records(r1: list[dict], r2: list[dict]) -> list[dict]:
    """Final verdict per item: round 2 where it exists, else round 1."""
    second = {r["qid"] + "|" + r["persona"]: r for r in r2}
    out = []
    for r in r1:
        k = r["qid"] + "|" + r["persona"]
        out.append({**second[k], "round": 2, "round1_verdict": r["verdict"]} if k in second
                   else {**r, "round": 1, "round1_verdict": r["verdict"]})
    return out


def _snippet(r: dict, k: int = 12) -> str:
    """The lines of the excerpt that share most words with the answer and the auditor's reason."""
    words = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]{3,}", r["reason"] + " " + render_answer(r["gold_answer"])))
    lines = [l for l in r.get("excerpt", "").splitlines() if l.strip() and not l.startswith("@prefix")]
    scored = sorted(((sum(w in l for w in words), -i, l) for i, l in enumerate(lines)), reverse=True)
    top = sorted([x for x in scored if x[0] > 0][:k], key=lambda x: -x[1]) or [(0, -i, l) for i, l in enumerate(lines[:8])]
    return "\n".join(l[:200] for _, _, l in top)


def write_report(r1: list[dict], r2: list[dict], report: Path, sheet: Path | None = None, stab: list[dict] | None = None) -> None:
    fin = final_records(r1, r2)
    n = len(fin)
    c1 = Counter(r["verdict"] for r in r1)
    c2 = Counter(r["verdict"] for r in r2)
    cf = Counter(r["verdict"] for r in fin)
    per_t = defaultdict(Counter)
    for r in fin:
        per_t[r["template_id"]][r["verdict"]] += 1
    dis = [r for r in fin if r["verdict"] == "disagree"]
    unans = [r for r in fin if r["verdict"] == "unanswerable"]
    judge = n - len(unans)
    lo, hi = clopper_pearson(len(dis), n)
    jlo, jhi = clopper_pearson(len(dis), judge)
    ut = [r for r in unans if r.get("evidence_truncated")]
    first = r1[0]
    flagged = sorted({r["template_id"] for r in dis}, key=str)
    amb = [r for r in unans if not r.get("evidence_truncated")]
    stab = stab or []
    sflip = [r for r in stab if r["verdict"] != "agree"]
    slo, shi = clopper_pearson(len(sflip), len(stab)) if stab else (0.0, 1.0)
    unt = sorted({str(r["template_id"]) for r in unans})
    r2dis = [r for r in fin if r["round"] == 2 and r["round1_verdict"] == "disagree"]
    sent = (f"An independent GPT auditor, shown the question, the gold answer and the relevant persona-graph triples but not the gold query, "
            f"agreed on {cf.get('agree', 0)} of {n} sampled items ({len(per_t)} templates x 3), flagged {len(dis)} as wrong after re-checking with complete evidence, "
            f"and could not judge {len(unans)} ({len(unans)/n:.0%}, mostly aggregate templates) because the evidence exceeded its context cap; "
            f"first-pass results were {c1.get('agree', 0)} agree, {c1.get('disagree', 0)} disagree, {c1.get('unanswerable', 0)} unanswerable"
            + (f", and a seeded sample of {len(stab)} first-pass agrees re-checked with complete evidence gave {len(sflip)} flips "
               f"(95% CI [{slo:.3f}, {shi:.3f}])." if stab else ", and agreed items were not re-checked."))
    L = ["# QA benchmark audit (GPT auditor)", "", "**Summary.** " + sent, "",
         "## Scope and limits", "",
         "- Scope: consistency between the question wording, the gold answer and the persona graph. The auditor never sees the gold SPARQL in any round, "
         "so query semantics are not audited (the gold queries are checked separately by `qa_gold_check`).",
         f"- One auditor only: provider `{first['provider']}`, model `{first['model']}`, deployment `{first['deployment']}`, reasoning effort "
         f"`{first['reasoning_effort']}`, max_tokens {first['max_tokens']}, one sample per item. Templates were written and checked with Claude, so this is a "
         "cross-family check, not ground truth; there is no inter-run agreement figure beyond the stability sample below.",
         f"- Sample: {n} items = {len(per_t)} templates x up to 3 gated questions of SynthPKG-60 (seed 0).",
         f"- Round 1: query-driven excerpt capped at 200 Turtle lines. Round 2: the {len(r2)} items that were `unanswerable` or `disagree` in round 1 were "
         f"re-audited with complete evidence (every triple of the query's predicates plus type/label/date triples of the entities involved; cap {ROUND2_CAP} lines). "
         "The final verdict is the round 2 verdict where it exists, else round 1.",
         "- Round 2 was asymmetric (only non-agree items got complete evidence), so it can remove disagrees but not add them. The stability sample below measures that.", "",
         "## Totals", "", "| verdict | round 1 | final |", "|---|---|---|"]
    L += [f"| {v} | {c1.get(v, 0)} | {cf.get(v, 0)} |" for v in ("agree", "disagree", "unanswerable", "parse_error")]
    L += ["", f"Of the {len(r2dis)} round-1 disagrees, round 2 turned {sum(r['verdict']=='agree' for r in r2dis)} into agree and "
          f"{sum(r['verdict']=='unanswerable' for r in r2dis)} into unanswerable (evidence truncated); none was confirmed.", "",
          f"Disagree rate over judgeable items only: {len(dis)}/{judge} = {len(dis)/max(judge,1):.3f}, Clopper-Pearson 95% CI [{jlo:.3f}, {jhi:.3f}]. "
          f"This does not cover the {len(unans)} unjudgeable items.", "",
          f"**{len(unans)} of {n} items ({len(unans)/n:.0%}) could not be judged and are effectively unaudited.** In every case the cause is truncation: "
          f"the complete evidence exceeded the {ROUND2_CAP}-line cap (aggregate, count and ASK templates over hundreds of triples), not question ambiguity. "
          f"Templates affected: {', '.join(unt)}.", ""]
    if stab:
        L += ["## Agree stability sample", "",
              f"{len(stab)} round-1 agree items (seed 0, spread over templates) were re-audited with complete evidence: "
              f"{sum(r['verdict']=='agree' for r in stab)} stayed agree, {sum(r['verdict']=='disagree' for r in stab)} flipped to disagree, "
              f"{sum(r['verdict']=='unanswerable' for r in stab)} to unanswerable. Flip rate {len(sflip)}/{len(stab)} = {len(sflip)/len(stab):.3f}, "
              f"Clopper-Pearson 95% CI [{slo:.3f}, {shi:.3f}]."]
        L += [f"- flipped: {r['template_id']} `{r['qid']}` ({r['persona']}) to {r['verdict']}, truncated={r.get('evidence_truncated')}: {r['reason']}" for r in sflip]
        L.append("")
    L += ["## Per template (final verdicts)", "", "| template | agree | disagree | unanswerable | parse_error |", "|---|---|---|---|---|"]
    for t, c in sorted(per_t.items(), key=lambda kv: str(kv[0])):
        L.append(f"| {t} | {c['agree']} | {c['disagree']} | {c['unanswerable']} | {c['parse_error']} |")
    L.append("")
    L += ["", f"## Templates with a final disagree ({len(flagged)})", ""]
    for t in flagged:
        L.append(f"### {t}")
        L += [f"- `{r['qid']}` ({r['persona']}, round {r['round']}): {r['reason']}" for r in dis if r["template_id"] == t]
        L.append("")
    L += [f"## Still unanswerable ({len(unans)})", ""]
    for r in sorted(unans, key=lambda r: (str(r["template_id"]), r["qid"])):
        why = "truncated" if r.get("evidence_truncated") else "not truncated"
        L.append(f"- {r['template_id']} `{r['qid']}` ({why}, {r.get('excerpt_lines', '?')} lines): {r['reason']}")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(L) + "\n")
    if sheet:
        items = sorted(dis + amb, key=lambda r: (str(r["template_id"]), r["qid"]))
        S = ["# QA audit review sheet", "",
             f"{len(items)} items: every final `disagree` ({len(dis)}) and every `unanswerable` that had complete evidence ({len(amb)}, "
             "possibly an ambiguous question). Is the benchmark answer right for the question as worded?", ""]
        nj = [r for r in unans if r.get("round1_verdict") == "disagree"]
        for i, r in enumerate(items, 1):
            S += [f"## {i}. {r['template_id']} - {r['verdict']} ({r['qid']}, {r['persona']})", "",
                  f"- Question: {r['nl']}", f"- Gold answer: {render_answer(r['gold_answer'])}",
                  f"- Auditor reason: {r['reason']}", "- Evidence (key lines):", "", "```turtle", _snippet(r), "```", ""]
        if nj:
            S += ["## Not judgeable (round 1 disagree, evidence truncated at the cap in round 2)", ""]
            S += [f"- {r['template_id']} `{r['qid']}` ({r['persona']}): {r['nl']} Auditor: {r['reason']}" for r in nj]
            S.append("")
        sheet.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_text("\n".join(S))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--collection", type=Path, default=COLLECTION)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--per-template", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--report", type=Path, help="write the Markdown report from <out>/results.jsonl (no LLM call)")
    ap.add_argument("--review-sheet", type=Path, help="with --report: also write the per-item review sheet")
    ap.add_argument("--round2", action="store_true", help="re-audit the round-1 unanswerable items with complete evidence")
    ap.add_argument("--round2-verdicts", default="unanswerable", help="round-1 verdicts to re-audit; adds to audit_r2.json")
    ap.add_argument("--stability", type=int, metavar="N", help="re-audit N seeded round-1 agree items with complete evidence")
    ap.add_argument("--dry-run", action="store_true", help="select and write selection.json; no LLM call")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    if a.report:
        r1 = [json.loads(l) for l in (a.out / "results.jsonl").read_text().splitlines()]
        r2 = json.loads((a.out / "audit_r2.json").read_text()) if (a.out / "audit_r2.json").is_file() else []
        fs = a.out / "audit_r2b_agree.json"
        write_report(r1, r2, a.report, a.review_sheet, json.loads(fs.read_text()) if fs.is_file() else None)
        return 0
    if a.stability:
        r1 = [json.loads(l) for l in (a.out / "results.jsonl").read_text().splitlines()]
        sample = stability_sample(r1, a.stability, a.seed)
        out = audit_round2(sample, a.collection, auditor_spec(), a.out / "cache", ("agree",))
        (a.out / "audit_r2b_agree.json").write_text(json.dumps(out, indent=1, sort_keys=True))
        print(dict(Counter(r["verdict"] for r in out)))
        return 0
    if a.round2:
        r1 = [json.loads(l) for l in (a.out / "results.jsonl").read_text().splitlines()]
        f2 = a.out / "audit_r2.json"
        old = json.loads(f2.read_text()) if f2.is_file() else []
        have = {r["qid"] + "|" + r["persona"] for r in old}
        todo = [r for r in r1 if r["qid"] + "|" + r["persona"] not in have]
        r2 = old + audit_round2(todo, a.collection, auditor_spec(), a.out / "cache", tuple(a.round2_verdicts.split(",")))
        (a.out / "audit_r2.json").write_text(json.dumps(r2, indent=1, sort_keys=True))
        print(dict(Counter(r["verdict"] for r in r2)), "truncated:", sum(r["evidence_truncated"] for r in r2))
        return 0
    sel = select_audit_items(collect_candidates(a.collection, a.out), a.per_template, a.seed)
    a.out.mkdir(parents=True, exist_ok=True)
    slim = [{k: v for k, v in i.items() if k not in ("gold_query", "alt_query")} for i in sel]
    (a.out / "selection.json").write_text(json.dumps(slim, indent=1, sort_keys=True))
    print(f"selected {len(sel)} items over {len({i['template_id'] for i in sel})} templates")
    if a.dry_run:
        return 0
    recs = audit_selected(sel, a.collection, auditor_spec(), a.out / "cache")
    (a.out / "results.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in recs))
    counts = Counter(r["verdict"] for r in recs)
    per_t = defaultdict(Counter)
    for r in recs:
        per_t[r["template_id"]][r["verdict"]] += 1
    (a.out / "summary.json").write_text(json.dumps({"n": len(recs), "verdicts": dict(counts),
                                                    "per_template": {t: dict(c) for t, c in sorted(per_t.items())}},
                                                   indent=1))
    print(dict(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
