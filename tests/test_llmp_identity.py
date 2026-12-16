"""persona identity is emitted with LLMP terms in both graphs."""
from __future__ import annotations

import dataclasses
import datetime
from pathlib import Path

import pytest
from pyshacl import validate
from rdflib import Graph, Literal, RDF, XSD
from rdflib.namespace import FOAF

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.llmp_persona import add_identity, birth_date
from privpkg.generator.phases import _slug
from privpkg.generator.main import _build_narrative
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import BIO, DATA, LLMP, LLMPV, PRIVPKG, SCHEMA
from privpkg.projections import PROJECTIONS, BackgroundKnowledge, build_generator_state

SHAPES = Path(__file__).resolve().parents[1] / "ontology" / "shapes.ttl"


@pytest.fixture(scope="module")
def persona_and_ds():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    nar = _build_narrative(p, None, None)
    state = build_generator_state(p, nar, sensor_days=7)
    kb = BackgroundKnowledge(locale_config=p.locale_config,
                             generation_config=p.generation_config)
    # Only the core projection: it owns the identity emission.
    res = PROJECTIONS["core"](state, kb)
    return p, res


def _graphs(res):
    return res.observed, res.private


def test_persona_typed_llmp_in_both_graphs(persona_and_ds):
    p, ds = persona_and_ds
    me = DATA[p.id]
    for g in _graphs(ds):
        assert (me, RDF.type, LLMP.LLMPersona) in g
        assert (me, RDF.type, PRIVPKG.Persona) not in g


def test_no_legacy_persona_predicates(persona_and_ds):
    p, ds = persona_and_ds
    me = DATA[p.id]
    for g in _graphs(ds):
        for pred in (FOAF.name, SCHEMA.jobTitle, SCHEMA.worksFor, SCHEMA.gender):
            assert (me, pred, None) not in g


def test_identity_nodes(persona_and_ds):
    p, ds = persona_and_ds
    me = DATA[p.id]
    for g in _graphs(ds):
        occ = list(g.objects(me, LLMP.hasOccupation))
        assert len(occ) == 1
        assert str(g.value(occ[0], SCHEMA.name)) == p.job_title
        assert str(g.value(me, LLMP.hasAgentType)).startswith(str(LLMPV))
        assert str(g.value(me, LLMP.hasGender)).startswith(str(LLMPV))
        for lit in ("archetype", "workMode", "heightCm", "weightKg", "bodyMassIndex"):
            assert (me, PRIVPKG[lit], None) in g


def test_age_private_only(persona_and_ds):
    p, ds = persona_and_ds
    me = DATA[p.id]
    obs, priv = _graphs(ds)
    assert (me, LLMP.hasApparentAge, None) not in obs
    assert (DATA[f"{p.id}_age"], None, None) not in obs
    ages = list(priv.objects(me, LLMP.hasApparentAge))
    assert len(ages) == 1
    assert priv.value(ages[0], SCHEMA.value).toPython() == p.age


def test_nationality_private_only(persona_and_ds):
    p, ds = persona_and_ds
    me = DATA[p.id]
    obs, priv = _graphs(ds)
    assert (me, LLMP.hasNationality, None) not in obs
    assert (DATA[f"country_{p.nationality}"], None, None) not in obs
    country = priv.value(me, LLMP.hasNationality)
    assert country == DATA[f"country_{p.nationality}"]
    assert (country, RDF.type, SCHEMA.Country) in priv
    for g in (obs, priv):
        assert (None, SCHEMA.nationality, None) not in g


def test_nationality_not_invented():
    """No sampled nationality -> no nationality triple (no country_code fallback)."""
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = dataclasses.replace(fac.generate_batch(1)[0], nationality="")
    obs, priv = Graph(), Graph()
    add_identity(obs, priv, p)
    assert (None, LLMP.hasNationality, None) not in priv


def test_no_given_family_names(persona_and_ds):
    p, ds = persona_and_ds
    for g in _graphs(ds):
        assert (None, LLMP.hasGivenName, None) not in g
        assert (None, LLMP.hasFamilyName, None) not in g
        assert (DATA[p.id], LLMP.hasFullName, None) in g


