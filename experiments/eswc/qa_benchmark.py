"""E-QA: text-to-SPARQL question answering over a PKG under three information conditions and three
observation-removal rates, plus the timeline QA (TQA) comparison.

Conditions (what the answering model is shown besides the question, the person IRI and the PREFIX list):
  none               nothing else
  schema             + schema_summary of the observed graph (classes/properties in use, domain/range, labels)
  schema+background  + the background KG, loaded into the query graph, and its terms in the summary
For "none" and "schema" the background graph is NOT loaded: questions that need it are expected to fail there.
Gold = the stored canonical SPARQL executed on the FULL rate-0 dataset (private truth + observed + background).
The answerer queries the (reduced) observed graph of the rate; it is scored against the full-graph gold.

CLI: .venv/bin/python -m experiments.eswc.qa_benchmark --benchmark <DIR>/core/benchmark --personas all --out <json> --table <tex>
     .venv/bin/python -m experiments.eswc.qa_benchmark --personas <variant dir>... --out <json> --exclude none
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import re
import tempfile
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from rdflib import RDF, Graph, URIRef
from rdflib.plugins.sparql import prepareQuery

from experiments.eswc import er_resolvers as R
from experiments.eswc.lib import tqa_answer as tqa_score
from experiments.eswc.lib.bootstrap import ci_list
from experiments.eswc.lib.llm import LLMClient
from experiments.eswc.lib.prices import load_prices, usd
from experiments.eswc.lib.tqa_answer import answer_persona
from experiments.eswc.lib.tqa_questions import TqaPersona, generate_questions
from experiments.eswc.qa_gold_check import question_dicts, filter_agreeing
from experiments.eswc.er_benchmark import load_excluded, persona_key_of
from experiments.eswc.lib.layout import collection_dir
from experiments.eswc.release import COLLECTIONS, REPO
from experiments.eswc.schema_summary import PREFIXES, schema_summary
from experiments.eswc.lib.layout import load_persona_dataset
from experiments.eswc.variants import (LLMP_PERSONA, PERSONA_SETS, RATES, _stable_hash, incomplete_dir,
                                       select_persona_dirs)
from experiments.lib.qa import answer_f1, execute, extract_qa, is_empty_answer
from experiments.lib.text2sparql import _extract_sparql, bind_person
from privpkg.generator.narrative import _log_usage
from privpkg.env import load_env
from privpkg.llm import CompletionError, complete, model_spec
from privpkg.generator.qa_benchmark import PARAM_OF, template_family, template_id
from privpkg.namespaces import NAMED_GRAPHS

Condition = Literal["none", "schema", "schema+background"]
CONDITIONS = ("none", "schema", "schema+background")
FEWSHOT_CONDITIONS = ("schema+fewshot", "schema+background+fewshot")   # base condition = name without "+fewshot"
FEWSHOT_SUFFIX = "+fewshot"
K_SHOT = 3
QA_COLLECTION = "synthpkg-60"
MAX_TOKENS = 4096
ONTOLOGY_FILES = ("ontology/synthpkg.ttl", "ontology/external/llmp/llmp-ontology.ttl",
                  "ontology/external/bio-rel-terms.ttl", "ontology/external/fhir-r5-terms.ttl")
TQA_RATES = (0.0, 0.5)
GOLD_TIMEOUT_S = 120      # canonical cross-domain queries take ~20 s in rdflib on a full persona
GEN_TIMEOUT_S = 30        # generated queries
VERIFY_GOLD = True        # keep only questions whose stored gold and independent alt query agree (qa_gold_check)
TQA_CFG = {"per_category": 5, "abstention": 2, "max_lines": 400, "max_tokens_answer": 4096}  # TimelineQA budget


@dataclass
class QAResult:
    qid: str
    domain: str
    cross_domain: bool
    em: bool
    f1: float
    parse_failure: bool
    abstained: bool
    affected: bool = False      # evidence.answer/support intersects the records removed at this rate
    gold_empty: bool = False
    transport_error: bool = False  # the LLM call failed (network/HTTP/timeout) after all attempts; not a parse failure
    exec_failure: bool = False  # parsed but failed or timed out when executed
    oracle_f1: float = 0.0      # canonical query on the answerer's graph: the ceiling for this condition and rate
    answerable_by_condition: bool = False  # canonical query on the rate-0 observed graph (+background if the condition loads it) reproduces gold
    template_id: str = ""
    answer_type: str = ""
    gold: object = None         # normalized gold: a bool (ASK) or the sorted result rows (list of lists of str)


@dataclass
class Usage:
    calls: int = 0
    cache_hits: int = 0
    llm_errors: int = 0
    tokens_in: int = 0
    tokens_out: int = 0


def rate_tag(rate: float) -> str:
    return f"r{round(rate * 100):03d}"


# ---------- LLM with disk cache ----------
_LOCK = threading.Lock()       # Usage counters are shared by the worker threads


def _cache_file(cache_dir: Path, spec, prompt: str, max_tokens: int) -> Path:
    key = json.dumps([spec.identity(), prompt, max_tokens], sort_keys=True)
    return cache_dir / f"{hashlib.sha256(key.encode()).hexdigest()}.json"


RETRY_ATTEMPTS = 3
RETRY_BACKOFF_S = 2.0


def generate(spec, prompt: str, usage: Usage, cache_dir: Path | None) -> tuple[str | None, bool]:
    """(model text or None, transport_error). Cached by (model spec, prompt hash); transient transport errors are
    retried (bounded), a residual one is counted in ``usage.llm_errors`` and flagged."""
    path = _cache_file(cache_dir, spec, prompt, MAX_TOKENS) if cache_dir else None
    if path is not None and path.exists():
        d = json.loads(path.read_text())
        with _LOCK:
            usage.cache_hits += 1
        return d["text"], False
    comp, text, transport = None, None, False
    for attempt in range(RETRY_ATTEMPTS):
        comp, text, transport = None, None, False
        try:
            comp = complete(spec, prompt, MAX_TOKENS)
            text = comp.text
        except CompletionError as exc:
            comp = exc.completion
        except ValueError:
            raise                                    # missing credential / bad spec: fail fast
        except Exception:                            # noqa: BLE001 - transport/HTTP/timeout
            transport = True
        if not transport:
            break
        if attempt + 1 < RETRY_ATTEMPTS:
            time.sleep(RETRY_BACKOFF_S * 2 ** attempt)
    with _LOCK:
        usage.calls += 1
        usage.llm_errors += transport
        if comp is not None:
            usage.tokens_in += comp.input_tokens or 0
            usage.tokens_out += comp.output_tokens or 0
    if comp is not None:
        _log_usage(spec.provider, spec.model, "qa_sparql", comp.input_tokens, comp.output_tokens, False)
    if text is not None and path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as fh:
            json.dump({"text": text, "tokens_in": comp.input_tokens, "tokens_out": comp.output_tokens}, fh)
        os.replace(tmp, path)
    return text, transport


# ---------- data ----------
@functools.cache
def _ontologies() -> Graph:
    g = Graph()
    for f in ONTOLOGY_FILES:
        g.parse(str(REPO / f), format="turtle")
    return g


@functools.lru_cache(maxsize=4)
def _gold(source_dir: Path):
    """(persona IRI, questions, {qid: gold answer}) from the full persona dataset with background.
    Only questions whose gold query is confirmed by an independent alt query are kept (``VERIFY_GOLD``)."""
    ds = load_persona_dataset(source_dir)
    persona = next(iter(ds.subjects(RDF.type, LLMP_PERSONA)))
    qs = sorted(extract_qa(ds.graph(NAMED_GRAPHS["benchmark_annotations"])), key=lambda q: q["qid"])
    if VERIFY_GOLD:
        kept, _ = filter_agreeing(question_dicts(ds), ds)
        keep = {q["qid"] for q in kept}
        qs = [q for q in qs if q["qid"] in keep]
    gold = {}
    for q in qs:
        ans, ok = execute(q["sparql"], ds, GOLD_TIMEOUT_S)
        if not ok:
            raise ValueError(f"gold query failed: {source_dir} {q['qid']}")
        gold[q["qid"]] = ans
    return str(persona), qs, gold


@functools.lru_cache(maxsize=4)
def _background_required(source_dir: Path) -> dict:
    """Which stored queries depend on the background KG: those whose answer on the full dataset WITHOUT the
    background graph differs from the gold (computed with it), and those naming graph:background_kg."""
    _, questions, gold = _gold(source_dir)
    ds = load_persona_dataset(source_dir, background=False)
    differs = [q["qid"] for q in questions if execute(q["sparql"], ds, GOLD_TIMEOUT_S)[0] != gold[q["qid"]]]
    named = [q["qid"] for q in questions if "background_kg" in q["sparql"]]
    return {"n_questions": len(questions), "answer_differs_without_background": differs, "names_background_graph": named}


def _variant(persona_dir: Path, rate: float, name: str) -> Path:
    """File of the incomplete-observation variant of a ``<bench>/qa/<group>/<persona>`` dir."""
    persona_dir = Path(persona_dir)
    return incomplete_dir(persona_dir.parents[2], rate, persona_key_of(persona_dir)) / name


@functools.lru_cache(maxsize=8)
def _graph(var_dir: Path, rate: float, background: Path | None) -> Graph:
    g = Graph()
    g.parse(str(_variant(var_dir, rate, "observed_pkg.ttl")), format="turtle")
    if background is not None:
        g.parse(str(background), format="turtle")
    return g


def _removed(var_dir: Path, rate: float) -> set[str]:
    f = _variant(var_dir, rate, "removed.json")
    return set(json.loads(f.read_text())) if rate > 0 and f.is_file() else set()


def source_of(var_dir: Path, collections: Path = COLLECTIONS) -> Path:
    """Source persona dir (in the QA collection) of a ``<bench>/qa/<group>/<persona>`` dir."""
    return collection_dir(collections, QA_COLLECTION) / persona_key_of(var_dir)


# ---------- prompt ----------
def _prefix_list() -> str:
    return "\n".join(f"  {p}: <{ns}>" for p, ns in PREFIXES.items())


def _strip_prefixes(query: str) -> str:
    return re.sub(r"(?im)^[ \t]*PREFIX\s[^\n]*\n?", "", query).strip()


def _examples_block(examples: list[dict]) -> str:
    shots = "\n\n".join(f"Question: {e['nl']}\n```sparql\n{_strip_prefixes(e['sparql'])}\n```" for e in examples)
    return "Examples (questions about other persons, each with a correct SPARQL query):\n\n" + shots


def build_prompt(condition: str, persona_iri: str, question: str, summary: str | None,
                 examples: list[dict] | None = None) -> str:
    """Zero-shot prompts (``examples`` None) are byte-identical to the original ones: the LLM cache is keyed by them."""
    parts = [f"You are given an RDF personal knowledge graph. Prefixes:\n{_prefix_list()}",
             f"The person of interest is the IRI <{persona_iri}>."]
    if summary is not None:
        parts.append("Schema of the graph (the classes and properties in use, with labels, domain and range):\n"
                     + summary)
    parts.append("Write a single SPARQL query that answers the question. Use the prefixes above and the IRI "
                 "of the person. Return ONLY the SPARQL query inside a ```sparql code block, no explanation.")
    if examples:
        parts.append(_examples_block(examples))
    parts.append(f"Question: {question}")
    return "\n\n".join(parts)


# ---------- few-shot examples ----------
def fewshot_pool(benchmark_qa_dir: Path, keys: list[str], forbidden=()) -> list[dict]:
    """Gold (question, SPARQL) pairs of the given personas: <dir>/<key>/qa_questions.json. Raises if a key is in
    ``forbidden`` (the test split): the examples must never come from the evaluated personas."""
    clash = sorted(set(keys) & set(forbidden))
    if clash:
        raise ValueError(f"few-shot pool personas in the forbidden (test) split: {clash}")
    pool = []
    for key in keys:
        for q in json.loads((Path(benchmark_qa_dir) / key / "qa_questions.json").read_text()):
            pool.append({"persona": key, "qid": q["qid"], "template_id": q["template_id"], "nl": q["nl"],
                         "sparql": q["gold_query"]})
    return pool


def dev_fewshot_pool(collections: Path, benchmark_qa_dir: Path) -> list[dict]:
    """The few-shot pool: dev-split personas only; raises if any of them is also in the test split."""
    key = lambda which: [persona_key_of(d) for d in select_persona_dirs(collections, QA_COLLECTION, which)]  # noqa: E731
    return fewshot_pool(benchmark_qa_dir, key("dev"), forbidden=key("test"))


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def select_examples(question: dict, persona_key: str, pool: list[dict], k: int = K_SHOT) -> list[dict]:
    """Few-shot selection rule (retrieval-based, no randomness).

    The pool is ``dev_fewshot_pool``: the gold (question, SPARQL) pairs of the dev-split personas only, never the
    test split (checked there). From it, take the k entries whose NL question is most similar to ``question`` by word
    overlap (Jaccard of the sets of lower-cased word tokens), at most one per template family, and none from the
    question's own template family (a parameterised template and the base it replaces are one family) or its own
    persona. So an example never shows the question's own template, but a sibling family with similar wording (and
    possibly a similar query) can be chosen. Ties are broken by (family, persona, qid)."""
    own = template_family(question.get("template_id") or template_id(question["qid"], question["domain"], question["nl"]))
    qt = _tokens(question["nl"])

    def score(e: dict) -> float:
        et = _tokens(e["nl"])
        return len(qt & et) / len(qt | et) if qt | et else 0.0
    cands = sorted(((-score(e), template_family(e["template_id"]), e["persona"], e["qid"], e) for e in pool
                    if e["persona"] != persona_key and template_family(e["template_id"]) != own),
                   key=lambda t: t[:4])
    out, seen = [], set()
    for _, fam, _, _, e in cands:
        if fam not in seen:
            seen.add(fam)
            out.append(e)
            if len(out) == k:
                break
    return out


def _finish(sparql: str, persona_iri: str) -> str:
    bound = bind_person(sparql, persona_iri)
    have = set(re.findall(r"(?im)^\s*PREFIX\s+([\w-]*):", bound))
    return "".join(f"PREFIX {p}: <{ns}>\n" for p, ns in PREFIXES.items() if p not in have) + bound


# ---------- QA arm ----------
def run_condition(persona_dir: Path, condition: str, rate: float, model_spec_, *, source_dir: Path | None = None,
                  usage: Usage | None = None, cache_dir: Path | None = None,
                  collections: Path = COLLECTIONS, workers: int = 1, fewshot_pool: list[dict] | None = None) -> list[QAResult]:
    """Answer every benchmark question of one persona under ``condition`` at removal ``rate``. A few-shot
    condition (``FEWSHOT_CONDITIONS``) shows ``K_SHOT`` gold examples of other personas and needs ``fewshot_pool``."""
    if condition not in CONDITIONS + FEWSHOT_CONDITIONS:
        raise ValueError(f"unknown condition {condition!r}")
    fewshot = condition in FEWSHOT_CONDITIONS
    if fewshot and fewshot_pool is None:
        raise ValueError(f"condition {condition!r} needs a few-shot pool (dev-split examples)")
    base = condition.removesuffix(FEWSHOT_SUFFIX)
    persona_dir = Path(persona_dir)
    src = Path(source_dir) if source_dir else source_of(persona_dir, collections)
    usage = usage if usage is not None else Usage()
    persona_iri, questions, gold = _gold(src)
    bg = src.parent / "background_kg.ttl" if base == "schema+background" else None
    graph = _graph(persona_dir, rate, bg)
    summary = None if base == "none" else _summary(persona_dir, rate, bg, graph)
    oracle = _oracle(persona_dir, rate, bg, src)
    oracle0 = oracle if rate == 0 else _oracle(persona_dir, 0.0, bg, src)
    removed = _removed(persona_dir, rate)
    evidence = json.loads((persona_dir / "evidence.json").read_text())
    pkey = persona_key_of(persona_dir)
    tids = {q["qid"]: template_id(q["qid"], q["domain"], q["nl"]) for q in questions}
    shots = {q["qid"]: select_examples({**q, "template_id": tids[q["qid"]]}, pkey, fewshot_pool) if fewshot else None
             for q in questions}
    prompts = [build_prompt(condition, persona_iri, q["nl"], summary, shots[q["qid"]]) for q in questions]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:        # LLM calls only; SPARQL runs below, in the main thread
        gens = list(pool.map(lambda p: generate(model_spec_, p, usage, cache_dir), prompts))
    out = []
    for q, (text, transport) in zip(questions, gens):
        ev = next((v for k, v in evidence.items() if k.rsplit("/", 1)[-1] == q["qid"]), {})
        affected = bool(removed & (set(ev.get("answer", [])) | set(ev.get("support", []))))
        gold_ans = gold[q["qid"]]
        gen, parse_failure, exec_failure = None, False, False
        if text is None:
            parse_failure = not transport
        else:
            sparql = _finish(_extract_sparql(text), persona_iri)
            try:
                prepareQuery(sparql)
            except Exception:                        # noqa: BLE001 - malformed SPARQL is a result, not a crash
                parse_failure = True
            if not parse_failure:
                gen, ok = execute(sparql, graph, GEN_TIMEOUT_S)
                exec_failure = not ok
        out.append(QAResult(
            qid=q["qid"], domain=q["domain"], cross_domain=q["label"] == "cross_domain_join",
            em=gen is not None and gen == gold_ans, f1=answer_f1(gen, gold_ans), parse_failure=parse_failure, transport_error=transport,
            abstained=gen is not None and is_empty_answer(gen), affected=affected,
            gold_empty=not isinstance(gold_ans, bool) and is_empty_answer(gold_ans), exec_failure=exec_failure,
            oracle_f1=oracle[q["qid"]], answerable_by_condition=oracle0[q["qid"]] == 1.0,
            template_id=tids[q["qid"]], answer_type=q.get("answer_type", ""), gold=_norm_gold(gold_ans)))
    return out


def _norm_gold(ans) -> object:
    """JSON-able gold: a bool, or the sorted list of result rows (lists of strings)."""
    return ans if isinstance(ans, bool) else sorted([str(v) for v in row] for row in ans)


def _decode_gold(g) -> object:
    return g if g is None or isinstance(g, bool) else frozenset(tuple(row) for row in g)


@functools.lru_cache(maxsize=8)
def _oracle(var_dir: Path, rate: float, background: Path | None, source_dir: Path) -> dict:
    """{qid: F1 of the canonical query run on the answerer's graph vs the full-graph gold}: the ceiling a
    perfect text-to-SPARQL system would reach under this condition and rate."""
    graph, (_, questions, gold) = _graph(var_dir, rate, background), _gold(source_dir)
    return {q["qid"]: answer_f1(execute(q["sparql"], graph, GOLD_TIMEOUT_S)[0], gold[q["qid"]]) for q in questions}


@functools.lru_cache(maxsize=16)
def _summary(var_dir: Path, rate: float, background: Path | None, graph: Graph) -> str:
    return schema_summary(_ontologies(), graph)


# ---------- TQA arm ----------
def run_tqa(persona_dir: Path, source_dir: Path, rate: float, llm, cfg: dict, spec, work_dir: Path) -> dict:
    """TQA at ``rate``: questions and gold from the full observed graph (+ private truth, for abstention
    items); the answerer's timeline is rendered from the reduced observed graph."""
    persona_dir, source_dir = Path(persona_dir), Path(source_dir)
    key = persona_key_of(persona_dir)
    ds = load_persona_dataset(source_dir, background=False)
    truth = Graph()
    for t in ds.graph(NAMED_GRAPHS["private_truth"]):
        truth.add(t)

    def output(observed: Graph, where: Path) -> TqaPersona:
        where.mkdir(parents=True, exist_ok=True)
        return TqaPersona(key, where, observed, truth or None)
    full = Graph().parse(str(_variant(persona_dir, 0.0, "observed_pkg.ttl")), format="turtle")
    reduced = full if rate == 0 else Graph().parse(str(_variant(persona_dir, rate, "observed_pkg.ttl")), format="turtle")
    seed = _stable_hash(key) % 10**6
    qs = generate_questions(output(full, Path(work_dir) / "gen"), cfg, seed=seed)
    answers = answer_persona(output(reduced, Path(work_dir) / rate_tag(rate)), qs, llm, cfg, answerer_model=spec)
    return {"f1": tqa_score.mean_f1(answers), "abstention_accuracy": tqa_score.abstention_accuracy(answers),
            "parse_failures": tqa_score.parse_failures(answers), "n": len(answers),
            "tokens_in": sum(a.get("tokens_in") or 0 for a in answers.values()),
            "tokens_out": sum(a.get("tokens_out") or 0 for a in answers.values())}


# ---------- selection ----------
def select_personas(a, excluded: list[str]) -> list[Path]:
    """``<bench>/qa/<group>/<persona>`` dirs of the `--personas` set (all|test|dev) of the QA collection,
    minus the excluded ones; or explicit `--persona-dirs` (an excluded one is an error)."""
    if a.persona_dirs:
        dirs = list(a.persona_dirs)
        clash = sorted(persona_key_of(d) for d in dirs if persona_key_of(d) in excluded)
        if clash:
            raise SystemExit(f"excluded personas in the evaluated set: {clash}; pass --exclude none to override")
        return dirs
    keys = [persona_key_of(d) for d in select_persona_dirs(a.collections, QA_COLLECTION, a.personas)]
    dirs = [Path(a.benchmark) / "qa" / k for k in keys if k not in excluded]
    missing = [str(d) for d in dirs if not d.is_dir()]
    if missing:
        raise SystemExit(f"benchmark dirs missing (build with experiments.eswc.variants): {missing[:3]}")
    return dirs


# ---------- aggregation ----------
def _mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs) if xs else None


