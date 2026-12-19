import csv
import hashlib
import importlib.util
import json
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("correct_synthpkg60", ROOT / "scripts" / "correct_synthpkg60.py")
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)

FIXTURE = ROOT / "tests" / "fixtures" / "zenodo_mini"
AT_A, AT_B = "generator_output/synthpkg-60/AT_a", "generator_output/synthpkg-60/AT_b"


def _write_sums(root: Path):
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()
                   and p.name not in cs.SUMS_FILES)
    ev = [f for f in files if f.startswith("benchmark/incomplete")]
    (root / "EVALUATED-SHA256SUMS").write_text(
        "".join(f"{cs.sha256_file(root / f)}  {f}\n" for f in ev))
    (root / "SHA256SUMS").write_text("".join(
        f"{cs.sha256_file(root / f)}  {f}\n" for f in sorted(files + ["EVALUATED-SHA256SUMS"])))


@pytest.fixture
def src(tmp_path):
    d = tmp_path / "src"
    shutil.copytree(FIXTURE, d)
    _write_sums(d)
    return d


@pytest.fixture
def out(src, tmp_path):
    dst = tmp_path / "dst"
    counts = cs.correct_tree(src, dst)
    return dst, counts


def test_counts_on_fixture(out):
    _, counts = out
    assert counts["lab_iris_renamed"] == 5
    assert counts["appointments_retyped"] == 3
    assert counts["clinic_links_added"] == 3
    # observed(2 archetypes x 2) + nq(2 x 2) + removed.json(2) + story json(1) = 11
    assert counts["files_rewritten"] == 11


def test_only_lab_pattern_renamed(src, out):
    dst, _ = out
    assert "persona_001_lab_notes" in (dst / AT_A / "persona_001/private_truth.ttl").read_text()
    assert "benchmark_lab_protocol.md" in (dst / AT_A / "persona_001/private_truth.ttl").read_text()
    story = (dst / AT_A / "persona_001/llm_trace/01_story.json").read_text()
    assert "benchmark_lab_protocol.md" in story and "persona_001_labobs_00001" in story
    # byte-identical unaffected files
    for rel in ["benchmark/qa/AT_a/persona_001/qa_questions.json", "manifest.json",
                AT_A + "/persona_001/private_truth.ttl"]:
        assert (dst / rel).read_bytes() == (src / rel).read_bytes()
    # facility stays a clinic
    assert "location_clinic_X a schema:MedicalClinic" in (dst / AT_A / "observed_pkg.ttl").read_text()
    # source tree untouched
    assert "persona_001_lab_anxiety_0_0" in (src / AT_A / "observed_pkg.ttl").read_text()


def test_mapping_consistent_across_files(out):
    dst, _ = out
    rows = list(csv.DictReader((dst / "lab_iri_mapping.csv").open()))
    a = {r["old_iri"]: r["new_iri"] for r in rows if r["archetype_dir"] == "AT_a"}
    assert a == {"persona_001_lab_anxiety_0_0": "persona_001_labobs_00001",
                 "persona_001_lab_anxiety_0_1": "persona_001_labobs_00002",
                 "persona_001_lab_diabetes_0_0": "persona_001_labobs_00003"}
    b = {r["old_iri"]: r["new_iri"] for r in rows if r["archetype_dir"] == "AT_b"}
    # same persona id, other archetype: independent counter
    assert b["persona_001_lab_depression_0_0"] == "persona_001_labobs_00001"
    assert b["persona_001_lab_diabetes_0_0"] == "persona_001_labobs_00002"
    for rel in ["observed_pkg.ttl", "persona_001/observed_pkg.ttl", "dataset.nq", "persona_001/persona.nq"]:
        txt = (dst / AT_A / rel).read_text()
        for new in a.values():
            assert new in txt
        assert "_lab_" not in txt
    removed = json.loads((dst / "benchmark/incomplete/50/AT_a/persona_001/removed.json").read_text())
    assert [x.rsplit("/", 1)[1] for x in removed if "labobs" in x] == sorted(a.values())


