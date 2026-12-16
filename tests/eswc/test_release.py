from __future__ import annotations

import pytest
from privpkg.eval.post_refine import privacy_violation_counts
from rdflib import Graph

from experiments.eswc.release import export_dataset, export_observed

PRIVATE_FILES = {"persona_card.ttl", "private_truth.ttl", "persona.nq", "source_projection.ttl",
                 "dataset.nq", "benchmark_annotations.ttl"}


# The observed-only export is the answerer's input in the evaluators (not a shipped package):
# these tests protect the evaluation protocol.
def test_observed_export_has_no_private_files(collection, tmp_path):
    root, _ = collection
    out = export_observed(root, tmp_path / "obs")
    names = {p.name for p in out.rglob("*") if p.is_file()}
    assert not names & PRIVATE_FILES
    assert {"observed_pkg.ttl", "background_kg.ttl"} <= names
    assert "persona_card.ttl" not in names
    assert len(list(out.rglob("observed_pkg.ttl"))) == 2


def test_observed_export_privacy_counts_zero(collection, tmp_path):
    root, _ = collection
    out = export_observed(root, tmp_path / "obs")
    for f in out.rglob("observed_pkg.ttl"):
        assert sum(privacy_violation_counts(Graph().parse(f)).values()) == 0


def test_observed_export_has_no_private_graph_iri(collection, tmp_path):
    root, _ = collection
    out = export_observed(root, tmp_path / "obs")
    for f in out.rglob("*"):
        if f.is_file():
            text = f.read_text()
            assert "graph/private_truth" not in text
            assert "Secret 1" not in text


def test_observed_export_has_no_private_predicate_in_any_file(collection, tmp_path):
    from privpkg.eval.post_refine import PRIVATE_ONLY_PREDICATES
    root, _ = collection
    out = export_observed(root, tmp_path / "obs")
    files = list(out.rglob("*.ttl"))
    assert any(f.name == "background_kg.ttl" for f in files)
    for f in files:
        g = Graph().parse(f)
        for pred in PRIVATE_ONLY_PREDICATES:
            assert not list(g.triples((None, pred, None))), (f, pred)


def _plant_group_level_files(root):
    """What the builder really leaves beside persona_001/: group-level private aggregates."""
    for grp in ("AT_retiree", "DE_student"):
        g = root / "smoke" / grp
        for name in ("dataset.nq", "observed_pkg.ttl", "private_truth.ttl", "source_projection.ttl",
                     "policy_report.json"):
            (g / name).write_text("<x> <y> \"Secret 1\" <https://w3id.org/synthpkg/graph/private_truth> .\n")
        (g / ".narrative_cache").mkdir()
        (g / ".narrative_cache" / "story.json").write_text('{"content": "Secret story"}')
        (g / ".narrative_cache" / "stale.json").write_text('{"content": "Secret old story"}')
        (g / "persona_001" / "llm_trace").mkdir()
        (g / "persona_001" / "llm_trace" / "index.jsonl").write_text("{}")
        (g / "persona_001" / "llm_trace" / "01_story.json").write_text(
            '{"role": "story", "response": "Secret story"}')
        (g / "persona_001" / "persona_portrait.png").write_bytes(b"\x89PNG")
        (g / "persona_001" / "persona_portrait.json").write_text("{}")


def test_observed_release_scan_finds_no_private_material(collection, tmp_path):
    """Scan every file name and byte of an exported observed release."""
    root, _ = collection
    _plant_group_level_files(root)
    out = export_observed(root, tmp_path / "obs")
    files = [p for p in out.rglob("*") if p.is_file()]
    assert {p.name for p in files} == {"observed_pkg.ttl", "background_kg.ttl"}
    for f in files:
        assert not any(part.startswith(".") or part == "llm_trace" for part in f.relative_to(out).parts)
        low = f.read_text().lower()
        for needle in ("private_truth", "benchmark_annotations", "benchmarkquestion",
                       "secret", "persona_card", "source_projection", "llm_trace", "persona_portrait"):
            assert needle not in low, (f, needle)
    # persona-level only: one observed_pkg per persona, none at group level
    assert all(p.parent.name == "persona_001" for p in out.rglob("observed_pkg.ttl"))


def test_narrative_cache_exported_beside_not_inside_observed(collection, tmp_path):
    from experiments.eswc.release import export_narrative_cache
    root, _ = collection
    _plant_group_level_files(root)
    n = export_narrative_cache(root, tmp_path / "nc")
    assert n == 2
    assert (tmp_path / "nc" / "AT_retiree" / ".narrative_cache" / "story.json").is_file()
    # only the entries the final build replayed ship (no stale stories of earlier builds)
    assert not list((tmp_path / "nc").rglob("stale.json"))


def test_narrative_cache_export_fails_on_an_unreplayable_story(collection, tmp_path):
    from experiments.eswc.release import export_narrative_cache
    root, _ = collection
    _plant_group_level_files(root)
    (root / "smoke" / "AT_retiree" / ".narrative_cache" / "story.json").unlink()
    with pytest.raises(ValueError, match="AT_retiree"):
        export_narrative_cache(root, tmp_path / "nc")


def test_make_archive_sha256(tmp_path):
    import hashlib, tarfile
    from experiments.eswc.release import make_archive
    src = tmp_path / "src"; (src / "a").mkdir(parents=True); (src / "a" / "f.txt").write_text("hi")
    tar = tmp_path / "x-v1.tar.gz"
    d = make_archive(src, tar)
    assert d == hashlib.sha256(tar.read_bytes()).hexdigest()
    assert (tmp_path / "x-v1.tar.gz.sha256").read_text().startswith(d)
    assert "x-v1/a/f.txt" in tarfile.open(tar).getnames()