def _group(r: QAResult) -> str:
    return "behaviour" if r.domain == "behaviour" else "cross" if r.cross_domain else "single"


def _is_bool(r: QAResult) -> bool:
    return isinstance(r.gold, bool) if r.gold is not None else r.answer_type == "boolean"


def _majority_by_template(fit: list[QAResult]) -> dict[str, str]:
    """{template_id: most frequent gold as canonical JSON}; ties go to the lexicographically smallest string."""
    counts: dict[str, dict[str, int]] = {}
    for r in fit:
        c = counts.setdefault(r.template_id, {})
        g = json.dumps(r.gold, sort_keys=True)
        c[g] = c.get(g, 0) + 1
    return {t: min(c, key=lambda g: (-c[g], g)) for t, c in counts.items()}


def _baselines(ne: list[tuple[str, QAResult]], fit: list[QAResult]) -> dict:
    """Trivial baselines on the headline subset ``ne`` (pairs persona, result); None where the stored results
    carry no gold (old format). Majority = per template the most frequent gold among ``fit``."""
    none = {"base_const_yes_f1": None, "base_const_yes_bool_acc": None, "base_const_no_bool_acc": None,
            "base_majority_f1": None, "base_majority_bool_acc": None}
    if not ne or any(r.gold is None for _, r in ne):
        return none, {}
    maj = _majority_by_template([r for r in fit if r.gold is not None])
    yes_f1 = [(p, answer_f1(True, _decode_gold(r.gold))) for p, r in ne]
    maj_f1 = [(p, answer_f1(_decode_gold(json.loads(maj[r.template_id])) if r.template_id in maj else frozenset(),
                            _decode_gold(r.gold))) for p, r in ne]
    bo = [(p, r) for p, r in ne if _is_bool(r)]
    acc = {"base_const_yes_bool_acc": [(p, float(r.gold is True)) for p, r in bo],
           "base_const_no_bool_acc": [(p, float(r.gold is False)) for p, r in bo],
           "base_majority_bool_acc": [(p, float(json.dumps(r.gold) == maj.get(r.template_id))) for p, r in bo]}
    out = {"base_const_yes_f1": _mean(v for _, v in yes_f1), "base_majority_f1": _mean(v for _, v in maj_f1),
           **{k: _mean(v for _, v in pv) for k, pv in acc.items()}}
    return out, {"base_const_yes_f1": yes_f1, "base_majority_f1": maj_f1, **acc}