def test_no_clinic_on_events(out):
    dst, _ = out
    ttl = (dst / AT_A / "observed_pkg.ttl").read_text()
    assert re.search(r"persona_001_appt_0_0 a schema:Event ;", ttl)
    assert not re.search(r"appt_\d_\d a schema:Event,", ttl)
    nq = (dst / AT_A / "dataset.nq").read_text()
    assert "appt_0_0> " + cs.NQ_TYPE + " <https://schema.org/Event>" in nq
    assert not re.search(r"appt_\d_\d> <[^>]*type> <https://schema.org/MedicalClinic>", nq)
    assert "location_clinic_X> " + cs.NQ_TYPE + " <https://schema.org/MedicalClinic>" in nq
    try:
        import rdflib
    except ImportError:
        return
    from rdflib import RDF, URIRef, Graph
    g = Graph().parse(dst / AT_A / "observed_pkg.ttl")
    ev, mc = URIRef("https://schema.org/Event"), URIRef("https://schema.org/MedicalClinic")
    assert not set(g.subjects(RDF.type, ev)) & set(g.subjects(RDF.type, mc))
    assert len(set(g.subjects(RDF.type, ev))) == 2


def test_checksum_mismatch_fails_fast(src, tmp_path):
    victim = src / AT_A / "observed_pkg.ttl"
    victim.write_text(victim.read_text() + "# tampered\n")
    dst = tmp_path / "dst"
    with pytest.raises(cs.ChecksumError):
        cs.correct_tree(src, dst)
    assert not dst.exists() or not any(dst.iterdir())
    assert cs.main(["--src", str(src), "--dst", str(dst)]) == 1
    # explicit opt-out works
    cs.correct_tree(src, tmp_path / "dst2", verify=False)


def test_idempotent(out, tmp_path):
    dst, counts = out
    dst2 = tmp_path / "dst_again"
    c2 = cs.correct_tree(dst, dst2)  # output tree carries valid regenerated sums
    assert c2 == {"lab_iris_renamed": 0, "appointments_retyped": 0, "clinic_links_added": 0, "files_rewritten": 0}
    for p in dst.rglob("*"):
        if p.is_file() and p.name != "lab_iri_mapping.csv":
            assert (dst2 / p.relative_to(dst)).read_bytes() == p.read_bytes(), p


def test_json_files_still_parse(out):
    dst, _ = out
    n = 0
    for p in dst.rglob("*.json"):
        json.loads(p.read_text())
        n += 1
    assert n >= 4


def test_output_checksums_valid(out):
    dst, _ = out
    assert cs.verify_sums(dst) > 0


# ---- fix wave -------------------------------------------------------------------------------------------------

QA = "benchmark/qa/AT_a/persona_001/qa_questions.json"
_OLD_QS = [
    {"qid": "x1", "template_id": "t02", "alt_query":
     "SELECT (COUNT(DISTINCT ?a) AS ?n) WHERE {\n  <PERSON> synthpkg:hasEvent ?a . ?a a schema:MedicalClinic }"},
    {"qid": "x2", "template_id": "t03", "alt_query":
     "SELECT ?spec WHERE {\n  <PERSON> synthpkg:hasEvent ?a . ?a a schema:MedicalClinic ; schema:medicalSpecialty ?spec }"},
    {"qid": "x3", "template_id": "t47", "alt_query":
     "SELECT ?n WHERE { ?a a schema:MedicalClinic ; schema:medicalSpecialty ?spec . ?spec x:y ?c }"},
]


def test_qa_alt_queries_rewritten(src, tmp_path):
    (src / QA).write_text(json.dumps(_OLD_QS, indent=1))
    _write_sums(src)
    dst = tmp_path / "d"
    cs.correct_tree(src, dst)
    got = json.loads((dst / QA).read_text())
    for q in got:
        assert "MedicalClinic" not in q["alt_query"]
        assert "schema:Event ; schema:medicalSpecialty" in q["alt_query"]
    assert got[0]["alt_query"].endswith("?a a schema:Event ; schema:medicalSpecialty ?_sp }")
    assert "MedicalClinic" in json.loads((src / QA).read_text())[0]["alt_query"]  # source untouched


