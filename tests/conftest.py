"""Suite-wide guard: tests must never make live LLM calls.

Every generator code path has a deterministic offline fallback that engages
when no API key is present. Ambient ANTHROPIC_API_KEY / OPENAI_API_KEY in the
developer's shell would silently flip cache-miss paths into live (paid,
nondeterministic) API calls — which also breaks the reproducibility tests,
since two live responses differ. Strip the keys for the whole test session.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session", autouse=True)
def _osm_cache_for_mini():
    """A fresh clone has no .osm_cache: install the shipped Mini-city geodata once so generator tests run
    offline. Tests that need other cities skip via `needs_osm_city`/network failure handling."""
    from scripts import reproduce
    try:
        reproduce.ensure_osm_cache(REPO)
    except reproduce.ReproductionError:
        pass  # no shipped assets: city-dependent tests skip themselves


_CACHE_TAG = re.compile(r"\[osm cache: ([^\]]+)\]")


def osm_geodata_missing(message: str, cache_dir: Path | None = None) -> bool:
    """True only when an "OSM grounding failed" error is due to absent geodata: the message names the
    city cache files it needed (`[osm cache: <City>_<CC>.pkl, ...]`) and at least one is not in .osm_cache.
    If every named cache is present, the failure is a real regression and must stay a failure."""
    if "OSM grounding failed" not in message:
        return False
    m = _CACHE_TAG.search(message)
    if not m:
        return False
    cache_dir = cache_dir or REPO / ".osm_cache"
    return any(not (cache_dir / n.strip()).is_file() for n in m.group(1).split(","))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """A fresh clone ships geodata for the Mini cities only. A test that needs another city fails with
    "OSM grounding failed" when that city's cache is absent: report that as a skip. Tests marked
    `strict_osm` (own offline cache) and failures with the cache present are never skipped."""
    outcome = yield
    rep = outcome.get_result()
    if (rep.failed and call.excinfo is not None and not item.get_closest_marker("strict_osm")
            and osm_geodata_missing(str(call.excinfo.value))):
        rep.outcome = "skipped"
        rep.longrepr = (str(item.path), item.location[1] or 0,
                        "Skipped: needs OSM geodata for a city missing from .osm_cache")


@pytest.fixture(autouse=True)
def _no_live_llm_calls(request, monkeypatch):
    monkeypatch.setenv("SYNTHPKG_NO_DOTENV", "1")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # an in-process --strict-offline build sets this for the process; unset it after each test so a later
    # test in the same worker does not demand a story cache (order-dependent StoryCacheMiss)
    monkeypatch.delenv("SYNTHPKG_REQUIRE_STORY_CACHE", raising=False)
    # Strict by default: a commuter without workplace coordinates is an error, so
    # release-path tests (run against the populated .osm_cache) cannot silently
    # accept a coordinate-less persona. Only tests that genuinely run without OSM
    # data opt out with @pytest.mark.no_osm.
    if request.node.get_closest_marker("no_osm"):
        monkeypatch.setenv("SYNTHPKG_ALLOW_NO_OSM", "1")
    else:
        monkeypatch.delenv("SYNTHPKG_ALLOW_NO_OSM", raising=False)


def results_csv(name: str):
    """Destination for a study CSV emitted by the suite.

    ``results/paper/*.csv`` are release artifacts. A routine ``pytest tests/``
    must not silently overwrite them — that makes a test run indistinguishable
    from a deliberate regeneration in ``git status``. Set
    ``SYNTHPKG_WRITE_RESULTS=1`` to regenerate them on purpose; otherwise the
    rows land in a temp directory and the assertions run exactly as before.
    """
    import os
    import tempfile
    from pathlib import Path

    tracked = Path(__file__).resolve().parents[1] / "results" / "paper" / name
    if os.environ.get("SYNTHPKG_WRITE_RESULTS") == "1":
        return tracked
    return Path(tempfile.gettempdir()) / "synthpkg-test-results" / name


_FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(scope="session")
def viewer_run(tmp_path_factory) -> Path:
    """A run folder in the <run>/out/persona_* layout built from the flat viewer fixture."""
    flat = _FIXTURES / "viewer"
    small = _FIXTURES / "viewer_run"
    run = tmp_path_factory.mktemp("run")
    out = run / "out"
    persona = out / "persona_001"
    persona.mkdir(parents=True)
    shutil.copy(small / "llm-config.json", run / "llm-config.json")
    shutil.copy(flat / "background_kg.ttl", out / "background_kg.ttl")
    for name in ("persona_card.ttl", "persona_portrait.json", "persona_portrait.png"):
        shutil.copy(small / name, persona / name)
    for name in ("observed_pkg.ttl", "source_projection.ttl"):
        shutil.copy(flat / name, persona / name)
    shutil.copy(flat / "dataset.nq", persona / "persona.nq")
    private = flat / "private_truth.ttl"
    extra = small / "private_extra.ttl"
    text = private.read_text(encoding="utf-8")
    if extra.is_file():
        text += "\n" + extra.read_text(encoding="utf-8")
    (persona / "private_truth.ttl").write_text(text, encoding="utf-8")
    return run


@pytest.fixture(scope="session")
def on_r42():
    """(state, cg) shared fixture. READ-ONLY: shared across the session; never mutate - copy first."""
    from tests.grounding_helpers import on_r42 as f
    return f()


@pytest.fixture(scope="session")
def off_r42():
    """(state, cg) shared fixture. READ-ONLY: shared across the session; never mutate - copy first."""
    from tests.grounding_helpers import off_r42 as f
    return f()


@pytest.fixture(scope="session")
def on_p42():
    """(state, cg) shared fixture. READ-ONLY: shared across the session; never mutate - copy first."""
    from tests.grounding_helpers import on_p42 as f
    return f()


@pytest.fixture(scope="session")
def off_p42():
    """(state, cg) shared fixture. READ-ONLY: shared across the session; never mutate - copy first."""
    from tests.grounding_helpers import off_p42 as f
    return f()


@pytest.fixture(autouse=True)
def _writer_fact_echo(request, monkeypatch):
    """Fake writers in the suite return fixed payloads without a persona-specific fact_check echo; the
    echo check is exercised by tests marked `fact_echo` (tests/test_persona_facts.py)."""
    if not request.node.get_closest_marker("fact_echo"):
        from privpkg.generator import narrative
        monkeypatch.setattr(narrative, "_check_facts", lambda raw, facts: None)