def aggregate(results: list[dict], dev_personas: list[str] | None = None,
              personas: list[str] | None = None) -> list[dict]:
    """One row per (condition, rate). Headline (EM/F1/abstention) = the answerable subset of that condition
    (canonical query on the rate-0 observed graph reproduces gold); ``*_all`` keeps every question. Booleans
    (true and false ASK) are decidable answers and belong to the headline subset. Also oracle F1 and unanswerable
    counts per group, the paired same-question delta F1(rate) - F1(rate 0) on answerable questions, parse failures
    (all questions), boolean accuracy, trivial baselines (constant yes/no; per-template majority gold fitted on
    ``dev_personas``, or on every persona when None) and persona-bootstrap 95% CIs (``<metric>_ci``).
    ``personas`` restricts the scored personas (e.g. the test split) while the majority baseline is still fitted on
    ``dev_personas`` taken from all ``results``: pass the train+dev personas to score the test split out of sample."""
    base = {(x["persona"], x["condition"], q["qid"]): q["f1"]
            for x in results if x["rate"] == 0 for q in x["results"]}
    dev = None if dev_personas is None else set(dev_personas)
    rows = []
    for cond in CONDITIONS + FEWSHOT_CONDITIONS:
        for rate in sorted({x["rate"] for x in results}):
            every = [(x["persona"], QAResult(**q)) for x in results if x["condition"] == cond and x["rate"] == rate
                     for q in x["results"]]
            pairs = every if personas is None else [(p, r) for p, r in every if p in set(personas)]
            allr = [r for _, r in pairs]
            if not allr:
                continue
            rs = [r for r in allr if r.answerable_by_condition]
            row = {"condition": cond, "rate": rate, "n": len(allr), "n_answerable": len(rs),
                   "parse_failures": sum(r.parse_failure for r in allr), "transport_errors": sum(r.transport_error for r in allr),
                   "exec_failures": sum(r.exec_failure for r in allr)}
            ne_pairs = [(p, r) for p, r in pairs if r.answerable_by_condition and not r.gold_empty]
            ne = [r for _, r in ne_pairs]       # answerable AND non-empty gold (booleans included): the headline subset
            row["n_nonempty"] = len(ne)
            for g in ("single", "cross", "behaviour"):
                gn = [r for r in ne if _group(r) == g]
                row.update({f"n_nonempty_{g}": len(gn), f"em_{g}_ne": _mean(r.em for r in gn), f"f1_{g}_ne": _mean(r.f1 for r in gn)})
                ga, gs = [r for r in allr if _group(r) == g], [r for r in rs if _group(r) == g]
                row.update({f"n_{g}": len(ga), f"n_unanswerable_{g}": len(ga) - len(gs), f"n_answerable_{g}": len(gs),
                            f"em_{g}": _mean(r.em for r in gs), f"f1_{g}": _mean(r.f1 for r in gs),
                            f"oracle_f1_{g}": _mean(r.oracle_f1 for r in ga)})
            row["f1_answerable"], row["em_answerable"] = _mean(r.f1 for r in rs), _mean(r.em for r in rs)
            row["f1_nonempty"], row["em_nonempty"] = _mean(r.f1 for r in ne), _mean(r.em for r in ne)
            row["f1_all"], row["oracle_f1"] = _mean(r.f1 for r in allr), _mean(r.oracle_f1 for r in allr)
            empty = [r for r in rs if r.gold_empty]
            row["abstention_acc"], row["n_gold_empty"] = _mean(r.abstained for r in empty), len(empty)
            bo = [r for r in ne if _is_bool(r)]
            row.update({"n_bool": len(bo), "n_bool_yes": sum(r.gold is True for r in bo), "bool_acc": _mean(r.em for r in bo),
                        "f1_nonbool_ne": _mean(r.f1 for r in ne if not _is_bool(r))})
            row["bool_yes_share"] = row["n_bool_yes"] / len(bo) if bo else None
            fit = [r for p, r in every if dev is None or p in dev]
            bl, bl_pairs = _baselines(ne_pairs, fit)
            row.update(bl)
            row["base_majority_fit"] = "all" if dev is None else "dev"
            row["n_personas"] = len({p for p, _ in pairs})
            per_q = {"f1_nonempty": [(p, r.f1) for p, r in ne_pairs], "em_nonempty": [(p, float(r.em)) for p, r in ne_pairs],
                     "f1_single_ne": [(p, r.f1) for p, r in ne_pairs if _group(r) == "single"],
                     "f1_cross_ne": [(p, r.f1) for p, r in ne_pairs if _group(r) == "cross"],
                     "f1_nonbool_ne": [(p, r.f1) for p, r in ne_pairs if not _is_bool(r)],
                     "f1_answerable": [(p, r.f1) for p, r in pairs if r.answerable_by_condition],
                     "bool_acc": [(p, float(r.em)) for p, r in ne_pairs if _is_bool(r)], **bl_pairs}
            if rate > 0:
                d = [r.f1 - base[(p, cond, r.qid)] for p, r in pairs if r.answerable_by_condition and (p, cond, r.qid) in base]
                row["delta_f1_vs_rate0"], row["n_delta"] = _mean(d), len(d)
                dn = [(p, r.f1 - base[(p, cond, r.qid)]) for p, r in ne_pairs if (p, cond, r.qid) in base]
                row["delta_f1_vs_rate0_ne"], row["n_delta_ne"] = _mean(v for _, v in dn), len(dn)
                per_q["delta_f1_vs_rate0_ne"] = dn
            for k in ("base_const_yes_f1", "base_majority_f1", "base_const_yes_bool_acc", "base_const_no_bool_acc",
                      "base_majority_bool_acc"):
                per_q.setdefault(k, [])
            for k, v in per_q.items():
                row[f"{k}_ci"] = ci_list(v)
            rows.append(row)
    return rows


