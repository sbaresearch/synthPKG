"""Per-persona record of every LLM prompt and response.

``trace_scope(dir)`` marks the directory the current persona writes to; ``trace_round(n)``
marks the refine round; ``record(...)`` writes one numbered JSON file plus one ``index.jsonl``
line. Both markers are context-local, so parallel personas never mix. Outside a scope (or when
disabled by ``SYNTHPKG_LLM_TRACE=0``) ``record`` does nothing.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import threading
from pathlib import Path

logger = logging.getLogger(__name__)
ENV_FLAG = "SYNTHPKG_LLM_TRACE"
INDEX_NAME = "index.jsonl"
_ROLE_FILE = {"narrative_judge": "judge"}
_SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD")

_scope: contextvars.ContextVar = contextvars.ContextVar("llm_trace_scope", default=None)
_round: contextvars.ContextVar = contextvars.ContextVar("llm_trace_round", default=None)
_lock = threading.Lock()


class _Scope:
    def __init__(self, directory: Path):
        self.directory = directory
        self.seq = 0


def enabled_by_env() -> bool:
    return os.environ.get(ENV_FLAG, "1").strip() != "0"


@contextlib.contextmanager
def trace_scope(directory, enabled: bool = True):
    """Record calls made inside the block under ``directory`` (created on first record)."""
    token = _scope.set(_Scope(Path(directory)) if enabled and enabled_by_env() else None)
    try:
        yield
    finally:
        _scope.reset(token)


@contextlib.contextmanager
def trace_round(n: int):
    token = _round.set(n)
    try:
        yield
    finally:
        _round.reset(token)


def _secrets() -> list[str]:
    return [v for k, v in os.environ.items()
            if len(v) >= 8 and any(m in k.upper() for m in _SECRET_MARKERS)]


def _redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        text = text.replace(secret, "[redacted]")
    return text


def record(role: str, *args, **kwargs) -> Path | None:
    """Write one trace file; returns its path, or None when tracing is off or failed.

    Never raises: a trace failure (disk, serialisation) is one warning and generation goes on.
    """
    try:
        return _record(role, *args, **kwargs)
    except Exception as exc:
        logger.warning("llm_trace: could not record %s call: %s", role, exc)
        return None


def _record(role: str, system: str | None, prompt: str | None, response: str | None, *,
           model_spec: dict | None = None, model_id: str | None = None,
           tokens_in: int | None = None, tokens_out: int | None = None,
           finish_reason: str | None = None, max_tokens: int | None = None,
           cached: bool = False, error: str | None = None, **extra) -> Path | None:
    scope = _scope.get()
    if scope is None:
        return None
    round_n = _round.get()
    secrets = _secrets()
    with _lock:
        scope.seq += 1
        seq = scope.seq
        name = f"{seq:02d}_{_ROLE_FILE.get(role, role)}" + (f"_round{round_n}" if round_n else "") + ".json"
        entry = {"seq": seq, "role": role, "round": round_n, "model_spec": model_spec,
                 "model_id": model_id, "max_tokens": max_tokens, "tokens_in": tokens_in,
                 "tokens_out": tokens_out, "finish_reason": finish_reason, "cached": cached,
                 "error": error, "system": system, "prompt": prompt, "response": response, **extra}
        scope.directory.mkdir(parents=True, exist_ok=True)
        if seq == 1:  # a re-run replaces the previous trace instead of appending to it
            for old in (*scope.directory.glob("[0-9][0-9]_*.json"), scope.directory / INDEX_NAME):
                old.unlink(missing_ok=True)
        text = _redact(json.dumps(entry, ensure_ascii=False, indent=2) + "\n", secrets)
        path = scope.directory / name
        path.write_text(text, encoding="utf-8")
        index = {"seq": seq, "role": role, "round": round_n,
                 "model": model_id or (model_spec or {}).get("model"),
                 "tokens_in": tokens_in, "tokens_out": tokens_out, "cached": cached,
                 "file": name, "error": error}
        with open(scope.directory / INDEX_NAME, "a", encoding="utf-8") as fh:
            fh.write(_redact(json.dumps(index, ensure_ascii=False), secrets) + "\n")
    return path
