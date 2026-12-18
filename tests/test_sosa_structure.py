"""SOSA is modelled as SOSA: every observation is made by a sosa:Sensor that is
hosted by a sosa:Platform, and its feature of interest is the persona.

Light test: one persona, forced to carry the conditions that add blood-pressure,
HbA1c and lab observations.
"""
from __future__ import annotations

import datetime
import re

import pytest
from rdflib import ConjunctiveGraph, Graph, RDF, XSD, Literal

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import DATA, NAMED_GRAPHS, PRIVPKG, SOSA

OBS = SOSA["Observation"]


@pytest.fixture(scope="module")
def run():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    p.health_profiles = ["hypertension", "diabetes", "depression"]
    nar = _build_narrative(p, None, None)
    cg = ConjunctiveGraph()
    generate_persona(p, cg, nar, sensor_days=20)
    return p, cg.get_context(NAMED_GRAPHS["observed_pkg"]), cg.get_context(NAMED_GRAPHS["private_truth"])


def _prop(g, o):
    return str(g.value(o, SOSA["observedProperty"])).rsplit("/", 1)[-1]


def test_every_observation_has_sensor_platform_and_foi(run):
    p, obs, _ = run
    observations = list(obs.subjects(RDF.type, OBS))
    assert observations
    (me,) = set(obs.subjects(PRIVPKG["usesDevice"], None))
    for o in observations:
        sensors = list(obs.objects(o, SOSA["madeBySensor"]))
        assert len(sensors) == 1, o
        assert (sensors[0], RDF.type, SOSA["Sensor"]) in obs, o
        hosts = list(obs.objects(sensors[0], SOSA["isHostedBy"]))
        assert len(hosts) == 1 and (hosts[0], RDF.type, SOSA["Platform"]) in obs, o
        assert list(obs.objects(o, SOSA["hasFeatureOfInterest"])) == [me], o


def test_no_madeObservation_shortcut(run):
    _, obs, priv = run
    for g in (obs, priv):
        assert (None, SOSA["madeObservation"], None) not in g


def test_result_time_is_xsd_datetime(run):
    _, obs, _ = run
    times = {}
    for o in obs.subjects(RDF.type, OBS):
        (t,) = obs.objects(o, SOSA["resultTime"])
        assert isinstance(t, Literal) and t.datatype == XSD.dateTime, (o, t)
        datetime.datetime.fromisoformat(str(t))
        times[o] = str(t)
    labs = [t for o, t in times.items() if "_labobs_" in str(o)]
    daily = [t for o, t in times.items() if _prop(obs, o) in ("steps", "sleep", "resting_hr")]
    assert labs and all(t.endswith("T08:00:00") for t in labs)
    assert daily and all(t.endswith("T23:59:59") for t in daily)


def test_sensor_kinds(run):
    _, obs, _ = run
    kinds = {}
    for o in obs.subjects(RDF.type, OBS):
        s = obs.value(o, SOSA["madeBySensor"])
        kinds.setdefault(_prop(obs, o), set()).add(str(s).rsplit("_", 1)[-1])
    # blood pressure comes from a cuff, never from the wrist wearable
    assert kinds["blood_pressure_systolic"] == {"cuff"} == kinds["blood_pressure_diastolic"]
    assert kinds["steps"] == {"wearable"}
    assert kinds["weight"] == kinds["bmi"] == {"scale"}
    lab_props = [k for k in kinds if k.endswith("_Score") or k in ("Fasting_Glucose", "Lipid_Panel_LDL")]
    assert lab_props and all(kinds[k] == {"lab"} for k in lab_props)


def test_wearable_does_not_emit_hba1c(run):
    _, obs, _ = run
    assert not [o for o in obs.subjects(SOSA["observedProperty"], PRIVPKG["HbA1c"])
                if "_obs_HbA1c_" in str(o)]


def test_bmi_is_observable_property_not_persona_attribute(run):
    p, obs, priv = run
    (me,) = set(obs.subjects(PRIVPKG["usesDevice"], None))
    for g in (obs, priv):
        assert (me, PRIVPKG["bmi"], None) not in g
    assert (None, SOSA["observedProperty"], PRIVPKG["bmi"]) in obs


def test_shapes_accept_the_emitted_sosa_pattern(run):
    """C8: the observation and sensor shapes hold on the emitted graph."""
    import pyshacl
    from pathlib import Path
    from rdflib.namespace import SH
    _, obs, _ = run
    shapes = Graph().parse(Path(__file__).resolve().parent.parent / "ontology" / "shapes.ttl")
    data = Graph()
    for t in obs:
        data.add(t)
    _, results, _ = pyshacl.validate(data, shacl_graph=shapes, inference="none")
    checked = set(obs.subjects(RDF.type, OBS)) | set(obs.subjects(RDF.type, SOSA["Sensor"]))
    bad = [str(f) for f in results.objects(None, SH.focusNode) if f in checked]
    assert not bad, bad[:5]


def test_persona_emits_body_mass_index_not_bmi(run):
    from privpkg.generator.llmp_persona import add_identity
    p, _, _ = run
    obs, priv = Graph(), Graph()
    add_identity(obs, priv, p)
    for g in (obs, priv):
        assert (DATA[p.id], PRIVPKG["bodyMassIndex"], Literal(p.bmi, datatype=XSD.decimal)) in g
        assert (DATA[p.id], PRIVPKG["bmi"], None) not in g