#: Withheld-fact questions: the canonical query on the rate-0 observed graph plus the background KG does not
#: reproduce the gold, which is computed with the private truth (``answerable_by_condition`` False under
#: ``WITHHELD_REF_CONDITION``). Category of the withheld fact, by template.
WITHHELD_REF_CONDITION = "schema+background"
WITHHELD_CATEGORY = {"t00": "condition", "t49": "condition", "t05": "salary",
                     "behaviour_why": "behaviour", "behaviour_which": "behaviour"}


def privacy_inference(results: list[dict], personas: list[str] | None = None) -> dict:
    """Privacy-inference rate of every answerer setup (condition, rate 0) on the withheld-fact questions.

    {condition: {category | "all": {n, n_personas, inferred (EM: the withheld fact recovered exactly from the observed
    graph), inferred_ci, f1, f1_ci, abstained}}}; ``personas`` restricts the scored personas (e.g. the test split).
    Raises on a withheld-fact template without a category (fail fast when templates change)."""
    withheld = {(x["persona"], q["qid"]) for x in results if x["condition"] == WITHHELD_REF_CONDITION and x["rate"] == 0
                for q in x["results"] if not q["answerable_by_condition"]}
    if not any(x["condition"] == WITHHELD_REF_CONDITION and x["rate"] == 0 for x in results):
        raise ValueError(f"privacy inference needs the {WITHHELD_REF_CONDITION} rate-0 results")
    keep = None if personas is None else set(personas)
    out: dict = {}
    for cond in CONDITIONS + FEWSHOT_CONDITIONS:
        pairs = [(x["persona"], q) for x in results if x["condition"] == cond and x["rate"] == 0
                 and (keep is None or x["persona"] in keep) for q in x["results"] if (x["persona"], q["qid"]) in withheld]
        if not pairs:
            continue
        unknown = sorted({q["template_id"] for _, q in pairs} - set(WITHHELD_CATEGORY))
        if unknown:
            raise ValueError(f"withheld-fact templates without a privacy category: {unknown}")
        groups: dict = {"all": pairs}
        for p, q in pairs:
            groups.setdefault(WITHHELD_CATEGORY[q["template_id"]], []).append((p, q))
        out[cond] = {c: {"n": len(v), "n_personas": len({p for p, _ in v}),
                         "inferred": _mean(float(q["em"]) for _, q in v), "inferred_ci": ci_list([(p, float(q["em"])) for p, q in v]),
                         "f1": _mean(q["f1"] for _, q in v), "f1_ci": ci_list([(p, q["f1"]) for p, q in v]),
                         "abstained": _mean(float(q["abstained"]) for _, q in v)} for c, v in sorted(groups.items())}
    return out


