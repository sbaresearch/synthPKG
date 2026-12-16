"""Contracts introduced or repaired in September 2026.

Each test here pins a behaviour that was previously unasserted and that a
plausible refactor could silently undo. The gender/name defect in particular
survived months precisely because nothing checked it.
"""
from __future__ import annotations

import pytest
from rdflib import Graph

from privpkg.config.locale_config import get_locale
from privpkg.generator.personas import (ARCHETYPES, PersonaFactory,
                                        validate_archetypes)
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG


# --- names agree with schema:gender -----------------------------------------

_FEMALE_FIRST = {"Claudia", "Irma", "Bernadette", "Doreen", "Cynthia", "Célina",
                 "Geneviève", "Elizabeth", "Natalie", "Autumn", "Christina",
                 "Rhonda", "Frida", "Annabella", "Daniela", "Melanie", "Ariana", "Alice",
                 "Karolin", "Jennifer", "Thea", "Danielle", "Sharon", "Jemma", "Katelyn"}
_MALE_FIRST = {"Eduard", "Alexandar", "Benjamin", "Emanuel", "Alexandre",
               "Winfried", "Eugène", "Bernard", "Nigel", "Stephen", "Lee",
               "Craig", "William", "Marcus", "Thomas", "Tristan", "Michael", "Cristiano",
               "Aloys", "Sébastien", "Xavier", "Scott", "Conor", "Todd", "Cory", "John", "Joseph",
               "Ryan"}


#: Persona sampling grounds locations against OSM, so it is the expensive part
#: of this file. Draw each locale's cohort once and let every name-level check
#: share it.
@pytest.fixture(scope="module")
def cohorts():
    out = {}
    for cc in ("AT", "DE", "FR", "GB", "US"):
        factory = PersonaFactory(seed=42, locale_config=get_locale(cc))
        out[cc] = [factory.generate() for _ in range(6)]
    return out


def test_generated_names_do_not_contradict_sex(cohorts):
    """A female persona must not be given a conventionally male given name.

    Only names in the curated lists are judged, so the test cannot fail merely
    because a locale name pool changed.
    """
    judged = 0
    for cc, people in cohorts.items():
        for p in people:
            first = p.name.split()[0]
            if first in _FEMALE_FIRST:
                judged += 1
                assert p.sex == "female", f"[{cc}] {p.name} sampled as {p.sex}"
            elif first in _MALE_FIRST:
                judged += 1
                assert p.sex == "male", f"[{cc}] {p.name} sampled as {p.sex}"
    assert judged >= 5, "too few judgeable names drawn — extend the name lists"


def test_courtesy_titles_are_stripped(cohorts):
    """Faker's gendered generators prepend Herr/Frau/Mr/Ms; personas must not."""
    for cc, people in cohorts.items():
        for p in people:
            for pfx in ("Herr ", "Frau ", "Mr ", "Mrs ", "Ms ", "Miss "):
                assert not p.name.startswith(pfx), \
                    f"[{cc}] unstripped courtesy title: {p.name}"


def test_sex_distribution_is_not_degenerate(cohorts):
    """Both sexes must occur — a fix that pinned every persona to one value
    would satisfy the agreement tests above but break the population."""
    sexes = {p.sex for people in cohorts.values() for p in people}
    assert sexes == {"male", "female"}, f"degenerate sex distribution: {sexes}"


# --- archetypes come from configuration -------------------------------------

def test_archetypes_are_the_configured_ones():
    """ARCHETYPES is a view on generation.yaml, not a second copy."""
    assert list(ARCHETYPES) == list(DEFAULT_GEN_CONFIG.archetypes)


def test_incomplete_archetype_is_rejected_at_construction():
    import copy
    cfg = copy.deepcopy(DEFAULT_GEN_CONFIG)
    cfg.archetypes["night_nurse"] = {"work_mode": "onsite"}
    with pytest.raises(ValueError) as exc:
        validate_archetypes(cfg)
    msg = str(exc.value)
    assert "night_nurse" in msg
    assert "age_ranges" in msg          # the missing-stratum hint is included
    assert "travel_frequency" in msg    # and every missing key, not just one


def test_shipped_configuration_validates():
    validate_archetypes(DEFAULT_GEN_CONFIG)


# --- the locale parameter is honoured ---------------------------------------

