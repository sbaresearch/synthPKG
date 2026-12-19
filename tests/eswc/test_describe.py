from __future__ import annotations

import json

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF

from experiments.eswc.describe import (collection_stats, collections_tex,
                                       merge_stats, void_dcat)

VOID = "http://rdfs.org/ns/void#"
DCAT = "http://www.w3.org/ns/dcat#"
LIC = "https://creativecommons.org/licenses/by/4.0/"


def test_stats_use_built_counts(collection):
    root, counts = collection
    s = collection_stats(root)
    assert s["personas"] == 2          # built, not planned (3)
    assert s["llm_fallback"] == 1
    assert s["locales"] == ["AT", "DE"]
    assert s["archetypes"] == ["retiree", "student"]
    assert s["triples_per_graph"]["observed_pkg"] == 3 * 2 + 5 * 2
    assert s["triples_per_graph"]["private_truth"] == 2
    assert s["observed_triples_mean"] == 8.0
    assert s["triples_per_domain"]["finance"] == 16


def test_void_triple_counts_match_files(collection):
    root, _ = collection
    g = void_dcat(root, "0.5.0", LIC)
    ds = next(g.subjects(DCTERMS.license, URIRef(LIC)))
    subsets = {str(o).rsplit("/", 1)[-1]: o for o in g.objects(ds, URIRef(VOID + "subset"))}
    expect = {"observed_pkg": 16, "private_truth": 2, "benchmark_annotations": 2,
              "background_kg": 2}
    for name, n in expect.items():
        assert g.value(subsets[name], URIRef(VOID + "triples")) == Literal(n)
    assert g.value(ds, URIRef(VOID + "triples")) == Literal(sum(expect.values()))
    assert g.value(ds, DCTERMS.hasVersion) == Literal("0.5.0")
    vocab = {str(o) for o in g.objects(ds, URIRef(VOID + "vocabulary"))}
    assert SCHEMA_NS in vocab and "https://w3id.org/synthpkg/" in vocab
    assert len(list(g.objects(ds, URIRef(DCAT + "distribution")))) == 1


SCHEMA_NS = "https://schema.org/"


def test_merge_stats_and_tex(tmp_path, collection):
    root, _ = collection
    p = tmp_path / "stats.json"
    merge_stats(p, "CT", collection_stats(root))
    merge_stats(p, "CU", collection_stats(root))
    data = json.loads(p.read_text())
    assert set(data) == {"CT", "CU"}
    tex = collections_tex(data)
    assert "\\begin{tabular}" in tex and "table" not in tex.replace("tabular", "")
    assert "CT" in tex and "CU" in tex


def test_void_dcat_valid(collection, tmp_path):
    """Serialises to Turtle, re-parses, and carries dcat:Dataset, licence and triple counts."""
    root, _ = collection
    out = tmp_path / "void.ttl"
    void_dcat(root, "0.5.0", LIC).serialize(out, format="turtle")
    g = Graph().parse(out, format="turtle")
    ds = next(g.subjects(RDF.type, URIRef(DCAT + "Dataset")))
    assert (ds, RDF.type, URIRef(VOID + "Dataset")) in g
    assert g.value(ds, DCTERMS.license) == URIRef(LIC)
    assert int(g.value(ds, URIRef(VOID + "triples"))) == 16 + 2 + 2 + 2
    assert g.value(ds, DCTERMS.title) is not None
    assert g.value(ds, DCTERMS.description) is not None
    for dist in g.objects(ds, URIRef(DCAT + "distribution")):
        assert g.value(dist, DCTERMS.license) == URIRef(LIC)


def test_core_has_one_distribution_one_tarball(tmp_path, collection):
    root, _ = collection
    core = tmp_path / "synthpkg-60"; core.mkdir()
    import shutil
    shutil.copytree(root, core, dirs_exist_ok=True)
    g = void_dcat(core, "1.0", LIC)
    urls = {str(o) for o in g.objects(None, URIRef(DCAT + "downloadURL"))}
    assert {u.rsplit("/", 1)[-1] for u in urls} == {"synthpkg-60-v1.0.tar.gz?download=1"}
    assert len(list(g.objects(None, URIRef(DCAT + "distribution")))) == 1


def test_no_dangling_access_url_and_version_follows_archive(tmp_path, collection):
    import shutil
    root, _ = collection
    core = tmp_path / "synthpkg-60"; core.mkdir()
    shutil.copytree(root, core, dirs_exist_ok=True)
    g = void_dcat(core, "0.5.0", LIC, archive_version="v2.1")
    assert not list(g.objects(None, URIRef(DCAT + "accessURL")))
    urls = {str(o) for o in g.objects(None, URIRef(DCAT + "downloadURL"))}
    assert all(u.endswith("-v2.1.tar.gz?download=1") for u in urls) and len(urls) == 1


def test_health_domain_counts_clinics_and_appointments(tmp_path):
    """Clinic facilities, their schema:event links and medical appointments are all health triples."""
    from rdflib import Dataset
    from privpkg.namespaces import NAMED_GRAPHS
    S, D = "https://schema.org/", "https://w3id.org/synthpkg/data/AT_student/"
    ds = Dataset()
    obs = ds.graph(NAMED_GRAPHS["observed_pkg"])
    clinic, appt, cal = URIRef(D + "p_clinic"), URIRef(D + "p_appt"), URIRef(D + "p_meeting")
    obs.add((clinic, RDF.type, URIRef(S + "MedicalClinic")))                      # health: 1
    obs.add((clinic, URIRef(S + "event"), appt))                                  # health: 2 (clinic subject)
    obs.add((appt, RDF.type, URIRef(S + "Event")))
    obs.add((appt, URIRef(S + "medicalSpecialty"), URIRef(S + "Dermatology")))
    obs.add((appt, URIRef(S + "location"), clinic))                               # health: 3 appointment triples
    obs.add((cal, RDF.type, URIRef(S + "Event")))                                 # calendar: 1
    p = tmp_path / "CT" / "smoke" / "AT_student" / "persona_001"
    p.mkdir(parents=True)
    ds.serialize(p / "persona.nq", format="nquads")
    obs.serialize(p / "observed_pkg.ttl", format="turtle")
    stats = collection_stats(tmp_path / "CT")
    assert stats["triples_per_domain"]["health"] == 5
    assert stats["triples_per_domain"]["calendar"] == 1
    assert stats["triples_per_domain"]["other"] == 0
