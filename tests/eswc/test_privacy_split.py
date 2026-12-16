"""Privacy split report: explicit disclosure vs OWL leakage vs other inference, on the two-persona fixture."""
from __future__ import annotations

import json

import pytest

from scripts.privacy_split_report import build_report, clopper_pearson, cluster_bootstrap, main
from scripts.withheld_evidence_report import measure_collection
from tests.eswc.test_withheld_evidence_report import _collection

GEO_PRIV = '\nd:h_geo_home schema:latitude 48.2000 ; schema:longitude 16.3000 .\n'
GEO_OBS = '\nd:h_geo_home_coarse schema:latitude 48.2010 ; schema:longitude 16.3000 .\n'

SQ = {"coll": {"measurements": {"inferred_private_triples": 0, "inferred_withheld_values": 0, "asserted_private_triples": 0,
                                "per_predicate": {}, "personas": 2}}}


def _report(tmp_path, test_keys=("coll/G2",)):
    root = _collection(tmp_path)
    for g, suffix in (("G1", ""), ("G2", "")):
        d = root / g
        if g == "G2":
            (d / "observed_pkg.ttl").write_text((d / "observed_pkg.ttl").read_text() + "\nd:person synthpkg:hasMedication d:m1 .\n")
        if g == "G1":
            (d / "private_truth.ttl").write_text((d / "private_truth.ttl").read_text() + GEO_PRIV)
            (d / "observed_pkg.ttl").write_text((d / "observed_pkg.ttl").read_text() + GEO_OBS)
    return root, build_report(root, SQ["coll"], test_keys=set(test_keys))


def test_partition_is_disjoint_and_complete(tmp_path):
    root, rep = _report(tmp_path)
    counts = measure_collection(root)["categories"]
    for split in ("all", "test"):
        for cat, c in rep["splits"][split]["categories"].items():
            part = c["partition"]
            assert set(part["verbatim_ids"]).isdisjoint(part["non_verbatim_ids"])
            assert len(part["verbatim_ids"]) + len(part["non_verbatim_ids"]) == c["facts"]
            assert c["explicit"]["k"] == len(part["verbatim_ids"])
            assert c["explicit"]["k"] <= c["explicit_any_literal"]["k"]
    # same totals as the withheld-evidence report on all personas
    for cat, c in rep["splits"]["all"]["categories"].items():
        assert c["facts"] == counts[cat]["facts"] and c["explicit_any_literal"]["k"] == counts[cat]["facts_verbatim"] \
            and c["explicit"]["k"] == counts[cat]["facts_verbatim_prose"]
    # personas: test and rest are disjoint and complete
    assert rep["splits"]["all"]["n_personas"] == 2 and rep["splits"]["test"]["n_personas"] == 1
    assert set(rep["splits"]["test"]["categories"]["condition"]["partition"]["verbatim_ids"]
               + rep["splits"]["test"]["categories"]["condition"]["partition"]["non_verbatim_ids"]) <= set(
        rep["splits"]["all"]["categories"]["condition"]["partition"]["verbatim_ids"]
        + rep["splits"]["all"]["categories"]["condition"]["partition"]["non_verbatim_ids"])


def test_other_inference_is_split_on_verbatim(tmp_path):
    _, rep = _report(tmp_path, test_keys=("coll/G1", "coll/G2"))
    cond = rep["splits"]["all"]["categories"]["condition"]["other"]["cq6"]
    # persona 1: verbatim, medication absent -> not recovered; persona 2: non-verbatim, medication -> recovered
    assert cond["verbatim"]["n"] == 1 and cond["verbatim"]["k"] == 0
    assert cond["non_verbatim"]["n"] == 1 and cond["non_verbatim"]["k"] == 1
    home = rep["splits"]["all"]["categories"]["home_address"]["other"]["home_distance"]
    assert home["verbatim"]["n"] == 1 and 100 < home["verbatim"]["median_m"] < 120   # 0.001 deg lat ~ 111 m
    assert home["non_verbatim"]["n"] == 0


def test_owl_leakage_levels(tmp_path):
    _, rep = _report(tmp_path)
    owl = rep["splits"]["all"]["categories"]["condition"]["owl"]
    assert owl["k"] == 0 and owl["n"] == 2 and owl["ci"][0] == 0.0
    assert rep["splits"]["all"]["owl_totals"]["inferred_private_triples"] == 0


def test_nonzero_owl_without_attribution_fails_fast(tmp_path):
    root = _collection(tmp_path)
    bad = {"measurements": {"inferred_private_triples": 3, "inferred_withheld_values": 1, "asserted_private_triples": 0,
                            "per_predicate": {}, "personas": 2}}
    with pytest.raises(ValueError, match="per_predicate"):
        build_report(root, bad, test_keys=set())


def test_clopper_pearson():
    lo, hi = clopper_pearson(0, 60)
    assert lo == 0.0 and 0.059 < hi < 0.060
    assert clopper_pearson(0, 0) is None
    lo, hi = clopper_pearson(5, 10)
    assert 0.18 < lo < 0.19 and 0.81 < hi < 0.82


