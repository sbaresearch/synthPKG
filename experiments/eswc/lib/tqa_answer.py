"""TimelineQA answerer: asks the LLM each question over the in-scope timeline, stores parsed answers, scores them."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from experiments.eswc.lib.llm import LLMError
from experiments.eswc.lib.timeline import format_lines, render_timeline
from experiments.eswc.lib.tqa_questions import Question, TqaPersona, normalise_answer
from privpkg.llm import ModelSpec

ROLE = "answerer"
FILE_TQA = "tqa_answers.json"
_PROMPT = (Path(__file__).parent / "prompts" / "tqa_answerer.txt").read_text()
PROMPT_VERSION = hashlib.sha256(_PROMPT.encode()).hexdigest()[:12]  # changes whenever the prompt text does
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


def parse_answer(text: str) -> list[str] | None:
    """Normalised answer values, or None when ``text`` is not a JSON list of scalars."""
    try:
        data = json.loads(_FENCE.sub("", text.strip()))
    except ValueError:
        return None
    if not isinstance(data, list) or any(isinstance(x, (list, dict, type(None))) for x in data):
        return None
    return sorted({normalise_answer(x) for x in data})


def answer_persona(o: TqaPersona, questions: list[Question], llm, cfg: dict,
                   answerer_model: str | ModelSpec) -> dict:
    """Answer every question; a failed call (LLMError) is a parse failure of that question, not fatal.

    ``cfg["max_tokens_answer"]`` is the output budget (default 1024); ``answerer_model`` is stamped
    into the file with the prompt version.
    """
    out = {}
    max_tokens = cfg.get("max_tokens_answer", 1024)
    for q in questions:
        lines = render_timeline(o.observed, window=q.scope_window, domains=q.scope_domains,
                                max_lines=cfg["max_lines"])
        prompt = _PROMPT.format(timeline=format_lines(lines), question=q.text)
        try:
            resp = llm.complete(ROLE, prompt, max_tokens=max_tokens)
            pred, tin, tout = parse_answer(resp.text), resp.tokens_in, resp.tokens_out
            returned_model = resp.model
        except LLMError as exc:  # invalid output still has billed usage
            pred = None
            returned_model = exc.response.model if exc.response else None
            tin, tout = ((exc.response.tokens_in, exc.response.tokens_out) if exc.response else (0, 0))
        out[q.qid] = {"category": q.category, "abstention": q.abstention, "gold": sorted(q.gold),
                      "pred": pred or [], "parse_ok": pred is not None, "tokens_in": tin, "tokens_out": tout,
                      "returned_model": returned_model}
    model = answerer_model.model if isinstance(answerer_model, ModelSpec) else answerer_model
    meta = {"answerer_model": model, "prompt_version": PROMPT_VERSION}
    if isinstance(answerer_model, ModelSpec):
        meta["model_spec"] = answerer_model.safe_dict()
    Path(o.persona_dir).mkdir(parents=True, exist_ok=True)
    (Path(o.persona_dir) / FILE_TQA).write_text(json.dumps({**meta, "answers": out}, indent=2, sort_keys=True))
    return out


# ---------- scoring ----------


def f1(gold: frozenset[str], pred: frozenset[str]) -> float:
    if not gold and not pred:
        return 1.0
    hit = len(gold & pred)
    if hit == 0:
        return 0.0
    p, r = hit / len(pred), hit / len(gold)
    return 2 * p * r / (p + r)


def mean_f1(answers: dict, category: str | None = None) -> float | None:
    """Macro F1 over the answers (abstention items only when ``category`` is None); None if empty."""
    scores = [f1(frozenset(a["gold"]), frozenset(a["pred"])) if a["parse_ok"] else 0.0  # failure scores 0
              for a in answers.values() if (category is None or (a["category"] == category and not a["abstention"]))]
    return sum(scores) / len(scores) if scores else None


def abstention_accuracy(answers: dict) -> float | None:
    items = [a for a in answers.values() if a["abstention"] and a["parse_ok"]]  # a parse failure is no abstention
    return sum(not a["pred"] for a in items) / len(items) if items else None


def parse_failures(answers: dict) -> float:
    return float(sum(not a["parse_ok"] for a in answers.values()))