def test_evaluated_sums_kept_original(src, out):
    dst, _ = out
    assert (dst / "EVALUATED-SHA256SUMS.original").read_bytes() == (src / "EVALUATED-SHA256SUMS").read_bytes()
    assert not (dst / "EVALUATED-SHA256SUMS").exists()
    assert cs.verify_sums(dst) > 0


def test_mapping_not_overwritten_on_rerun(out, tmp_path):
    dst, _ = out
    dst2 = tmp_path / "again"
    cs.correct_tree(dst, dst2)
    assert (dst2 / "lab_iri_mapping.csv").read_bytes() == (dst / "lab_iri_mapping.csv").read_bytes()


def test_lab_iri_without_archetype_fails(src, tmp_path):
    (src / "stray.json").write_text('{"x": "persona_001_lab_anxiety_0_0"}')
    _write_sums(src)
    with pytest.raises(ValueError, match="archetype"):
        cs.correct_tree(src, tmp_path / "d")
    assert not (tmp_path / "d").exists()


def test_failed_run_leaves_no_partial_dst(src, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(cs, "_drop_clinic_ttl", boom)
    dst = tmp_path / "d"
    with pytest.raises(RuntimeError):
        cs.correct_tree(src, dst)
    assert not dst.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["src"]


def test_check_script_flags_clinic_queries(tmp_path):
    spec = importlib.util.spec_from_file_location("chk", ROOT / "scripts" / "check_corrected_release.py")
    chk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(chk)
    d = tmp_path / "benchmark/qa/AT_a/persona_001"
    d.mkdir(parents=True)
    (d / "qa_questions.json").write_text(json.dumps(_OLD_QS[1:2] and [
        {"qid": "q", "template_id": "t03", "gold_query": "x", "alt_query": _OLD_QS[1]["alt_query"]}]))
    assert chk.check_no_clinic_queries(tmp_path) == ["benchmark/qa/AT_a/persona_001/qa_questions.json:q:alt_query"]
    (d / "qa_questions.json").write_text(json.dumps([
        {"qid": "q", "gold_query": "x", "alt_query": cs.rewrite_qa_queries(_OLD_QS[1]["alt_query"])}]))
    assert chk.check_no_clinic_queries(tmp_path) == []


def test_clinic_links_added_for_each_located_appointment(src, out):
    """Each retyped appointment's clinic gains ``clinic schema:event appointment`` (ttl and nq), nothing else changes."""
    dst, _ = out
    ttl = (dst / AT_A / "observed_pkg.ttl").read_text()
    for a in ("0_0", "0_1"):
        assert f"data:persona_001_location_clinic_X schema:event data:persona_001_appt_{a} ." in ttl
    nq = (dst / AT_A / "dataset.nq").read_text()
    assert ("<https://w3id.org/synthpkg/data/AT_a/persona_001_location_clinic_X> <https://schema.org/event> "
            "<https://w3id.org/synthpkg/data/AT_a/persona_001_appt_0_1> <https://w3id.org/synthpkg/graph/observed_pkg> .") in nq
    # per file: triples = source - retyping triples + links (one per located appointment)
    from rdflib import Graph, URIRef
    for rel in ("observed_pkg.ttl", "persona_001/observed_pkg.ttl"):
        g0, g1 = Graph().parse(src / AT_A / rel), Graph().parse(dst / AT_A / rel)
        ev = URIRef("https://schema.org/event")
        links = set(g1.subject_objects(ev))
        assert len(links) == 2 and not set(g0.subject_objects(ev))
        assert len(g1) == len(g0) - 2 + 2
        assert all((a, URIRef("https://schema.org/location"), c) in g1 for c, a in links)
