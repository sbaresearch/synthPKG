"""Answerer LLM client: one model spec, a disk cache keyed by (spec, prompt, budget), retries on empty text."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from privpkg.llm import Completion, CompletionError, ModelSpec, complete as shared_complete

PROMPT_VERSION = "v1"  # bump to invalidate every cached completion


class LLMError(RuntimeError):
    """A failed call; ``response`` preserves usage when the provider billed an invalid output."""

    def __init__(self, message: str, response=None):
        super().__init__(message)
        self.response = response


@dataclass
class LLMResponse:
    text: str
    tokens_in: int
    tokens_out: int
    model: str
    cached: bool


class LLMClient:
    def __init__(self, spec: ModelSpec, cache_dir: Path, transport=None):
        self.spec = spec
        self.cache_dir = Path(cache_dir)
        self.transport = transport or shared_complete

    def _path(self, prompt: str, max_tokens: int) -> Path:
        raw = json.dumps([self.spec.safe_dict(), prompt, max_tokens, PROMPT_VERSION], sort_keys=True)
        return self.cache_dir / f"{hashlib.sha256(raw.encode()).hexdigest()}.json"

    def complete(self, role: str, prompt: str, *, max_tokens: int = 1024) -> LLMResponse:
        path = self._path(prompt, max_tokens)
        if path.exists():
            d = json.loads(path.read_text())
            return LLMResponse(d["text"], d["tokens_in"], d["tokens_out"], d["model"], cached=True)
        try:
            result = self.transport(self.spec, prompt, max_tokens)
            if not result.text.strip():  # truncated or filtered: retry once, never cache empty text
                result = self.transport(self.spec, prompt, max_tokens)
        except CompletionError as exc:
            c = exc.completion
            raise LLMError(str(exc), LLMResponse(c.text, c.input_tokens or 0, c.output_tokens or 0, c.model,
                                                 cached=False)) from exc
        if not result.text.strip():
            raise LLMError(f"empty completion ({self.spec.model})")
        resp = LLMResponse(result.text, result.input_tokens or 0, result.output_tokens or 0, result.model,
                           cached=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")  # atomic for parallel readers
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump({"text": resp.text, "tokens_in": resp.tokens_in, "tokens_out": resp.tokens_out,
                           "model": resp.model}, fh)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return resp
