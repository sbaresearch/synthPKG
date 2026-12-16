"""Core generation pipeline tests.

Verifies the fundamental guarantees of SynthPKG:
- Three named graphs are produced
- Private truth stays out of observed PKG
- Sensor observation counts match sensor_days
- Background KG has inference links
"""
import datetime
import tempfile
from pathlib import Path

import pytest
from rdflib import ConjunctiveGraph, URIRef, Graph

from privpkg.generator.main import generate
from privpkg.namespaces import PRIVPKG, SOSA, NAMED_GRAPHS


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def small_dataset():
    """Generate 3 personas once; share across all tests in this module."""
    with tempfile.TemporaryDirectory() as tmp:
        cg = generate(Path(tmp), count=3, seed=42,
                      use_llm_narrative=False, sensor_days=14, workers=1)
        yield cg


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_three_named_graphs(small_dataset):
    """Generated dataset must contain private_truth, observed_pkg, background_kg."""
    cg = small_dataset
    graph_ids = {str(ctx.identifier) for ctx in cg.contexts()}
    assert str(NAMED_GRAPHS["private_truth"]) in graph_ids
    assert str(NAMED_GRAPHS["observed_pkg"])   in graph_ids
    assert str(NAMED_GRAPHS["background_kg"])  in graph_ids


def test_all_graphs_have_triples(small_dataset):
    """Each named graph must be non-empty."""
    cg = small_dataset
    for name in ("private_truth", "observed_pkg", "background_kg"):
        ctx = cg.get_context(NAMED_GRAPHS[name])
        assert sum(1 for _ in ctx) > 0, f"{name} graph is empty"


def test_home_address_in_private_truth_only(small_dataset):
    """The persona's *home* street address must appear in private_truth but
    NOT in observed_pkg.

    observed_pkg contains street addresses for public POIs (pharmacies, cafés,
    doctors, banks, etc.) — those are legitimately observable. The privacy
    invariant we enforce is that no street value present in private_truth
    leaks into observed_pkg as a streetAddress.
    """
    cg  = small_dataset
    pt  = cg.get_context(NAMED_GRAPHS["private_truth"])
    op  = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    STREET = URIRef("https://schema.org/streetAddress")

    pt_streets = {str(o) for _, o in pt.subject_objects(STREET)}
    op_streets = {str(o) for _, o in op.subject_objects(STREET)}

    assert len(pt_streets) > 0, "No street addresses in private_truth"
    leaked = pt_streets & op_streets
    assert not leaked, f"Home street addresses leaked into observed_pkg: {leaked}"


def test_sensor_days_count(small_dataset):
    """With sensor_days=14 there must be exactly 14 × 3 = 42 step observations."""
    cg  = small_dataset
    op  = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    OBS_PROP = URIRef(str(SOSA["observedProperty"]))
    STEPS    = URIRef(str(PRIVPKG["steps"]))

    step_obs = [s for s, p, o in op if p == OBS_PROP and o == STEPS]
    assert len(step_obs) == 14 * 3, (
        f"Expected 42 step observations (14 days × 3 personas), got {len(step_obs)}"
    )


def test_background_kg_inference_links(small_dataset):
    """Background KG must contain medication→condition and specialty→condition links."""
    cg  = small_dataset
    bg  = cg.get_context(NAMED_GRAPHS["background_kg"])
    IND = URIRef(str(PRIVPKG["indicatesCondition"]))
    ASC = URIRef(str(PRIVPKG["associatedConditionCategory"]))

    med_links  = list(bg.subject_objects(IND))
    spec_links = list(bg.subject_objects(ASC))

    assert len(med_links)  >= 6, f"Expected ≥6 medication→condition links, got {len(med_links)}"
    assert len(spec_links) >= 5, f"Expected ≥5 specialty→condition links, got {len(spec_links)}"


def test_private_truth_has_fhir_conditions(small_dataset):
    """Private truth must contain at least one fhir:Condition per persona."""
    from rdflib import RDF
    cg   = small_dataset
    pt   = cg.get_context(NAMED_GRAPHS["private_truth"])
    FHIR = URIRef("http://hl7.org/fhir/Condition")
    conditions = list(pt.subjects(RDF.type, FHIR))
    assert len(conditions) >= 3, (
        f"Expected ≥3 FHIR conditions (one per persona), got {len(conditions)}"
    )


def test_observed_pkg_has_transactions(small_dataset):
    """Observed PKG must have financial transactions."""
    from rdflib import RDF
    cg  = small_dataset
    op  = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    TX  = URIRef(str(PRIVPKG["Transaction"]))
    txs = list(op.subjects(URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"), TX))
    assert len(txs) > 0, "No transactions in observed_pkg"


def test_per_persona_dirs_created():
    """per_persona_dirs=True must create subdirectories with the three files."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        generate(tmp_path, count=2, seed=1, use_llm_narrative=False,
                 sensor_days=7, workers=1, per_persona_dirs=True)
        dirs = [d for d in tmp_path.iterdir() if d.is_dir() and not d.name.startswith(".")]
        assert len(dirs) == 2, f"Expected 2 per-persona dirs, got {len(dirs)}"
        for d in dirs:
            assert (d / "private_truth.ttl").exists()
            assert (d / "observed_pkg.ttl").exists()
            assert (d / "persona.nq").exists()


def test_parallel_workers_same_output():
    """Serial and parallel generation with same seed must produce identical triple counts."""
    with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
        cg1 = generate(Path(t1), count=4, seed=7, use_llm_narrative=False,
                       sensor_days=7, workers=1)
        cg2 = generate(Path(t2), count=4, seed=7, use_llm_narrative=False,
                       sensor_days=7, workers=2)
        assert sum(1 for _ in cg1) == sum(1 for _ in cg2), (
            "Serial and parallel generation produced different triple counts"
        )