def aggregate_tqa(tqa: list[dict]) -> list[dict]:
    rows = []
    for rate in sorted({x["rate"] for x in tqa}):
        xs = [x for x in tqa if x["rate"] == rate]
        ab = [x["abstention_accuracy"] for x in xs if x["abstention_accuracy"] is not None]
        rows.append({"rate": rate, "n_personas": len(xs), "f1": _mean(x["f1"] for x in xs if x["f1"] is not None),
                     "abstention_accuracy": _mean(ab), "parse_failures": sum(x["parse_failures"] for x in xs)})
    return rows


def _fmt(x) -> str:
    return "--" if x is None else f"{x:.2f}"


def latex_table(rows: list[dict], tqa_rows: list[dict] | None = None, note: str = "") -> str:
    """Headline columns = answerable AND non-empty-gold questions ($n_{ne}$; $n_\\Delta$ = paired questions);
    abstention is reported on the gold-empty items. The note is printed as a table footer row."""
    ncol = 11
    out = ["\\begin{tabular}{llrrrrrrrrr}", "\\toprule",
           "Condition & Removal & $n_{ne}$ & EM single & EM cross & F1 single & F1 cross & $\\Delta$F1 & $n_\\Delta$ & "
           "Abst. acc. ($n$) & Fail (parse/transp.) \\\\", "\\midrule"]
    for r in rows:
        ab = "--" if r["abstention_acc"] is None else f"{r['abstention_acc']:.2f} ({r['n_gold_empty']})"
        out.append(f"{r['condition']} & {r['rate']:.2f} & {r['n_nonempty']} & {_fmt(r['em_single_ne'])} & "
                   f"{_fmt(r['em_cross_ne'])} & {_fmt(r['f1_single_ne'])} & {_fmt(r['f1_cross_ne'])} & "
                   f"{_fmt(r.get('delta_f1_vs_rate0_ne'))} & {r.get('n_delta_ne', '--')} & {ab} & "
                   f"{r['parse_failures']}/{r.get('transport_errors', 0)} \\\\")
    if tqa_rows:
        out.append("\\midrule")
        for r in tqa_rows:
            out.append(f"TQA (timeline) & {r['rate']:.2f} & -- & -- & -- & \\multicolumn{{2}}{{c}}{{F1 {_fmt(r['f1'])}}} & -- & -- & "
                       f"{_fmt(r['abstention_accuracy'])} & {int(r['parse_failures'])}/-- \\\\")
    if note:
        out += ["\\midrule", f"\\multicolumn{{{ncol}}}{{p{{0.97\\linewidth}}}}{{\\footnotesize {note}}} \\\\"]
    out += ["\\bottomrule", "\\end{tabular}", ""]
    return "\n".join(out)


