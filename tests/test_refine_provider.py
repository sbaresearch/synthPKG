"""Regression: the writer provider/model given to generate() must reach biography + refinement."""
from __future__ import annotations

import io
import json
import urllib.request
import warnings

from privpkg.generator.main import generate
from tests.test_realism import _valid_story_payload, valid_behaviour_block


def test_writer_provider_reaches_biography_and_refinement(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    seen = []
    story = {**_valid_story_payload(), "behaviour": valid_behaviour_block()}  # writers must supply it

    class _Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(request, timeout=None):
        seen.append((request.full_url, json.loads(request.data.decode("utf-8"))))
        return _Resp(json.dumps({"output_text": json.dumps(story), "status": "completed"}).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with warnings.catch_warnings(record=True) as warned:
        warnings.simplefilter("always")
        generate(tmp_path / "out", count=1, seed=42, sensor_days=5, cache_dir=tmp_path / "c",
                 refine_iters=1, llm_provider="openai", llm_model="gpt-5-mini")
    assert not any("ANTHROPIC_API_KEY" in str(w.message) for w in warned)
    models = [p["model"] for _, p in seen]
    assert models.count("gpt-5-mini") >= 2          # biography + refinement; the rest is the (gpt-4o) judge
    assert set(models) <= {"gpt-5-mini", "gpt-4o"}
    assert all(url == "https://api.openai.com/v1/responses" for url, _ in seen)