def test_locale_parameter_selects_the_locale():
    """It was accepted and silently ignored before 2026-09-16."""
    assert PersonaFactory(seed=42, locale="FR").generate().country_code == "FR"
    assert PersonaFactory(seed=42, locale="en_GB").generate().country_code == "GB"
    assert PersonaFactory(seed=42).generate().country_code == "AT"      # default


def test_explicit_locale_config_wins_over_locale_string():
    f = PersonaFactory(seed=42, locale="fr_FR", locale_config=get_locale("DE"))
    assert f.generate().country_code == "DE"


# --- background knowledge is an RDF input -----------------------------------

def test_background_graph_loads_from_rdf_and_covers_every_condition():
    from privpkg.generator.background import (add_background_knowledge,
                                              check_background_coverage)
    g = Graph()
    source = add_background_knowledge(g)
    assert source.startswith("file:"), "shipped Turtle file should be preferred"
    assert len(g) > 0
    assert check_background_coverage(g) == []


def test_condition_world_facts_come_from_the_graph(tmp_path, monkeypatch):
    """The configuration must resolve its world facts, not restate them.

    Until 2026-09-20 this test compared the shipped file against a graph rebuilt
    from `generation.yaml` -- which by then read its labels, medications and
    specialties out of that same file, so the comparison was circular and
    passed no matter what. The real invariant is directional: take a condition
    out of the graph and config loading must fail.
    """
    from privpkg.config.generation_config import GenerationConfig
    from privpkg.generator.background import DEFAULT_BACKGROUND_TTL

    from privpkg.namespaces import BACKGROUND as DATA

    g = Graph()
    g.parse(str(DEFAULT_BACKGROUND_TTL), format="turtle")
    # Drop the type 2 diabetes condition, the running example's target.
    for triple in list(g.triples((DATA["condition_44054006"], None, None))):
        g.remove(triple)
    stub = tmp_path / "background.ttl"
    g.serialize(str(stub), format="turtle")
    monkeypatch.setenv("SYNTHPKG_BACKGROUND_KG", str(stub))

    with pytest.raises(ValueError, match="background knowledge graph"):
        GenerationConfig.from_yaml()


def test_background_file_is_required(tmp_path, monkeypatch):
    """There is no fallback: no file, no dataset."""
    from privpkg.generator.background import add_background_knowledge

    monkeypatch.setenv("SYNTHPKG_BACKGROUND_KG", str(tmp_path / "absent.ttl"))
    with pytest.raises(FileNotFoundError):
        add_background_knowledge(Graph())


def test_incomplete_background_file_is_rejected(tmp_path):
    from privpkg.generator.background import add_background_knowledge
    stub = tmp_path / "background.ttl"
    stub.write_text("@prefix x: <http://example.org/> . x:a x:b x:c .\n")
    with pytest.raises(ValueError, match="does not cover"):
        add_background_knowledge(Graph(), source=stub)


# --- the disclosure policy ---------------------------------------------------

def test_disclosure_policy_is_declared_and_non_trivial():
    from privpkg.eval.post_refine import PRIVATE_ONLY_PREDICATES
    assert len(PRIVATE_ONLY_PREDICATES) >= 25
    assert len(set(PRIVATE_ONLY_PREDICATES)) == len(PRIVATE_ONLY_PREDICATES)
    names = {str(p).rsplit("/", 1)[-1].rsplit("#", 1)[-1]
             for p in PRIVATE_ONLY_PREDICATES}
    # the families whose disclosure would defeat the benchmark's premise
    for required in ("hasCondition", "diagnosisDate", "hasSalaryIncome",
                     "lifePartnerOf", "estrangedRelativeOf", "supportGroupContactOf",
                     "secretFriendOf", "hasCommunity", "hasNationality",
                     "hasApparentAge", "hasGoal", "hasTraitAssessment"):
        assert required in names, f"{required} dropped from the policy"


def test_private_list_after_llmp_reuse():
    """52 -> 52, composition changes (LLMP reused directly in public data)."""
    from privpkg.namespaces import LLMP, PRIVPKG
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES
    removed = {LLMP["hasLifeEvent"], LLMP["hasPreference"], PRIVPKG["hasRelationshipStatus"]}
    added = {PRIVPKG["hasPrivateLifeEvent"], PRIVPKG["hasDietaryPreference"],
             LLMP["hasRelationshipEvent"]}
    got = set(PRIVATE_ONLY_PREDICATES)
    assert got & removed == set()
    assert added <= got
    assert len(PRIVATE_ONLY_PREDICATES) == len(got) == 52
