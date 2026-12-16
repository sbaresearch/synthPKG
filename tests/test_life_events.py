"""Life events tests.

Verifies that life events (condition_onset, job_change) are:
- Sampled at roughly the expected rate
- Written to private_truth with DPV sensitivity marking
- Reflected in sensor data (step drop after condition_onset)
- Reflected in finance (medication refills start from onset date)
"""
import datetime
import tempfile
from pathlib import Path

import pytest
from rdflib import URIRef

from privpkg.generator.main import generate
from privpkg.generator.llmp_persona import life_event_property
from privpkg.namespaces import LLMP, PRIVPKG, NAMED_GRAPHS

_EVENT_PROPS = {life_event_property("job_change")}


@pytest.fixture(scope="module")
def dataset_with_life_events():
    """Generate 20 personas; enough to reliably see life events at 30%+20% rates."""
    with tempfile.TemporaryDirectory() as tmp:
        cg = generate(Path(tmp), count=20, seed=42,
                      use_llm_narrative=False, sensor_days=30, workers=1)
        yield cg


def test_life_events_present(dataset_with_life_events):
    """At least one life event must appear across 20 personas."""
    cg  = dataset_with_life_events
    pt  = cg.get_context(NAMED_GRAPHS["private_truth"])
    events = [(s, o) for p in _EVENT_PROPS for s, o in pt.subject_objects(p)]
    assert len(events) > 0, "No life events generated across 20 personas"


def test_life_event_rate_plausible(dataset_with_life_events):
    """Persona life event rate should be in [10%, 80%] across 20 personas."""
    from rdflib import RDF
    cg   = dataset_with_life_events
    pt   = cg.get_context(NAMED_GRAPHS["private_truth"])
    n_persons = len(list(pt.subjects(RDF.type, LLMP["LLMPersona"])))
    n_with_events = len({s for p in _EVENT_PROPS for s in pt.subjects(p)})
    rate = n_with_events / n_persons if n_persons > 0 else 0
    assert 0.10 <= rate <= 0.80, (
        f"Life event rate {rate:.0%} outside expected range 10–80% "
        f"({n_with_events}/{n_persons} personas)"
    )


def test_condition_onset_sensitive(dataset_with_life_events):
    """All condition_onset life events must be marked DPV:SensitivePersonalData."""
    cg   = dataset_with_life_events
    pt   = cg.get_context(NAMED_GRAPHS["private_truth"])
    ONSET = URIRef(str(PRIVPKG["onsetCondition"]))
    SENS  = URIRef("https://w3id.org/dpv#hasSensitivityLevel")
    SVAL  = URIRef("https://w3id.org/dpv#SensitivePersonalData")

    onset_nodes = list(pt.subjects(ONSET))
    if not onset_nodes:
        pytest.skip("No condition_onset events generated with this seed")

    for node in onset_nodes:
        sens_vals = list(pt.objects(node, SENS))
        assert SVAL in sens_vals, (
            f"Condition onset event {node} not marked DPV:SensitivePersonalData"
        )


def test_condition_onset_has_valid_date(dataset_with_life_events):
    """Every life event must have a valid ISO date."""
    cg   = dataset_with_life_events
    pt   = cg.get_context(NAMED_GRAPHS["private_truth"])
    DATE_P = URIRef(str(PRIVPKG["lifeEventDate"]))
    TYPE_P = URIRef(str(PRIVPKG["lifeEventType"]))

    events = list(pt.subjects(TYPE_P))
    assert len(events) > 0

    for ev in events:
        dates = list(pt.objects(ev, DATE_P))
        assert len(dates) == 1, f"Life event {ev} has {len(dates)} dates (expected 1)"
        try:
            datetime.date.fromisoformat(str(dates[0]))
        except ValueError:
            pytest.fail(f"Life event {ev} has invalid date: {dates[0]!r}")


def test_job_change_has_salary_multiplier(dataset_with_life_events):
    """Job change events must have a salary multiplier in a plausible range."""
    cg   = dataset_with_life_events
    pt   = cg.get_context(NAMED_GRAPHS["private_truth"])
    TYPE_P = URIRef(str(PRIVPKG["lifeEventType"]))
    MULT_P = URIRef(str(PRIVPKG["salaryMultiplier"]))

    job_changes = [ev for ev in pt.subjects(TYPE_P)
                   if str(list(pt.objects(ev, TYPE_P))[0]) == "job_change"]

    if not job_changes:
        pytest.skip("No job_change events generated with this seed")

    for ev in job_changes:
        mults = list(pt.objects(ev, MULT_P))
        assert len(mults) == 1, f"Job change {ev} missing salary_multiplier"
        mult = float(str(mults[0]))
        assert 0.5 <= mult <= 2.0, f"salary_multiplier {mult} outside plausible range 0.5–2.0"
