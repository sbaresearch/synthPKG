"""The front end uses relative URLs so it can be hosted under a sub-path."""
import re
from pathlib import Path

from fastapi.testclient import TestClient

from viewer.app import create_app

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
STATIC = Path(__file__).parent.parent / "viewer" / "static"


def test_index_has_no_absolute_urls():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert not re.search(r'(src|href)="/', html)


def test_static_js_has_no_absolute_urls():
    offenders = [
        p.name
        for p in STATIC.glob("*.js")
        if re.search(r"""["`]/portrait/""", p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_root_still_cache_busts():
    r = TestClient(create_app(FIXTURES)).get("/")
    assert 'src="static/main.js?v=' in r.text


def test_static_assets_resolve_from_root():
    assert TestClient(create_app(FIXTURES)).get("/static/main.js").status_code == 200
