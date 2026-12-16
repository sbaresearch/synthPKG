"""Aggregation, table and merge logic of the semantic-quality suite (fixture collection, SHACL-only)."""
from __future__ import annotations

import json

from experiments.eswc import semantic_quality as sq


def test_shacl_only_run_covers_every_persona(collection):
    root, _ = collection
    res = sq.run(root, mode="shacl-only")
    assert res["personas_total"] == len(res["personas"]) > 0
    for p in res["personas"].values():
        assert set(p) == {"shacl", "card"}
    assert set(res["checks"]) == {"shacl", "card"}
    for c in res["checks"].values():
        assert set(c) == {"passing", "total", "violations"}


def test_merge_and_table(tmp_path):
    out = tmp_path / "sq.json"
    a = {"checks": {"shacl": {"passing": 2, "total": 2, "violations": 0},
                    "cq_executable": {"passing": 1, "total": 2, "violations": 3}}}
    b = {"checks": {"shacl": {"passing": 1, "total": 2, "violations": 4}}}
    sq.merge(out, "C0", a)
    sq.merge(out, "C2", b)
    merged = json.loads(out.read_text())
    assert set(merged) == {"C0", "C2"}
    tex = sq.table_tex(merged)
    assert tex.startswith(r"\begin{tabular}") and r"\begin{table}" not in tex
    assert "2/2" in tex and "1/2" in tex and "3" in tex and "4" in tex


def test_cq_errors_and_empty_are_separate():
    personas = {
        "a": {"cq": {"cq1": "ok", "cq2": "empty", "cq3": "error: boom"}},
        "b": {"cq": {"cq1": "ok", "cq2": "ok", "cq3": "ok"}},
    }
    checks = sq.summarize(personas)
    assert checks["cq_executable"] == {"passing": 1, "total": 2, "violations": 1}
    assert checks["cq_nonempty"]["violations"] == 1 and checks["cq_nonempty"]["passing"] == 1
    assert checks["cq_nonempty"]["per_cq_nonempty"]["cq2"] == 1


def test_cq_status_loads_group_background_into_named_graph(tmp_path, monkeypatch):
    """persona.nq alone has no background triples; the group background_kg.ttl must be loaded into
    graph:background_kg so a GRAPH-joining query answers."""
    from rdflib import Dataset, Literal, Namespace, URIRef
    ex = Namespace("http://example.org/")
    nq = tmp_path / "persona.nq"
    ds = Dataset()
    ds.add((ex.a, ex.p, ex.b))
    ds.add((ex.a, URIRef("https://w3id.org/synthpkg/hasMedication"), ex.m))  # CQ6 precondition holds
    from privpkg.fhir_coding import fhir_coding
    fhir_coding(ds, ex.m, "http://www.nlm.nih.gov/research/umls/rxnorm", "17767")
    nq.write_text(ds.serialize(format="nquads"))
    bg = tmp_path / "background_kg.ttl"
    bg.write_text("<http://example.org/b> <http://example.org/q> <http://example.org/c> .\n")
    q = "SELECT ?c WHERE { GRAPH <%s> { ?b <http://example.org/q> ?c } }" % sq.BACKGROUND_GRAPH
    monkeypatch.setattr(sq, "REPO", tmp_path)
    (tmp_path / "queries" / "competency").mkdir(parents=True)
    (tmp_path / "queries" / "competency" / "cq6.rq").write_text(q)
    assert sq.cq_status(nq) == {"cq6": "empty"}
    assert sq.cq_status(nq, bg) == {"cq6": "ok"}


def test_shacl_gate_sees_private_graph(tmp_path):
    """Regression: a violation in private_truth.ttl (portrait activity) must be counted by the gate."""
    import shutil
    src = next(p for p in (sq.REPO / "collections" / "synthpkg-2").glob("*/persona_*") if p.is_dir())
    pdir = tmp_path / "persona_001"
    shutil.copytree(src, pdir)
    ok = sq._persona(pdir, pdir.parent, False, {})
    assert ok["shacl"] == 0
    nq = pdir / "persona.nq"
    nq.write_text(nq.read_text() + "<http://x/bad_activity> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> "
                  "<http://www.w3.org/ns/prov#Activity> <https://w3id.org/synthpkg/graph/private_truth> .\n"
                  # GenerationActivityShape targets nodes that carry run metadata: give it one key, omit the rest
                  "<http://x/bad_activity> <https://w3id.org/synthpkg/generatorVersion> \"x\" "
                  "<https://w3id.org/synthpkg/graph/private_truth> .\n")
    assert sq._persona(pdir, pdir.parent, False, {})["shacl"] > 0


def test_shacl_gate_reads_the_archive_layout(tmp_path):
    """Regression (task 28e): a released persona has per-graph Turtle files and no persona.nq; the gate reads
    them (it parsed persona.nq only and failed on the extracted archive), with the same result."""
    import shutil
    from rdflib import Dataset
    from privpkg.namespaces import NAMED_GRAPHS
    src = next(p for p in (sq.REPO / "collections" / "synthpkg-2").glob("*/persona_*") if p.is_dir())
    pdir = tmp_path / "persona_001"
    shutil.copytree(src, pdir)
    builder = sq._persona(pdir, pdir.parent, False, {})
    ds = Dataset().parse(str(pdir / "persona.nq"), format="nquads")
    for name, f in (("benchmark_annotations", "benchmark_annotations.ttl"), ("private_truth", "private_truth.ttl"),
                    ("observed_pkg", "observed_pkg.ttl")):
        ds.graph(NAMED_GRAPHS[name]).serialize(str(pdir / f), format="turtle")
    (pdir / "persona.nq").unlink()
    assert sq._persona(pdir, pdir.parent, False, {}) == builder


def _m(inferred, withheld, per, asserted=0, card=0):
    return {"inferred_private_triples": inferred, "inferred_withheld_values": withheld, "per_predicate": per,
            "asserted_private_triples": asserted, "asserted_private_in_card": card}


def test_measurements_sum_over_personas_not_pass_count():
    personas = {"a": _m(3, 1, {"p": 2, "q": 1}), "b": _m(2, 0, {"p": 2})}
    m = sq.summarize_measurements(personas)
    assert m == {"personas": 2, "inferred_private_triples": 5, "inferred_withheld_values": 1,
                 "asserted_private_triples": 0, "asserted_private_in_card": 0, "per_predicate": {"p": 4, "q": 1}}
    assert "private_only_entailed" not in sq.FULL_CHECKS and "inferred_private_triples" not in sq.FULL_CHECKS


def test_measurements_missing_key_raises():
    import pytest
    bad = _m(1, 0, {})
    del bad["inferred_withheld_values"]
    with pytest.raises(KeyError):
        sq.summarize_measurements({"a": _m(1, 0, {}), "b": bad})
