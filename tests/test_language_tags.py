"""All free text is English: lang-tagged literals are @en and prompts demand English."""
import tempfile
from pathlib import Path

import pytest
from rdflib import Graph, Literal

from privpkg.generator import narrative
from privpkg.generator.lifestyle import add_affiliation_private_truth
from privpkg.generator.main import generate


@pytest.fixture(scope="module")
def smoke_graph():
    with tempfile.TemporaryDirectory() as tmp:
        yield generate(Path(tmp), count=5, seed=42, use_llm_narrative=False,
                       sensor_days=7, workers=1)


def test_all_literals_english_tagged(smoke_graph):
    langs = {o.language for _, _, o, *_ in smoke_graph.quads((None, None, None, None))
             if isinstance(o, Literal) and o.language}
    assert langs, "smoke graph has no lang-tagged literals"
    assert langs <= {"en"}, langs


def test_political_affiliation_tagged_en():
    class P:
        id = "p1"
        political_affiliation = "SPD"
        religious_affiliation = None
    g = Graph()
    add_affiliation_private_truth(g, P())
    langs = {o.language for _, _, o in g if isinstance(o, Literal) and o.language}
    assert langs == {"en"}


@pytest.mark.parametrize("name", ["_SYSTEM", "_SYSTEM_REALISM", "_SYSTEM_BIOGRAPHY",
                                  "_SYSTEM_REFINEMENT"])
def test_prompt_requires_english(name):
    text = getattr(narrative, name)
    assert "ALL TEXT IN ENGLISH" in text
    assert "names" in text.split("ALL TEXT IN ENGLISH", 1)[1][:600].lower()


@pytest.mark.parametrize("name", ["_SYSTEM", "_SYSTEM_REALISM", "_SYSTEM_BIOGRAPHY",
                                  "_SYSTEM_REFINEMENT"])
def test_prompt_version_covers_every_prompt(monkeypatch, name):
    before = narrative._prompt_version()
    monkeypatch.setattr(narrative, name, getattr(narrative, name) + " x")
    assert narrative._prompt_version() != before


@pytest.mark.parametrize("fn", ["generate_biography", "generate_refinement"])
def test_biography_refinement_cache_keys_use_prompt_version(fn):
    import inspect
    assert "_prompt_version()" in inspect.getsource(getattr(narrative, fn))
