"""An LLM run of generate() saves its story cache and trace, and --strict-offline replays them."""
import json

import pytest

from privpkg.generator import narrative as n
from privpkg.generator.main import LLMGenerationError, generate
from privpkg.llm import Completion
from privpkg.offline import strict_offline
from tests.test_azure_narrative import OK, bridge, offline_boundaries  # noqa: F401  (autouse fixture)


def test_llm_run_saves_cache_and_replays_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("CUSTOM_AZURE_KEY", "fake")
    calls = []

    def fake(spec, prompt, budget, **kw):
        calls.append(spec.deployment)
        return Completion(OK, 5, 7, "returned-model", "completed", {})

    monkeypatch.setattr(n, "complete", fake)
    kw = dict(count=1, seed=42, sensor_days=5, use_llm_narrative=True, llm_config=bridge(),
              llm_provider="azure", portrait="none")
    out = tmp_path / "out"
    generate(out, **kw)
    assert calls, "the fake writer was never called"
    cache = list((out / ".narrative_cache").glob("*.json"))
    assert cache, "an LLM run must keep its story cache in <out>/.narrative_cache"
    assert list((out / "llm_trace").rglob("*.json*"))

    calls.clear()
    out2 = tmp_path / "replay"
    out2.mkdir()
    for p in cache:
        (out2 / ".narrative_cache").mkdir(exist_ok=True)
        (out2 / ".narrative_cache" / p.name).write_bytes(p.read_bytes())
    monkeypatch.delenv("CUSTOM_AZURE_KEY")
    with strict_offline():
        generate(out2, strict_offline=True, **kw)
    assert calls == []


@pytest.mark.parametrize("status,body", [
    (404, "model_not_found: The model has been deprecated"),
    (401, "invalid_api_key"),
    (403, "forbidden"),
])
def test_api_error_stops_generation(tmp_path, monkeypatch, status, body):
    """4xx API errors of the configured LLM stop generation with a message instead of a rule-based fallback."""
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    import urllib.error

    def refuse(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, status, "err", {}, __import__("io").BytesIO(body.encode()))

    monkeypatch.setattr(n.urllib.request, "urlopen", refuse)
    with pytest.raises(LLMGenerationError, match=f"{status}.*{body.split(':')[0]}"):
        generate(tmp_path / "out", count=1, seed=42, sensor_days=5, use_llm_narrative=True,
                 llm_provider="openai", llm_model="some-model", portrait="none")


def test_placeholder_endpoint_stops_generation(tmp_path, monkeypatch):
    cfg = bridge()
    cfg["writer_refiner"] = {**cfg["writer_refiner"], "endpoint": "https://<your-resource>.services.ai.azure.com/openai/v1"}
    monkeypatch.setenv("CUSTOM_AZURE_KEY", "fake")
    with pytest.raises(LLMGenerationError, match="your-resource"):
        generate(tmp_path / "out", count=1, seed=42, sensor_days=5, use_llm_narrative=True,
                 llm_config=cfg, llm_provider="azure", portrait="none")


def test_cli_reports_llm_failure_and_exits_nonzero(monkeypatch, capsys):
    from privpkg import cli

    def boom(args):
        raise LLMGenerationError("LLM narrative generation failed for persona_001: 404 model_not_found")

    monkeypatch.setattr(cli, "cmd_generate", boom)
    monkeypatch.setattr("sys.argv", ["synthpkg", "generate", "-n", "1"])
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 1 and "model_not_found" in capsys.readouterr().err


def test_mixed_provider_example_config():
    """Azure narrative + OpenAI image: each block keeps its own provider and key variable."""
    from pathlib import Path
    from privpkg.llm import model_spec
    from privpkg.portrait import image_config_from_llm_config
    cfg = n.load_llm_config(Path(__file__).parents[1] / "examples" / "llm-config.azure-openai.example.json")
    for role in ("writer_refiner", "critic"):
        s = model_spec(cfg[role])
        assert s.provider == "azure" and s.key_env() == "AZURE_API_KEY"
    img = image_config_from_llm_config(cfg)
    assert img["provider"] == "openai" and img.get("api_key_env", "OPENAI_API_KEY") == "OPENAI_API_KEY"


def test_flat_generate_keeps_persona_card_for_viewer(tmp_path):
    """A flat `generate` output keeps <pid>/persona_card.ttl and the viewer reports the card as available."""
    from fastapi.testclient import TestClient
    from viewer.app import create_app
    out = tmp_path / "demo"
    with strict_offline():
        generate(out, count=1, seed=18, archetype="retiree", sensor_days=5, use_llm_narrative=False,
                 portrait="none")
    pid = next(p.name for p in out.glob("persona_*"))
    assert (out / pid / "persona_card.ttl").is_file()
    c = TestClient(create_app(out))
    c.post(f"/run/persona/{pid}")
    card = c.get(f"/persona/{pid}/card").json()
    assert card["available"] is True


def test_multi_persona_generate_cards_load_in_viewer(tmp_path):
    """-n 2: each persona keeps its card; loading the folder through the session API lists and shows both."""
    from fastapi.testclient import TestClient
    from viewer.app import create_app
    out = tmp_path / "demo"
    with strict_offline():
        generate(out, count=2, seed=18, archetype="retiree", sensor_days=5, use_llm_narrative=False, portrait="none")
    pids = sorted(p.name for p in out.glob("persona_*"))
    assert len(pids) == 2 and all((out / p / "persona_card.ttl").is_file() for p in pids)
    c = TestClient(create_app())
    assert c.post("/run", json={"path": str(out)}).status_code == 200
    assert sorted(p["id"] for p in c.get("/personas").json()) == pids
    for pid in pids:
        assert c.post(f"/run/persona/{pid}").status_code == 200
        assert c.get(f"/persona/{pid}/card").json()["available"] is True