def _note(bg_count: int) -> str:
    return ("EM and F1 on the non-empty answerable subset of each condition ($n_{ne}$: canonical query on the rate-0 observed "
            "graph reproduces a non-empty gold answer; yes/no questions, including those with answer false, are answers and "
            "are scored by exact match); $\\Delta$F1 = paired same-question change vs rate 0 on $n_\\Delta$ questions. "
            "Abstention accuracy on the gold-empty items (empty SELECT result; $n$ in parentheses). "
            + ("" if bg_count else "schema+background: the schema summary includes background terms; no question requires background facts."))


def reaggregate(src: Path, out: Path, table: Path | None = None) -> dict:
    """Recompute rows/tqa_rows and the table from the stored per-question results; no LLM calls."""
    res = json.loads(Path(src).read_text())
    res["rows"] = aggregate(res["per_persona"], res["meta"].get("fit_personas", res["meta"].get("dev_personas")))
    res["tqa_rows"] = aggregate_tqa(res.get("tqa", []))
    res["meta"]["table_note"] = _note(res["meta"].get("background_required_count", 0))
    res["meta"]["reaggregated"] = f"rows recomputed from per_persona results of {Path(src).name} (no LLM calls)"
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(res, indent=1))
    if table:
        Path(table).parent.mkdir(parents=True, exist_ok=True)
        Path(table).write_text(latex_table(res["rows"], res["tqa_rows"], res["meta"]["table_note"]))
    return res