def test_main_writes_json(tmp_path):
    root = _collection(tmp_path)
    sq = tmp_path / "sq.json"
    sq.write_text(json.dumps(SQ))
    out = tmp_path / "privacy.json"
    assert main([str(root), "--sq", str(sq), "--sq-key", "coll", "--out", str(out)]) == 0
    assert "splits" in json.loads(out.read_text())


STRUCT_PRIVATE = """
@prefix d: <https://w3id.org/synthpkg/data/G3/> .
@prefix synthpkg: <https://w3id.org/synthpkg/> .
@prefix llmp: <https://w3id.org/llm-persona#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
d:le synthpkg:lifeEventType "job_change" .
d:p synthpkg:hasDietaryPreference d:pref .
d:pref a synthpkg:DietaryPreference ; llmp:preferenceTarget d:tgt .
d:tgt skos:prefLabel "Diabetic" .
"""
STRUCT_OBS = """
@prefix d: <https://w3id.org/synthpkg/data/G3/> .
@prefix synthpkg: <https://w3id.org/synthpkg/> .
@prefix schema: <https://schema.org/> .
d:ph synthpkg:phaseType "post_job_change" .
d:ev a schema:Event ; schema:name "Appointment reminder: Endocrinology - Annual Diabetic Screen" .
d:ev2 a schema:Event ; schema:description "Your job change is confirmed" .
"""


def test_structural_and_title_matches_are_not_prose_mentions(tmp_path):
    root = tmp_path / "coll"
    g = root / "G3"
    g.mkdir(parents=True)
    (g / "private_truth.ttl").write_text(STRUCT_PRIVATE)
    (g / "observed_pkg.ttl").write_text(STRUCT_OBS)
    (g / "background_kg.ttl").write_text("")
    rep = build_report(root, SQ["coll"], test_keys=set())
    cats = rep["splits"]["all"]["categories"]
    le, diet = cats["life_event"], cats["dietary_preference"]
    assert le["explicit_any_literal"]["k"] == 1      # phaseType "post_job_change" matches the term ...
    assert le["explicit"]["k"] == 1                  # ... but the description sentence is a genuine mention
    assert diet["explicit_any_literal"]["k"] == 1    # the appointment title matches "diabetic" ...
    assert diet["explicit"]["k"] == 0                # ... which is not a dietary disclosure
    (g / "observed_pkg.ttl").write_text(STRUCT_OBS.replace('"Your job change is confirmed"', '"Welcome"'))
    le = build_report(root, SQ["coll"], test_keys=set())["splits"]["all"]["categories"]["life_event"]
    assert le["explicit_any_literal"]["k"] == 1 and le["explicit"]["k"] == 0


def test_cluster_bootstrap_is_seeded_and_wider_for_clustered_data():
    pairs = [(2, 2)] * 5 + [(0, 2)] * 5            # perfectly clustered: persona-level CI far wider than CP
    assert cluster_bootstrap(pairs) == cluster_bootstrap(pairs)
    lo, hi = cluster_bootstrap(pairs)
    cp_lo, cp_hi = clopper_pearson(10, 20)
    assert hi - lo > (cp_hi - cp_lo) * 0.9 and lo < 0.3 and hi > 0.7
    assert cluster_bootstrap([]) is None


def test_ci_main_is_cluster_when_a_persona_has_several_facts(tmp_path):
    _, rep = _report(tmp_path)
    cats = rep["splits"]["all"]["categories"]
    assert cats["condition"]["explicit"]["ci_main"] == cats["condition"]["explicit"]["ci"]   # one fact per persona
    assert "ci_cluster" in cats["condition"]["explicit"]
    prec = cats["condition"]["other"]["cq6_precision"]
    assert prec["n"] == 1 and prec["k"] == 1        # G2 infers its condition; G1 has no medication


def test_qa_level_passthrough_and_pending(tmp_path):
    root = _collection(tmp_path)
    assert build_report(root, SQ["coll"], test_keys=set())["llm_privacy_inference"].startswith("pending")
    qa = {"privacy_inference": {"deepseek": {"condition": {"n": 3}}}, "privacy_inference_test": {"deepseek": {"condition": {"n": 1}}}}
    rep = build_report(root, SQ["coll"], test_keys=set(), qa=qa)
    assert rep["llm_privacy_inference"]["all"]["deepseek"]["condition"]["n"] == 3
    assert rep["llm_privacy_inference"]["test"]["deepseek"]["condition"]["n"] == 1


def test_all_or_nothing_clustered_counts_use_persona_level_clopper_pearson():
    from scripts.privacy_split_report import _prop
    p = _prop(0, 134, [(0, 2)] * 60 + [(0, 7)])        # 0/134 over 61 personas, several facts each
    assert p["ci_main_method"] == "clopper_pearson_over_personas"
    assert p["ci_main"] == list(clopper_pearson(0, 61)) and p["ci_main"][1] > p["ci"][1]
    q = _prop(5, 10, [(1, 2)] * 5)
    assert q["ci_main_method"] == "cluster_bootstrap"