def test_birth_private_only(persona_and_ds):
    p, ds = persona_and_ds
    me = DATA[p.id]
    obs, priv = _graphs(ds)
    assert (me, LLMP.hasBirthDate, None) not in obs
    assert (me, LLMP.hasBirthEvent, None) not in obs
    d = priv.value(me, LLMP.hasBirthDate)
    assert d.datatype == XSD.date and d.toPython() == birth_date(p)
    ev = priv.value(me, LLMP.hasBirthEvent)
    assert (ev, RDF.type, BIO.Birth) in priv
    assert priv.value(ev, BIO.date) == d


def test_employer_is_one_organisation_node(persona_and_ds):
    p, ds = persona_and_ds
    me = DATA[p.id]
    for g in _graphs(ds):
        orgs = list(g.objects(me, LLMP.hasAffiliation))
        assert len(orgs) == 1
        assert (orgs[0], RDF.type, SCHEMA.Organization) in g
        assert (orgs[0], RDF.type, FOAF.Organization) in g
        assert len(list(g.objects(orgs[0], SCHEMA.name))) == 1
        # Same IRI the employment-role phase code mints for the current employer.
        assert orgs[0] == DATA[f"org_{_slug(p.employer)[:28]}"]
        # One current position, and it is the employment-role node of the phases code.
        positions = list(g.objects(me, LLMP.hasCareerPosition))
        assert len(positions) == 1
        assert positions[0] == DATA[f"{p.id}_employment_{_current_ordinal(ds, p)}"]


def _current_ordinal(ds, p):
    obs = ds.observed
    roles = [r for r in obs.objects(DATA[p.id], PRIVPKG.hasEmploymentRole)
             if (r, SCHEMA.endDate, None) not in obs]
    assert len(roles) == 1
    return str(roles[0]).rsplit("_", 1)[1]


def test_current_position_is_the_employment_role_node(persona_and_ds):
    p, ds = persona_and_ds
    obs = ds.observed
    pos = obs.value(DATA[p.id], LLMP.hasCareerPosition)
    assert (pos, RDF.type, BIO.Position) in obs
    assert (pos, RDF.type, SCHEMA.EmployeeRole) in obs
    assert (pos, SCHEMA.worksFor, DATA[f"org_{_slug(p.employer)[:28]}"]) in obs
    assert not list(obs.subjects(RDF.type, BIO.Position)) != [pos]
    assert (DATA[f"{p.id}_position_current"], None, None) not in obs


def test_employer_org_is_object_of_a_work_role(persona_and_ds):
    p, ds = persona_and_ds
    obs, _ = _graphs(ds)
    org = obs.value(DATA[p.id], LLMP.hasAffiliation)
    assert (None, SCHEMA.worksFor, org) in obs


def test_unknown_gender_raises(persona_and_ds):
    p, _ = persona_and_ds
    bad = dataclasses.replace(p, sex="X")
    with pytest.raises(KeyError, match="X"):
        add_identity(Graph(), Graph(), bad)


def _persona_with(p, **kw):
    return dataclasses.replace(p, **kw)


def test_birth_date_before_and_after_anchor(persona_and_ds):
    p, _ = persona_and_ds
    anchor = p.generation_config.timeline_anchor
    before = _persona_with(p, birth_month_day="01-01", age=30)
    after = _persona_with(p, birth_month_day="12-31", age=30)
    assert birth_date(before) == datetime.date(anchor.year - 30, 1, 1)
    # Birthday not yet reached on the anchor date -> one year older base.
    assert birth_date(after) == datetime.date(anchor.year - 31, 12, 31)
    assert (anchor - birth_date(after)).days // 365 in (30, 31)


@pytest.mark.filterwarnings("ignore::DeprecationWarning:rdflib")
def test_birth_date_leap_day(persona_and_ds):
    p, _ = persona_and_ds
    anchor = p.generation_config.timeline_anchor
    # anchor 2024-01-01: 02-29 is after the anchor, so year = anchor.year - age - 1
    leap = _persona_with(p, birth_month_day="02-29", age=anchor.year - 1 - 2000)
    assert birth_date(leap) == datetime.date(2000, 2, 29)
    off = _persona_with(p, birth_month_day="02-29", age=anchor.year - 1 - 2001)
    assert birth_date(off) == datetime.date(2000, 2, 29)


@pytest.mark.filterwarnings("ignore::DeprecationWarning:rdflib")
def test_persona_shape_conforms(persona_and_ds):
    _, ds = persona_and_ds
    _, priv = _graphs(ds)
    data = Graph()
    for t in priv:
        data.add(t)
    conforms, _, text = validate(data, shacl_graph=str(SHAPES), inference="none")
    assert conforms, text