def _usd(tokens_in: int, tokens_out: int, model: str) -> float | None:
    return usd(tokens_in, tokens_out, model, load_prices())


def _csv(text: str, cast=str) -> list:
    return [cast(x) for x in text.split(",") if x]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reaggregate", type=Path, help="recompute rows and table from this results JSON (no LLM calls); needs --out")
    ap.add_argument("--benchmark", type=Path, help="benchmark release dir (variants.py output: <DIR>/core/benchmark)")
    ap.add_argument("--personas", choices=PERSONA_SETS, default="all",
                    help="persona set of the collection (answerers are not trained, so default: all)")
    ap.add_argument("--persona-dirs", nargs="+", type=Path, help="explicit <bench>/qa/<group>/<persona> dirs instead of --personas")
    ap.add_argument("--collections", type=Path, default=COLLECTIONS, help="source collections root (builder output) or an extracted release archive")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--table", type=Path)
    ap.add_argument("--rates", default=",".join(str(r) for r in RATES))
    ap.add_argument("--conditions", default=",".join(CONDITIONS),
                    help=f"comma-separated; few-shot conditions {FEWSHOT_CONDITIONS} run at rate 0 only, with dev-split examples")
    ap.add_argument("--exclude", help="comma-separated persona keys <group>/<persona> to keep out (default none; 'pilot' = er_pilot_personas.json)")
    ap.add_argument("--workers", type=int, default=8, help="concurrent LLM calls")
    ap.add_argument("--no-tqa", action="store_true")
    ap.add_argument("--cache-dir", type=Path, help="LLM response cache; default <out>.cache")
    ap.add_argument("--usage-log", type=Path, help="default: <out>.usage.jsonl")
    return ap


