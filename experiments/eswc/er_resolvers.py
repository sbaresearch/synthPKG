"""E-ER resolvers: cluster the aliases of one persona from labels (and, optionally, 1-hop context).

Every resolver has the signature ``resolve(inst, use_context) -> {alias: cluster_id}``. Instance IRIs are
never shown to a resolver as text: alias suffixes would leak the gold identity.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from rdflib import URIRef

from privpkg.generator.narrative import _log_usage
from privpkg.llm import Completion, CompletionError, complete, model_spec

FUZZY_THRESHOLD = 0.9
TFIDF_THRESHOLD = 0.8              # re-chosen on the pilot personas (see task-8 report); never tuned on test
TFIDF_METHOD = "char-3gram TF-IDF cosine (sublinear tf, stdlib only); a sparse lexical vector, not a learned embedding"
CONTEXT_CAP = 20
CONTEXT_WEIGHT = 0.5
LLM_SPEC = {"provider": "azure", "model": "DeepSeek-V4-Pro", "api": "chat_completions",
            "endpoint": "https://<your-resource>.services.ai.azure.com/openai/v1",
            "deployment": "DeepSeek-V4-Pro", "api_key_env": "AZURE_API_KEY", "json_mode": False,
            "max_tokens_parameter": "max_tokens"}
LLM_MAX_TOKENS = 8192


@dataclass
class ERInstance:
    aliases: list[URIRef]
    labels: dict[URIRef, list[str]]
    context: dict[URIRef, list[tuple]]       # (predicate, neighbour label, neighbour type)
    gold: dict[URIRef, URIRef]
    types: dict[URIRef, str] = field(default_factory=dict)


# ---------- shared helpers ----------
def norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", t).split())


def _components(nodes: list, pairs) -> dict:
    parent = {n: n for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b in pairs:
        parent[find(a)] = find(b)
    ids: dict = {}
    return {n: ids.setdefault(find(n), len(ids)) for n in nodes}


def _context_text(inst: ERInstance, a) -> str:
    return " ; ".join(f"{p} {lab} {t}".strip() for p, lab, t in inst.context.get(a, [])[:CONTEXT_CAP])


def _name_in_context_pairs(inst: ERInstance):
    """Context rule for label resolvers: an UNLABELLED node matches a labelled node whose full multi-word
    name occurs in the node's neighbour labels."""
    named = [(b, norm(l)) for b in inst.aliases for l in inst.labels.get(b, []) if " " in norm(l)]
    for a in inst.aliases:
        if inst.labels.get(a):
            continue
        text = norm(" ; ".join(lab for _, lab, _ in inst.context.get(a, [])))
        for b, name in named:
            if name and name in text:
                yield a, b


# ---------- string / TF-IDF resolvers ----------
def exact_label(inst: ERInstance, use_context: bool) -> dict:
    by: dict[str, list] = {}
    for a in inst.aliases:
        for l in inst.labels.get(a, []):
            if norm(l):
                by.setdefault(norm(l), []).append(a)
    pairs = [(g[0], x) for g in by.values() for x in g[1:]]
    if use_context:
        pairs += list(_name_in_context_pairs(inst))
    return _components(inst.aliases, pairs)


def fuzzy_label(inst: ERInstance, use_context: bool) -> dict:
    norms = {a: [norm(l) for l in inst.labels.get(a, []) if norm(l)] for a in inst.aliases}
    pairs = []
    for i, a in enumerate(inst.aliases):
        for b in inst.aliases[i + 1:]:
            if any(SequenceMatcher(None, x, y).ratio() >= FUZZY_THRESHOLD
                   for x in norms[a] for y in norms[b]):
                pairs.append((a, b))
    if use_context:
        pairs += list(_name_in_context_pairs(inst))
    return _components(inst.aliases, pairs)


def _ngrams(text: str, n: int = 3) -> Counter:
    t = f" {norm(text)} "
    return Counter(t[i:i + n] for i in range(max(len(t) - n + 1, 0)))


def _tfidf(texts: dict, prefix: str) -> dict:
    grams = {a: _ngrams(t) if t.strip() else Counter() for a, t in texts.items()}
    df = Counter(g for c in grams.values() for g in c)
    n = len(texts)
    vec = {}
    for a, c in grams.items():
        v = {(prefix, g): (1 + math.log(k)) * (math.log((1 + n) / (1 + df[g])) + 1) for g, k in c.items()}
        length = math.sqrt(sum(x * x for x in v.values()))
        vec[a] = {g: x / length for g, x in v.items()} if length else {}
    return vec


def tfidf(inst: ERInstance, use_context: bool) -> dict:
    """Char-3gram TF-IDF cosine (no learned embedding model). With context, the vector is [label-vector, CONTEXT_WEIGHT * context-vector]
    (separate feature spaces) so a shared name still matches when the neighbourhoods differ."""
    vec = _tfidf({a: " ; ".join(inst.labels.get(a, [])) for a in inst.aliases}, "label")
    if use_context:
        ctx = _tfidf({a: _context_text(inst, a) for a in inst.aliases}, "ctx")
        for a in inst.aliases:
            vec[a] = {**vec[a], **{g: CONTEXT_WEIGHT * x for g, x in ctx[a].items()}}
            length = math.sqrt(sum(x * x for x in vec[a].values()))
            vec[a] = {g: x / length for g, x in vec[a].items()} if length else {}
    pairs = []
    for i, a in enumerate(inst.aliases):
        if not vec[a]:
            continue
        for b in inst.aliases[i + 1:]:
            if vec[b] and sum(x * vec[b].get(g, 0.0) for g, x in vec[a].items()) >= TFIDF_THRESHOLD:
                pairs.append((a, b))
    return _components(inst.aliases, pairs)


