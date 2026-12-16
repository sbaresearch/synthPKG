"""LOINC alignments must be complete offline and correct online.

`skos:exactMatch` asserts two concepts are the same, so a plausible-looking
code is worse than no code: it mislabels every observation that points at the
property. Two of the ten alignments turn on the unit system alone (µmol/L and
mmol/L pick the [Moles/volume] concepts, not the mass/volume codes a name
search returns first), which is not a distinction worth trusting to memory.

The offline tests are the ones that run everywhere: every observable property
must carry an alignment, and every aligned code must carry the LOINC long
common name recorded locally. The online test re-fetches those names from the
NLM Clinical Table Search Service and is skipped when the network is not
available, so a laptop on a train does not fail the suite -- but nothing can be
*added* without the recorded name that the online test checks.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import SKOS

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import verify_loinc  # noqa: E402

SOSA_OBSERVABLE = URIRef("http://www.w3.org/ns/sosa/ObservableProperty")


@pytest.fixture(scope="module")
def onto() -> Graph:
    g = Graph()
    g.parse(str(verify_loinc.ONTOLOGY), format="turtle")
    return g


# No LOINC term means "apnea-hypopnea index per hour of sleep": the catalogue only
# has 24-hour, obstructive-only and central-only variants, so an exactMatch to any
# of them would be a false assertion. Deliberately left unaligned.
NO_EXACT_LOINC = {"synthpkg:AHI_Score"}


def test_every_observable_property_is_aligned(onto):
    """An unaligned observable property leaves a reading interpretable only by
    reading our own comment about it."""
    unaligned = [
        str(prop).replace("https://w3id.org/synthpkg/", "synthpkg:")
        for prop in onto.subjects(None, SOSA_OBSERVABLE)
        if not list(onto.objects(prop, SKOS.exactMatch))
    ]
    unaligned = [u for u in unaligned if u not in NO_EXACT_LOINC]
    assert unaligned == [], f"observable properties with no LOINC match: {unaligned}"


def test_every_alignment_records_the_loinc_name(onto):
    """The recorded name is what makes the assertion checkable later."""
    missing = [f"{term} -> {code}" for term, code, recorded
               in verify_loinc.alignments(onto) if not recorded]
    assert missing == [], f"LOINC codes with no recorded rdfs:label: {missing}"


def test_alignment_count_matches_the_observable_properties(onto):
    observable = set(onto.subjects(None, SOSA_OBSERVABLE))
    assert len(verify_loinc.alignments(onto)) == len(observable) - len(NO_EXACT_LOINC)


@pytest.mark.slow
def test_recorded_names_match_loinc(onto):
    """Online: every recorded name is the code's current LOINC long common name."""
    try:
        rows, problems = verify_loinc.verify()
    except OSError as exc:
        pytest.skip(f"LOINC verification needs network access: {exc}")
    assert problems == [], "\n".join(problems)
    assert all(r["status"] == "verified" for r in rows)
    assert len(rows) == len(verify_loinc.alignments(onto))
