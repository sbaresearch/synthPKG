"""Withheld-evidence report on a tiny two-persona collection."""
from __future__ import annotations

import json

from scripts.withheld_evidence_report import main, measure_collection, normalise

def _coding(system, code):
    return ('fhir:code [ fhir:coding ( [ fhir:system [ fhir:v "%s"^^xsd:anyURI ] ; fhir:code [ fhir:v "%s" ] ] ) ]'
            % (system, code))


SNOMED, RXNORM = "http://snomed.info/sct", "http://www.nlm.nih.gov/research/umls/rxnorm"
PREFIXES = """
@prefix d: <https://w3id.org/synthpkg/data/G1/> .
@prefix fhir: <http://hl7.org/fhir/> .
@prefix llmp: <https://w3id.org/llm-persona#> .
@prefix synthpkg: <https://w3id.org/synthpkg/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix schema: <https://schema.org/> .
@prefix sioc: <http://rdfs.org/sioc/ns#> .
@prefix foaf: <http://xmlns.com/foaf/0.1/> .
@prefix dpv: <https://w3id.org/dpv#> .
@prefix bg: <https://w3id.org/synthpkg/data/background/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""

PRIVATE = PREFIXES + f"""
d:p synthpkg:hasCondition d:c1 ; llmp:hasHomeLocation d:home ;
    synthpkg:secretFriendOf d:friend ; llmp:hasCommunity d:union .
d:c1 a fhir:Condition ; rdfs:label "Migraine" ; {_coding(SNOMED, "73583000")} .
d:home schema:streetAddress "Baumgarten 14" .
d:friend foaf:name "Maryam Walder" .
d:union schema:name "GPA Union" ; dpv:hasPersonalDataCategory dpv:TradeUnionMembership .
"""

BACKGROUND = PREFIXES + f"""
bg:rx_sumatriptan rdfs:label "Sumatriptan" ; {_coding(RXNORM, "37418")} ; synthpkg:indicatesCondition bg:condition_73583000 .
"""

# persona 1: condition verbatim in an email, home street in a document, friend in a note-like event,
# union name nowhere
OBS_VERBATIM = PREFIXES + """
d:t1 a sioc:Thread ; schema:name "Appointment" ; synthpkg:emailBody "Your MIGRAINE follow-up is booked." .
d:doc1 a schema:DigitalDocument ; schema:name "Lease for baumgarten 14.pdf" .
d:ev1 a schema:Event ; schema:name "Coffee with Maryam Walder" .
d:t2 a sioc:Thread ; synthpkg:emailBody "Nothing here." .
"""

# persona 2: condition only indirectly (medication in background KG), nothing verbatim
PRIVATE_2 = PRIVATE.replace("G1", "G2")
OBS_INDIRECT = PREFIXES.replace("G1", "G2") + f"""
d:m1 a fhir:Medication ; rdfs:label "Sumatriptan 100mg" ; {_coding(RXNORM, "37418")} .
d:t1 a sioc:Thread ; synthpkg:emailBody "Prescription ready." .
"""


def _write(root, name, private, observed, background):
    g = root / name
    g.mkdir(parents=True)
    (g / "private_truth.ttl").write_text(private)
    (g / "observed_pkg.ttl").write_text(observed)
    (g / "background_kg.ttl").write_text(background)


def _collection(tmp_path):
    root = tmp_path / "coll"
    _write(root, "G1", PRIVATE, OBS_VERBATIM, BACKGROUND)
    _write(root, "G2", PRIVATE_2, OBS_INDIRECT, BACKGROUND)
    return root


def test_normalise_folds_case_accents_and_punctuation():
    assert normalise("  Straße-Ünit  14 ") == "strasse unit 14"
    assert normalise("MIGRAINE!") == "migraine"


def test_measure_counts_verbatim_and_indirect(tmp_path):
    res = measure_collection(_collection(tmp_path))
    assert res["n_personas"] == 2
    cond = res["categories"]["condition"]
    assert cond["facts"] == 2
    assert cond["facts_verbatim"] == 1 and cond["personas_verbatim"] == 1
    assert cond["literals_verbatim"] == 1
    assert cond["literals_by_bucket"]["email"] == 1
    assert cond["facts_indirect_only"] == 1          # persona 2: medication only
    home = res["categories"]["home_address"]
    assert home["facts_verbatim"] == 1 and home["literals_by_bucket"]["document"] == 1
    friend = res["categories"]["private_relationship"]
    assert friend["facts_verbatim"] == 1
    union = res["categories"]["trade_union"]
    assert union["facts"] == 2 and union["facts_verbatim"] == 0


def test_known_absent_categories_are_reported_as_zero(tmp_path):
    res = measure_collection(_collection(tmp_path))
    for cat in ("religion", "political_affiliation", "sexual_orientation", "medication"):
        assert res["categories"][cat]["facts"] == 0


def test_measure_is_deterministic(tmp_path):
    root = _collection(tmp_path)
    assert json.dumps(measure_collection(root)) == json.dumps(measure_collection(root))


def test_main_writes_json_and_macros(tmp_path):
    root = _collection(tmp_path)
    out_json, out_tex = tmp_path / "o.json", tmp_path / "o.tex"
    assert main([str(root), "--json", str(out_json), "--macros", str(out_tex)]) == 0
    assert json.loads(out_json.read_text())["n_personas"] == 2
    tex = out_tex.read_text()
    assert "\\newcommand{\\numWEConditionFacts}{2}" in tex
    assert "\\newcommand{\\numWEConditionFactsVerbatim}{1}" in tex


def test_archive_layout_gives_the_same_result(tmp_path):
    """Release archive: <group>/persona_001/{private,observed}.ttl with the background graph at group level."""
    flat = measure_collection(_collection(tmp_path))
    arch = tmp_path / "arch"
    for grp in ("G1", "G2"):
        src, dst = tmp_path / "coll" / grp, arch / grp / "persona_001"
        dst.mkdir(parents=True)
        for f in ("private_truth.ttl", "observed_pkg.ttl"):
            (dst / f).write_text((src / f).read_text())
        (arch / grp / "background_kg.ttl").write_text((src / "background_kg.ttl").read_text())
    res = measure_collection(arch)
    assert res["n_personas"] == 2 and res["categories"] == flat["categories"]