# ---------- LLM resolver ----------
PROMPT_HEAD = ("Below are entity records from one person's personal knowledge graph, drawn from several "
               "domains (calendar, messages, calls, health, birthdays). Some records are different "
               "mentions of the same real person. Group the records that refer to the same real person.\n"
               "Answer ONLY with JSON: {\"clusters\": [[\"e1\", \"e7\"], ...]} listing every id exactly "
               "once; use a one-element list for a person with a single record.\n\n")


def llm_config(resolver: "LLMResolver | None" = None) -> dict:
    """Exact configuration of the LLM resolver, recorded in every ER result."""
    r = resolver or LLMResolver()
    return {"model": LLM_SPEC["model"], "deployment": LLM_SPEC["deployment"], "provider": LLM_SPEC["provider"],
            "endpoint": LLM_SPEC["endpoint"], "api": LLM_SPEC["api"], "max_tokens": LLM_MAX_TOKENS,
            "temperature": None, "temperature_note": "not sent (Azure DeepSeek-V4-Pro: provider default)",
            "attempts": r.attempts, "backoff_s": r.backoff, "seed": r.seed, "seed_use": "entity-id shuffle order",
            "prompt_head_sha256": hashlib.sha256(PROMPT_HEAD.encode()).hexdigest(), "context_cap": CONTEXT_CAP}


def _entry(inst: ERInstance, a, eid: str, use_context: bool) -> str:
    names = " / ".join(inst.labels.get(a, [])) or "(no name)"
    line = f"{eid} | names: {names} | type: {inst.types.get(a, 'Person')}"
    if use_context:
        ctx = [f"{p}: {lab or '-'} ({t})" for p, lab, t in inst.context.get(a, [])[:CONTEXT_CAP]]
        if ctx:
            line += " | context: " + "; ".join(ctx)
    return line


def parse_clusters(text: str) -> list[list[str]] | None:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        clusters = obj["clusters"]
        if isinstance(clusters, list) and all(isinstance(c, list) for c in clusters):
            return [[str(x) for x in c] for c in clusters]
    except (ValueError, KeyError, TypeError):
        pass
    return None


class LLMResolver:
    """One call per (persona, rate, context) over all entities; unparseable output -> singletons."""

    def __init__(self, spec: dict | None = None, seed: int = 0, attempts: int = 3, backoff: float = 2.0):
        self.spec_dict = dict(spec or LLM_SPEC)
        self.seed = seed
        self.attempts, self.backoff = attempts, backoff
        self.parse_failures = self.calls = self.tokens_in = self.tokens_out = self.llm_errors = self.retries = 0

    def __call__(self, inst: ERInstance, use_context: bool) -> dict:
        order = list(inst.aliases)
        random.Random(self.seed).shuffle(order)              # opaque ids, order carries no IRI signal
        ids = {a: f"e{i + 1}" for i, a in enumerate(order)}
        rev = {v: k for k, v in ids.items()}
        entries = "\n".join(_entry(inst, a, ids[a], use_context) for a in order)
        prompt = PROMPT_HEAD + entries
        comp, clusters = None, None
        for attempt in range(self.attempts):
            last = attempt + 1 == self.attempts
            comp, clusters = None, None
            try:
                comp = complete(model_spec(self.spec_dict), prompt, LLM_MAX_TOKENS)
                clusters = parse_clusters(comp.text)
            except CompletionError as exc:
                comp = exc.completion
            except ValueError:
                raise                                        # missing credential / bad spec: fail fast
            except Exception:                                # noqa: BLE001 - transport/HTTP/timeout
                if last:
                    self.llm_errors += 1                     # residual error after all attempts
            if comp is not None:
                self.tokens_in += comp.input_tokens or 0
                self.tokens_out += comp.output_tokens or 0
                _log_usage(self.spec_dict["provider"], self.spec_dict["model"], "er_resolver",
                           comp.input_tokens, comp.output_tokens, False)
            if clusters is not None or last:
                break
            self.retries += 1                                # transient transport error or unparseable output: retry
            time.sleep(self.backoff * 2 ** attempt)
        self.calls += 1
        if clusters is None:
            if comp is not None:
                self.parse_failures += 1
            return {a: i for i, a in enumerate(inst.aliases)}
        out: dict = {}
        for k, cl in enumerate(clusters):
            for eid in cl:
                if eid in rev and rev[eid] not in out:
                    out[rev[eid]] = k
        nxt = len(clusters)
        for a in inst.aliases:
            if a not in out:
                out[a] = nxt
                nxt += 1
        return out


def make_resolvers(llm: LLMResolver | None = None) -> dict:
    return {"exact_label": exact_label, "fuzzy_label": fuzzy_label, "tfidf": tfidf,
            "llm": llm or LLMResolver()}
