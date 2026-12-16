import base64
import dataclasses
from types import SimpleNamespace

import pytest

from privpkg import portrait as P
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator import narrative as n
from privpkg.generator.personas import PersonaFactory

_BASE = PersonaFactory(seed=7, locale_config=get_locale("AT"),
                       generation_config=DEFAULT_GEN_CONFIG).generate_batch(1)[0]
_PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 16 + b"IEND\xaeB`\x82"
_CFG = {"provider": "openai", "model": "img-model", "size": "512x512"}


def _persona(**over):
    return dataclasses.replace(_BASE, **over)


class _FakeImages:
    def __init__(self, fail=0):
        self.calls = []
        self.fail = fail

    def generate(self, **kw):
        self.calls.append(kw)
        if len(self.calls) <= self.fail:
            raise RuntimeError("boom")
        return SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(_PNG).decode())],
                               _request_id="req-123")


def _backend(fail=0, cfg=_CFG):
    images = _FakeImages(fail)
    fake = SimpleNamespace(images=images)
    return P.PhotoBackend(cfg, client_factory=lambda: fake), images


def test_photo_renders_png_from_fake_client():
    backend, images = _backend()
    p = _persona()
    data = backend.render(p)
    assert data.startswith(b"\x89PNG")
    assert backend.mode == "photo" and backend.model == "img-model"
    kw = images.calls[0]
    assert kw["prompt"] == P.portrait_prompt(p)
    assert kw["model"] == "img-model" and kw["size"] == "512x512"


def test_photo_retries_once_then_raises():
    backend, images = _backend(fail=5)
    with pytest.raises(P.PortraitError, match="failed twice"):
        backend.render(_persona())
    assert len(images.calls) == 2


def test_photo_retry_recovers():
    backend, images = _backend(fail=1)
    assert backend.render(_persona()).startswith(b"\x89PNG")
    assert len(images.calls) == 2


def test_non_png_payload_raises():
    images = SimpleNamespace(generate=lambda **kw: SimpleNamespace(
        data=[SimpleNamespace(b64_json=base64.b64encode(b"nope").decode())]))
    backend = P.PhotoBackend(_CFG, client_factory=lambda: SimpleNamespace(images=images))
    with pytest.raises(P.PortraitError):
        backend.render(_persona())


def test_photo_unconfigured_fails_fast():
    for cfg in (None, {"writer_refiner": "x"}):
        with pytest.raises(P.PortraitConfigError, match="image"):
            P.image_config_from_llm_config(cfg)


def test_image_config_returns_block():
    out = P.image_config_from_llm_config({"image": _CFG})
    assert out == {**_CFG, "api_key_env": "OPENAI_API_KEY"}


def test_missing_image_model_key_named():
    with pytest.raises(ValueError, match=r"image\.model"):
        P.image_config_from_llm_config({"image": {"provider": "openai"}})


def test_unknown_image_key_named():
    with pytest.raises(ValueError, match="colour"):
        P.validate_image_config({**_CFG, "colour": 1})


def test_azure_requires_endpoint():
    with pytest.raises(ValueError, match="endpoint"):
        P.validate_image_config({"provider": "azure", "model": "dep"})


def test_bad_provider_rejected():
    with pytest.raises(ValueError, match="provider"):
        P.validate_image_config({"provider": "x", "model": "m"})


def test_corrupt_cache_is_regenerated(tmp_path):
    backend, images = _backend()
    p = _persona()
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / f"{P.cache_key(backend, p, P.portrait_prompt(p))}.png").write_bytes(b"garbage")
    out = P.write_portrait(tmp_path, p, "photo", backend, cache)
    assert len(images.calls) == 1
    assert out.read_bytes() == _PNG
    cached = cache / f"{P.cache_key(backend, p, P.portrait_prompt(p))}.png"
    assert cached.read_bytes() == _PNG


def test_cache_hit_skips_render(tmp_path):
    backend, images = _backend()
    p = _persona()
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / f"{P.cache_key(backend, p, P.portrait_prompt(p))}.png").write_bytes(_PNG)
    P.write_portrait(tmp_path, p, "photo", backend, cache)
    assert images.calls == []


def test_failed_render_writes_no_cache(tmp_path):
    backend, _ = _backend(fail=5)
    cache = tmp_path / "cache"
    with pytest.raises(P.PortraitError):
        P.write_portrait(tmp_path, _persona(), "photo", backend, cache)
    assert not cache.exists() or not list(cache.iterdir())


def _llm_cfg(**extra):
    spec = {"provider": "openai", "model": "m"}
    return {"writer_refiner": spec, "critic": spec, "max_tokens": {"story": 100}, **extra}


def test_validate_llm_config_accepts_optional_image_block():
    assert "image" not in n.validate_llm_config(_llm_cfg())
    assert n.validate_llm_config(_llm_cfg(image=_CFG))["image"]["model"] == "img-model"
    with pytest.raises(ValueError):
        n.validate_llm_config(_llm_cfg(image={"provider": "openai"}))
    with pytest.raises(ValueError):
        n.validate_llm_config({k: v for k, v in _llm_cfg(image=_CFG).items() if k != "critic"})
    with pytest.raises(ValueError):
        n.validate_llm_config(_llm_cfg(bogus=1))