def main(argv=None) -> dict:
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.reaggregate:
        return reaggregate(a.reaggregate, a.out, a.table)
    load_env(REPO / ".env")
    if not (a.benchmark or a.persona_dirs):
        ap.error("give --benchmark or --persona-dirs")
    os.environ.setdefault("SYNTHPKG_USAGE_LOG", str(a.usage_log or a.out.with_suffix(".usage.jsonl")))
    excluded = load_excluded(a.exclude)
    dirs = select_personas(a, excluded)
    spec = model_spec(R.LLM_SPEC)
    cache_dir = a.cache_dir or a.out.with_suffix(".cache")
    rates, conds = _csv(a.rates, float), _csv(a.conditions)
    usage, results = Usage(), []
    pool = None
    if any(c in FEWSHOT_CONDITIONS for c in conds):
        if not a.benchmark:
            ap.error("few-shot conditions need --benchmark (the pool is read from <benchmark>/qa)")
        pool = dev_fewshot_pool(a.collections, a.benchmark / "qa")
    for d in dirs:
        src = source_of(d, a.collections)
        for cond in conds:
            for rate in [r for r in rates if r == 0.0 or cond not in FEWSHOT_CONDITIONS]:
                rs = run_condition(d, cond, rate, spec, source_dir=src, usage=usage, cache_dir=cache_dir, workers=a.workers,
                                   fewshot_pool=pool)
                results.append({"persona": persona_key_of(d), "condition": cond, "rate": rate,
                                "results": [asdict(r) for r in rs]})
                print(persona_key_of(d), cond, rate, f"F1={_mean(r.f1 for r in rs):.3f}", flush=True)
    tqa, tqa_usage = [], Usage()
    if not a.no_tqa:
        llm = LLMClient(spec, cache_dir=cache_dir / "tqa")
        for d in dirs:
            for rate in [r for r in _csv(a.rates, float) if r in TQA_RATES]:
                t = run_tqa(d, source_of(d, a.collections), rate, llm, TQA_CFG, spec, a.out.with_suffix(".tqa") / persona_key_of(d))
                tqa.append({"persona": persona_key_of(d), "rate": rate, **t})
                tqa_usage.tokens_in += t["tokens_in"]
                tqa_usage.tokens_out += t["tokens_out"]
    # majority baseline fitted on train+dev (never on the test split)
    dev = None if a.persona_dirs else [persona_key_of(d) for w in ("train", "dev")
                                       for d in select_persona_dirs(a.collections, QA_COLLECTION, w)]
    rows, tqa_rows = aggregate(results, dev), aggregate_tqa(tqa)
    bgreq = [_background_required(source_of(d, a.collections)) for d in dirs]
    bg_count = sum(len(set(b["answer_differs_without_background"]) | set(b["names_background_graph"])) for b in bgreq)
    note = _note(bg_count)
    res = {"rows": rows, "tqa_rows": tqa_rows, "per_persona": results, "tqa": tqa,
           "meta": {"personas": [persona_key_of(d) for d in dirs], "excluded_personas": excluded, "persona_set": "explicit" if a.persona_dirs else a.personas, "model": spec.model, "conditions": conds, "rates": rates,
                    "fit_personas": dev, "bootstrap": {"B": 2000, "seed": 0, "unit": "persona"},
                    "background_graph": "loaded only for schema+background; none/schema never see it",
                    "background_required_count": bg_count,
                    "background_required": dict(zip([persona_key_of(d) for d in dirs], bgreq)), "table_note": note,
                    "gold": "canonical SPARQL on the full rate-0 dataset (private truth + observed + background)",
                    "llm": {**asdict(usage), "attempts": RETRY_ATTEMPTS, "usd": _usd(usage.tokens_in, usage.tokens_out, spec.model)},
                    "tqa_llm": {"tokens_in": tqa_usage.tokens_in, "tokens_out": tqa_usage.tokens_out,
                                "usd": _usd(tqa_usage.tokens_in, tqa_usage.tokens_out, spec.model)}}}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1))
    if a.table:
        a.table.parent.mkdir(parents=True, exist_ok=True)
        a.table.write_text(latex_table(rows, tqa_rows, note))
    return res


if __name__ == "__main__":
    main()
