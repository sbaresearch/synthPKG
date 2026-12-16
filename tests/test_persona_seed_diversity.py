"""Persona seeds depend on (base seed, locale, archetype, index); Core-like grids are diverse.

Regression for the Core 2026 release: the seed was base*1000 + index, so every
(locale, archetype) group built with seed 2026 produced persona seed 2026001
and the same name, city and birth date (11 of 12 personas per locale shared a name).
"""
from __future__ import annotations

import os
from collections import Counter, defaultdict

import pytest

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.llmp_persona import birth_date
from privpkg.generator.personas import PersonaFactory, persona_seed
from privpkg.offline import strict_offline

LOCALES = ["AT", "DE", "FR", "GB", "US"]
ARCHETYPES = list(DEFAULT_GEN_CONFIG.archetypes)


# No network: uncached OSM cities fall back to Faker addresses. The city is chosen before OSM
# grounding, so names, cities and birth dates do not depend on geodata.
pytestmark = pytest.mark.no_osm


@pytest.fixture(scope="module", autouse=True)
def _no_network():
    with strict_offline():
        yield


def test_persona_seed_is_stable_and_depends_on_every_component():
    s = persona_seed(2026, "AT", "student", 1)
    assert s == persona_seed(2026, "AT", "student", 1)
    assert 0 <= s < 2 ** 31
    others = {persona_seed(2027, "AT", "student", 1), persona_seed(2026, "DE", "student", 1),
              persona_seed(2026, "AT", "retiree", 1), persona_seed(2026, "AT", "student", 2)}
    assert s not in others and len(others) == 4


def test_generate_uses_persona_seed():
    p = PersonaFactory(seed=2026, locale="FR").generate("retiree")
    assert p.seed == persona_seed(2026, "FR", "retiree", 1)


def test_generation_is_deterministic():
    a = PersonaFactory(seed=7, locale="GB").generate_batch(2, archetype="expat")
    b = PersonaFactory(seed=7, locale="GB").generate_batch(2, archetype="expat")
    assert [(p.name, p.home_city, p.birth_month_day, p.age, p.street_address) for p in a] == \
           [(p.name, p.home_city, p.birth_month_day, p.age, p.street_address) for p in b]


def test_persona_does_not_depend_on_factory_history():
    """The second persona of a factory equals the second persona regardless of what the first was."""
    fac = PersonaFactory(seed=11, locale="DE")
    fac.generate("student")
    second = fac.generate("retiree")
    fac3 = PersonaFactory(seed=11, locale="DE")
    fac3.generate("tradesperson")
    again = fac3.generate("retiree")
    assert (again.name, again.age, again.home_city) == (second.name, second.age, second.home_city)


@pytest.fixture(scope="module")
def core_grid():
    """The 60 Core configurations (one persona per locale x archetype, seed 2026), no LLM."""
    os.environ["SYNTHPKG_ALLOW_NO_OSM"] = "1"   # module scope runs before the per-test marker env
    try:
        return [PersonaFactory(seed=2026, locale_config=get_locale(loc)).generate(arch)
                for loc in LOCALES for arch in ARCHETYPES]
    finally:
        os.environ.pop("SYNTHPKG_ALLOW_NO_OSM", None)


def test_core_grid_names_are_distinct(core_grid):
    assert len(core_grid) == 60
    assert len({p.name for p in core_grid}) == 60


def test_core_grid_birthdates_are_distinct(core_grid):
    dates = [birth_date(p) for p in core_grid]
    assert len(set(dates)) == 60


def test_core_grid_home_cities_spread_per_locale(core_grid):
    by_loc = defaultdict(list)
    for p in core_grid:
        by_loc[p.country_code].append(p.home_city)
    for loc, cities in by_loc.items():
        top = Counter(cities).most_common(1)[0][1]
        assert len(set(cities)) >= 6, (loc, Counter(cities))
        assert top <= 4, (loc, Counter(cities))


def test_core_grid_contact_names_do_not_collide(core_grid):
    """Doctor, co-author and family contact names: no full name shared by two personas."""
    owners = defaultdict(set)
    for i, p in enumerate(core_grid):
        for n in (f"{p.doctor_first} {p.doctor_last}", p.coauthor_name, p.family_contact_name, p.name):
            if n:
                owners[n].add(i)
    shared = {n: o for n, o in owners.items() if len(o) > 1}
    assert not shared, shared


def test_core_grid_names_carry_no_title(core_grid):
    """en_GB Faker emits "Dr " without a period; only academic and healthcare archetypes keep titles."""
    for p in core_grid:
        if p.archetype not in ("academic_researcher", "healthcare_worker"):
            assert not p.name.startswith(("Dr", "Prof", "Mr", "Mrs", "Ms", "Miss")), p.name


def test_core_grid_sex_is_diverse_per_archetype_and_locale(core_grid):
    """Sex is drawn per persona (stratified over locales): no archetype and no locale is all one sex."""
    by_arch, by_loc = defaultdict(Counter), defaultdict(Counter)
    for p in core_grid:
        by_arch[p.archetype][p.sex] += 1
        by_loc[p.country_code][p.sex] += 1
    for k, c in {**by_arch, **by_loc}.items():
        assert set(c) == {"female", "male"}, (k, c)


def test_sex_probabilities_allow_both_sexes_in_five_locales():
    probs = DEFAULT_GEN_CONFIG.biometrics["sex_female_prob"]
    assert set(probs) == set(ARCHETYPES)
    assert all(0.2 <= p <= 0.8 for p in probs.values()), probs


def test_sex_quantile_is_stratified_and_uniform_per_persona():
    from privpkg.generator.personas import sex_quantile
    qs = sorted(sex_quantile(7, loc, "retiree", 1) for loc in LOCALES)
    gaps = [b - a for a, b in zip(qs, qs[1:])]
    assert all(abs(g - 0.2) < 1e-9 for g in gaps)
    assert all(0 <= q < 1 for q in qs)