def test_truncated_cache_is_regenerated(tmp_path):
    backend, images = _backend()
    p = _persona()
    cache = tmp_path / "cache"
    cache.mkdir()
    cached = cache / f"{P.cache_key(backend, p, P.portrait_prompt(p))}.png"
    cached.write_bytes(_PNG[:20])  # valid signature, no IEND trailer
    out = P.write_portrait(tmp_path, p, "photo", backend, cache)
    assert len(images.calls) == 1
    assert out.read_bytes() == _PNG and cached.read_bytes() == _PNG
    assert not list(cache.glob("*.tmp"))


def test_truncated_payload_is_rejected():
    images = SimpleNamespace(generate=lambda **kw: SimpleNamespace(
        data=[SimpleNamespace(b64_json=base64.b64encode(_PNG[:20]).decode())]))
    backend = P.PhotoBackend(_CFG, client_factory=lambda: SimpleNamespace(images=images))
    with pytest.raises(P.PortraitError):
        backend.render(_persona())


def test_missing_b64_json_gives_clear_error():
    images = SimpleNamespace(generate=lambda **kw: SimpleNamespace(
        data=[SimpleNamespace(b64_json=None)]))
    backend = P.PhotoBackend(_CFG, client_factory=lambda: SimpleNamespace(images=images))
    with pytest.raises(P.PortraitError, match="b64_json"):
        backend.render(_persona())


def test_photo_sidecar_records_prompt_model_request_id(tmp_path):
    import json
    backend, _ = _backend()
    p = _persona()
    cache = tmp_path / "cache"
    P.write_portrait(tmp_path, p, "photo", backend, cache)
    side = json.loads((tmp_path / "persona_portrait.json").read_text())
    assert side == {"backend": "photo", "model": "img-model", "size": "512x512",
                    "prompt": P.portrait_prompt(p), "prompt_version": P.PORTRAIT_PROMPT_VERSION,
                    "cache_key": P.cache_key(backend, p, P.portrait_prompt(p)),
                    "request_id": "req-123", "from_cache": False}
    P.write_portrait(tmp_path, p, "photo", backend, cache)
    side = json.loads((tmp_path / "persona_portrait.json").read_text())
    assert side["from_cache"] is True and side["request_id"] is None


def test_photo_usage_line_logged_only_when_rendered(tmp_path, monkeypatch):
    import json
    log = tmp_path / "usage.jsonl"
    monkeypatch.setenv("SYNTHPKG_USAGE_LOG", str(log))
    backend, _ = _backend()
    cache = tmp_path / "cache"
    P.write_portrait(tmp_path, _persona(), "photo", backend, cache)
    P.write_portrait(tmp_path, _persona(), "photo", backend, cache)  # cache hit
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["role"] == "image" and rows[0]["model"] == "img-model"
    assert rows[0]["images"] == 1 and rows[0]["size"] == "512x512"


def test_credential_error_is_portrait_config_error(monkeypatch):
    monkeypatch.delenv("MY_IMG_KEY", raising=False)
    backend = P.PhotoBackend({"provider": "openai", "model": "m", "api_key_env": "MY_IMG_KEY"})
    with pytest.raises(P.PortraitConfigError, match="MY_IMG_KEY"):
        backend.render(_persona())


def test_missing_credential_named(monkeypatch):
    monkeypatch.delenv("MY_IMG_KEY", raising=False)

    def no_import():
        raise AssertionError("openai imported before credential check")

    monkeypatch.setattr(P, "_import_openai", no_import)
    backend = P.PhotoBackend({"provider": "openai", "model": "m", "api_key_env": "MY_IMG_KEY"})
    with pytest.raises(ValueError, match="MY_IMG_KEY"):
        backend.render(_persona())


def test_strict_offline_empty_portrait_cache_fails_naming_persona(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNTHPKG_REQUIRE_STORY_CACHE", "1")
    backend, images = _backend()
    p = _persona()
    with pytest.raises(P.PortraitError, match=p.name):
        P.write_portrait(tmp_path, p, "photo", backend, tmp_path / ".portrait_cache")
    assert images.calls == [] and not (tmp_path / "persona_portrait.png").exists()


def test_placeholder_endpoint_fails_fast_before_any_client(monkeypatch):
    monkeypatch.setenv("IMG_KEY", "k")
    cfg = {"provider": "azure", "model": "m", "size": "512x512", "api_key_env": "IMG_KEY",
           "endpoint": "https://<your-resource>.openai.azure.com"}
    monkeypatch.setattr(P, "_import_openai", lambda: pytest.fail("client must not be created"))
    with pytest.raises(ValueError, match="Replace <your-resource>"):
        P.PhotoBackend(cfg).render(_persona())


def test_openai_image_without_endpoint_does_not_raise(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    created = []
    monkeypatch.setattr(P, "_import_openai",
                        lambda: SimpleNamespace(OpenAI=lambda api_key: created.append(api_key) or "client"))
    assert P.PhotoBackend({"provider": "openai", "model": "m"})._default_client() == "client"
    assert created == ["k"]


def test_openai_example_config_loads():
    from privpkg.generator.narrative import load_llm_config
    cfg = load_llm_config("examples/llm-config.openai.example.json")
    assert P.validate_image_config(P.image_config_from_llm_config(cfg))["provider"] == "openai"
