"""The shared layout loader: builder dirs (persona.nq) and the extracted release archive give the same graphs,
and the evaluators resolve collections / persona dirs / background through it."""
from __future__ import annotations

import json
import shutil

import pytest

from experiments.eswc import describe
from experiments.eswc import qa_benchmark as Q
from experiments.eswc import variants as V
from experiments.eswc.lib import layout as L
from privpkg.namespaces import NAMED_GRAPHS

from tests.eswc.conftest import _persona


@pytest.fixture
def both(tmp_path):
    """The same two personas as a builder collection (persona.nq) and as an extracted archive."""
    build, arch = tmp_path / "collections", tmp_path / "arch"
    for grp, n in (("AT_retiree", 3), ("DE_student", 5)):
        _persona(build / "synthpkg-60" / grp, "persona_001", n)
        (build / "synthpkg-60" / grp / "background_kg.ttl").write_text("<http://x/o> <http://x/p> <http://x/b> .\n")
        d = arch / "dataset" / "synthpkg-60" / grp
        shutil.copytree(build / "synthpkg-60" / grp / "persona_001", d / "persona_001")
        (d / "persona_001" / "persona.nq").unlink()
        ann = L.load_persona_dataset(build / "synthpkg-60" / grp / "persona_001", background=False)
        ann.graph(NAMED_GRAPHS["benchmark_annotations"]).serialize(d / "persona_001" / "benchmark_annotations.ttl", format="turtle")
        shutil.copy(build / "synthpkg-60" / grp / "background_kg.ttl", d / "background_kg.ttl")
        g = arch / "benchmark" / "er_gold" / grp / "persona_001"
        g.mkdir(parents=True)
        (g / "gold.json").write_text(json.dumps({}))
        (g / "observed_pkg.r000.ttl").write_text("")
    return build, arch


def _quads(ds):
    return {g.identifier: sorted(map(str, g)) for g in ds.graphs() if len(g)}


def test_archive_detection_and_collection_dirs(both):
    build, arch = both
    assert L.is_archive(arch) and not L.is_archive(build)
    assert L.collection_dir(build, "synthpkg-60") == build / "synthpkg-60"
    assert L.collection_dir(arch, "synthpkg-60") == arch / "dataset" / "synthpkg-60"
    assert L.collection_dir(arch, "synthpkg-60-alias") == arch / "benchmark" / "er_gold"
    with pytest.raises(SystemExit):
        L.collection_dir(arch, "synthpkg-2")


def test_persona_dirs_agree_across_layouts(both):
    build, arch = both
    b = [(g, p.name) for _, g, p in L.persona_dirs(build / "synthpkg-60")]
    a = [(g, p.name) for _, g, p in L.persona_dirs(L.collection_dir(arch, "synthpkg-60"))]
    assert b == a == [("AT_retiree", "persona_001"), ("DE_student", "persona_001")]
    assert describe.persona_dirs is L.persona_dirs
    assert [(g, p.name) for _, g, p in L.persona_dirs(L.collection_dir(arch, "synthpkg-60-alias"))] == a


def test_loader_returns_same_named_graphs_in_both_layouts(both):
    build, arch = both
    for grp in ("AT_retiree", "DE_student"):
        b = L.load_persona_dataset(build / "synthpkg-60" / grp / "persona_001")
        a = L.load_persona_dataset(arch / "dataset" / "synthpkg-60" / grp / "persona_001")
        assert _quads(a) == _quads(b)
        assert L.BACKGROUND_GRAPH in {str(i) for i in _quads(a)}
    nobg = L.load_persona_dataset(arch / "dataset" / "synthpkg-60" / "AT_retiree" / "persona_001", background=False)
    assert L.BACKGROUND_GRAPH not in {str(i) for i in _quads(nobg)}


def test_loader_accepts_a_nq_file_and_fails_fast_on_missing_graphs(both, tmp_path):
    build, arch = both
    ds = L.load_persona_dataset(build / "synthpkg-60" / "AT_retiree" / "persona_001" / "persona.nq", background=False)
    assert len(ds.graph(NAMED_GRAPHS["observed_pkg"])) == 6
    (arch / "dataset" / "synthpkg-60" / "AT_retiree" / "persona_001" / "private_truth.ttl").unlink()
    with pytest.raises(FileNotFoundError, match="private_truth.ttl"):
        L.load_persona_dataset(arch / "dataset" / "synthpkg-60" / "AT_retiree" / "persona_001")


def test_evaluators_resolve_through_the_archive(both):
    build, arch = both
    keys = [V.persona_key(p) for p in V.select_persona_dirs(arch, "synthpkg-60", "all")]
    assert keys == ["AT_retiree/persona_001", "DE_student/persona_001"]
    assert Q.source_of(arch / "benchmark" / "qa" / keys[0], arch) == arch / "dataset" / "synthpkg-60" / keys[0]
    er = V.select_persona_dirs(arch, "synthpkg-60-alias", "all")
    assert [p.parent.parent.name for p in er] == ["er_gold", "er_gold"]
    ds = Q._gold.__wrapped__  # the cached gold reads the persona through the same loader
    assert callable(ds)
