"""The persona card links the portrait with schema:image (relative IRI); none -> no link."""
from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest
from rdflib import Graph

from privpkg import portrait as P
from privpkg.card import check_card
from privpkg.generator.main import generate
from privpkg.namespaces import SCHEMA

_PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 16 + b"IEND\xaeB`\x82"
_KEY = "T12_IMG_KEY"


def _llm_cfg():
    spec = {"provider": "openai", "model": "m"}
    return {"writer_refiner": spec, "critic": spec, "max_tokens": {"story": 100},
            "image": {"provider": "openai", "model": "gpt-image-1", "api_key_env": _KEY}}


@pytest.fixture
def stub_image_client(monkeypatch):
    monkeypatch.setenv(_KEY, "stub")
    images = SimpleNamespace(generate=lambda **kw: SimpleNamespace(
        data=[SimpleNamespace(b64_json=base64.b64encode(_PNG).decode())], _request_id="r"))
    monkeypatch.setattr(P.PhotoBackend, "_default_client", lambda self: SimpleNamespace(images=images))


def _gen(out, portrait, cfg=None):
    generate(output_dir=out, count=1, use_llm_narrative=False, portrait=portrait,
             llm_config=cfg, per_persona_dirs=True)
    return next(out.glob("persona_*"))


def test_persona_card_links_portrait(tmp_path, stub_image_client):
    p_dir = _gen(tmp_path, "photo", _llm_cfg())
    assert (p_dir / "persona_portrait.png").is_file()
    card = p_dir / "persona_card.ttl"
    assert "<persona_portrait.png>" in card.read_text()   # relative IRI, no absolute path
    g = Graph().parse(str(card), format="turtle")
    imgs = list(g.objects(None, SCHEMA.image))
    assert len(imgs) == 1
    # resolves next to the card wherever the folder is moved
    assert str(imgs[0]).endswith("/" + p_dir.name + "/persona_portrait.png")
    assert check_card(card).conforms


def test_card_has_no_image_without_portrait(tmp_path):
    p_dir = _gen(tmp_path, "none")
    g = Graph().parse(str(p_dir / "persona_card.ttl"), format="turtle")
    assert (None, SCHEMA.image, None) not in g
