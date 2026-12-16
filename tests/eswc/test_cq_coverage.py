"""CQ suite and coverage report on personas lacking trips / conditions / devices."""
from __future__ import annotations

from rdflib import RDF, Dataset, Literal, URIRef
from rdflib.namespace import XSD

from privpkg.eval.cq_check import (
    DEFECT, NON_EMPTY, PERSONA_DEPENDENT, classify_persona, run_persona_coverage,
)
from privpkg.namespaces import NAMED_GRAPHS

PRIV = "https://w3id.org/synthpkg/"
SCHEMA = "https://schema.org/"
LLMP = "https://w3id.org/llm-persona#"
DATA = "https://w3id.org/synthpkg/data/AT_student/"


def _bare_persona(path):
    """Persona with a profile and nothing else: no trips, no condition, no devices."""
    ds = Dataset()
    obs = ds.graph(NAMED_GRAPHS["observed_pkg"])
    p = URIRef(DATA + "persona_001")
    occ = URIRef(DATA + "occ")
    obs.add((p, RDF.type, URIRef(LLMP + "LLMPersona")))
    obs.add((p, URIRef(LLMP + "hasFullName"), Literal("A B")))
    obs.add((p, URIRef(PRIV + "archetype"), Literal("retiree")))
    obs.add((p, URIRef(PRIV + "workMode"), Literal("none")))
    obs.add((p, URIRef(LLMP + "hasOccupation"), occ))
    obs.add((occ, URIRef(SCHEMA + "name"), Literal("retired")))
    ds.serialize(path, format="nquads")
    return path


def test_cq_runs_on_persona_without_trips(tmp_path):
    nq = _bare_persona(tmp_path / "persona.nq")
    from pathlib import Path
    queries = Path(__file__).resolve().parents[2] / "queries" / "competency"
    rows = run_persona_coverage(nq, queries)
    by = {r.cq_id: r for r in rows}
    assert by["cq1"].status == NON_EMPTY
    for cq in ("cq3", "cq4", "cq5", "cq6", "cq7", "cq8"):
        assert by[cq].executes, by[cq].error
        assert by[cq].status == PERSONA_DEPENDENT, cq
        assert by[cq].reason, cq
    assert "trip" in by["cq3"].reason


def test_nonempty_data_with_empty_answer_is_defect():
    """Precondition present but zero rows must be flagged, not excused."""
    g = Dataset(default_union=True)
    p, m = URIRef(DATA + "p"), URIRef(DATA + "m")
    g.graph(NAMED_GRAPHS["observed_pkg"]).add(
        (p, URIRef("https://w3id.org/synthpkg/hasMedication"), m))
    from privpkg.fhir_coding import fhir_coding
    fhir_coding(g.graph(NAMED_GRAPHS["observed_pkg"]), m, "http://www.nlm.nih.gov/research/umls/rxnorm", "17767")
    assert classify_persona(g, "cq6", 0)[0] == DEFECT
    assert classify_persona(g, "cq7", 0)[0] == PERSONA_DEPENDENT
    assert classify_persona(g, "cq7", 3)[0] == NON_EMPTY


def test_cq5_counts_non_salary_income():
    """Pension / scholarship / invoice income must answer CQ5 (income, not only salary)."""
    from pathlib import Path
    q = (Path(__file__).resolve().parents[2] / "queries" / "competency" / "cq5.rq").read_text()
    for cat in ("pension", "scholarship", "invoice_income", "salary"):
        g = Dataset(default_union=True)
        obs = g.graph(NAMED_GRAPHS["observed_pkg"])
        p, t = URIRef(DATA + "p"), URIRef(DATA + "t")
        obs.add((p, URIRef(PRIV + "hasTransaction"), t))
        obs.add((t, URIRef(PRIV + "transactionCategory"), Literal(cat)))
        obs.add((t, URIRef(PRIV + "incomeTransaction"), Literal(True)))
        obs.add((t, URIRef(SCHEMA + "price"), Literal("100.0", datatype=XSD.decimal)))
        obs.add((t, URIRef(SCHEMA + "orderDate"), Literal("2024-03-01", datatype=XSD.date)))
        assert len(list(g.query(q))) == 1, cat


def _commuter(path, employer_name, own_business=False):
    ds = Dataset()
    obs = ds.graph(NAMED_GRAPHS["observed_pkg"])
    p, ev, w = URIRef(DATA + "p"), URIRef(DATA + "ev"), URIRef(DATA + "p_location_workplace")
    obs.add((p, URIRef(PRIV + "workMode"), Literal("hybrid")))
    obs.add((ev, URIRef(PRIV + "visitedPlace"), w))
    obs.add((w, URIRef(SCHEMA + "name"), Literal(employer_name)))
    if own_business:     # the persona founded the business it works for
        org = URIRef(DATA + "org_own")
        obs.add((org, URIRef(SCHEMA + "name"), Literal(employer_name, lang="en")))
        obs.add((org, URIRef(SCHEMA + "founder"), p))
    ds.serialize(path, format="nquads")


def test_cq7_commuter_without_route_is_defect_selfemployed_is_not(tmp_path):
    from pathlib import Path
    queries = Path(__file__).resolve().parents[2] / "queries" / "competency"
    _commuter(tmp_path / "a.nq", "Ocado Technology")
    _commuter(tmp_path / "b.nq", "Berger Electrical", own_business=True)
    a = {r.cq_id: r for r in run_persona_coverage(tmp_path / "a.nq", queries)}["cq7"]
    b = {r.cq_id: r for r in run_persona_coverage(tmp_path / "b.nq", queries)}["cq7"]
    assert a.status == DEFECT
    assert b.status == PERSONA_DEPENDENT and "self-employed" in b.reason and "hybrid" in b.reason