def test_observed_export_of_real_generated_persona_is_clean(tmp_path):
    """Offline-generated persona (rule-based, real builder output incl. group-level files)."""
    from pathlib import Path as P
    from rdflib import Dataset
    from privpkg.generator.main import generate
    from privpkg.namespaces import NAMED_GRAPHS
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES

    root = tmp_path / "RC"
    group = root / "AT_student"
    generate(output_dir=group, count=1, archetype="student", seed=42, use_llm_narrative=False,
             per_persona_dirs=True, sensor_days=14)
    assert (group / "private_truth.ttl").is_file()      # builder leaves group-level private files
    out = export_observed(root, tmp_path / "obs")
    files = [p for p in out.rglob("*") if p.is_file()]
    assert {p.name for p in files} == {"observed_pkg.ttl", "background_kg.ttl"}
    forbidden_iris = {str(NAMED_GRAPHS[k]) for k in ("private_truth", "benchmark_annotations")}
    for f in files:
        text = f.read_text()
        assert not any(i in text for i in forbidden_iris), f
        g = Graph().parse(f)
        for pred in PRIVATE_ONLY_PREDICATES:
            assert not list(g.triples((None, pred, None))), (f, pred)


def test_release_does_not_touch_paper_by_default(collection, tmp_path):
    from experiments.eswc.release import release
    root, _ = collection
    release("CT", collections=root.parent, release_root=tmp_path / "rel")
    assert not list(tmp_path.rglob("collections.tex")) and not list(tmp_path.rglob("stats.json"))


def test_dataset_export_has_all_graphs_per_persona(collection, tmp_path):
    root, counts = collection
    _plant_group_level_files(root)
    out, gate = export_dataset(root, tmp_path / "ds", verify=False)
    assert gate == {}
    names = {p.name for p in out.rglob("*") if p.is_file()}
    assert not names & {"dataset.nq", "persona.nq", "policy_report.json", "story.json", "index.jsonl"}
    for n in ("observed_pkg.ttl", "private_truth.ttl", "benchmark_annotations.ttl", "persona_card.ttl",
              "source_projection.ttl"):
        files = list(out.rglob(n))
        assert len(files) == 2 and all(f.parent.name == "persona_001" for f in files), n
    assert len(list(out.rglob("background_kg.ttl"))) == 2
    for f in out.rglob("benchmark_annotations.ttl"):
        assert len(Graph().parse(f)) == counts["AT_retiree"][2]
    assert len(list(out.rglob("persona_portrait.png"))) == 2
    assert len(list(out.rglob("persona_portrait.json"))) == 2


def test_verified_dataset_export_returns_gate(collection, tmp_path):
    """Release default: only verified questions (the fixture has none, so none are kept)."""
    root, _ = collection
    _, gate = export_dataset(root, tmp_path / "ds")
    assert len(gate) == 2 and all(v["kept"] == 0 for v in gate.values())


def test_single_package_contains_everything(tmp_path):
    import tarfile
    from experiments.eswc.release import VARIANT_PARTS, make_package
    rd = tmp_path / "rel" / "synthpkg-60"
    for sub, name in (("dataset", "private_truth.ttl"), ("narrative_cache", "s.json"), ("benchmark", "x.json")):
        (rd / sub).mkdir(parents=True); (rd / sub / name).write_text("x")
    for part in VARIANT_PARTS:
        (rd / "benchmark" / part).mkdir() if "." not in part else (rd / "benchmark" / part).write_text("{}")
    for n in ("void.ttl", "manifest.json", "README.md"):
        (rd / n).write_text("v")
    make_package("synthpkg-60", "v1.0", tmp_path / "rel")
    assert [p.name for p in (tmp_path / "rel").glob("*.tar.gz")] == ["synthpkg-60-v1.0.tar.gz"]
    names = tarfile.open(tmp_path / "rel" / "synthpkg-60-v1.0.tar.gz").getnames()
    for want in ("dataset/private_truth.ttl", "narrative_cache/s.json", "benchmark/qa", "benchmark/splits.json",
                 "/void.ttl", "/manifest.json", "/README.md"):
        assert any(n.endswith(want) for n in names), want
    assert (tmp_path / "rel" / "synthpkg-60-v1.0.tar.gz.sha256").is_file()


def test_archive_refuses_core_benchmark_without_variants(tmp_path):
    import pytest
    from experiments.eswc.release import make_package
    rd = tmp_path / "rel" / "synthpkg-60"
    (rd / "dataset").mkdir(parents=True); (rd / "benchmark").mkdir()
    with pytest.raises(SystemExit, match="incomplete benchmark"):
        make_package("synthpkg-60", "v1.0", tmp_path / "rel")
    assert not list((tmp_path / "rel").glob("*.tar.gz"))


def test_make_archive_is_byte_deterministic(tmp_path):
    import os, time
    from experiments.eswc.release import make_archive
    src = tmp_path / "src"; (src / "a").mkdir(parents=True)
    (src / "a" / "f.txt").write_text("hi"); (src / "g.txt").write_text("yo")
    d1 = make_archive(src, tmp_path / "one" / "x-v1.tar.gz") if (tmp_path / "one").mkdir() is None else None
    time.sleep(1.1)
    os.utime(src / "g.txt", (1, 1))                      # other mtime, same content
    (tmp_path / "two").mkdir()
    d2 = make_archive(src, tmp_path / "two" / "x-v1.tar.gz")
    assert d1 == d2
    assert (tmp_path / "one" / "x-v1.tar.gz").read_bytes() == (tmp_path / "two" / "x-v1.tar.gz").read_bytes()
