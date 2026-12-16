"""Regression: a persona's first name must come from the pool of its sex.

Faker 40.x lists the male name "Olav" in the de_DE *female* pool, so
seed 1 / DE / student produced a woman called "Olav Wesack".
"""
import importlib

import pytest
from faker import Faker

from privpkg.config.locale_config import get_locale
from privpkg.generator.personas import CURATED_MISFILED_FIRST_NAMES, PersonaFactory, _sample_name

LOCALES = ["AT", "DE", "FR", "GB", "US"]


def _pools(country):
    P = importlib.import_module(
        f"faker.providers.person.{get_locale(country).faker_locale}").Provider
    return {"female": set(P.first_names_female), "male": set(P.first_names_male)}


def test_seed1_de_student_woman_is_not_olav():
    p = PersonaFactory(seed=1, locale="DE").generate("student")
    assert p.sex == "female"
    assert "Olav" not in p.name.split()


def _first_name(tokens, pools):
    """First token that is a known first name (skips titles and prefixes)."""
    known = pools["female"] | pools["male"]
    return next((t for t in tokens if t in known), None)


@pytest.mark.parametrize("country", LOCALES)
@pytest.mark.parametrize("sex", ["female", "male"])
def test_sampled_name_is_not_cross_listed_in_other_sex_pool(country, sex):
    """Catches only cross-listing: a name drawn for one sex that is in the
    other sex's pool only. It cannot detect a name misfiled in a single pool
    (the Olav class) nor a first name hidden behind an unknown token; the
    seed-1 DE regression test and the curated denylist cover that class."""
    pools = _pools(country)
    fake = Faker(get_locale(country).faker_locale)
    for seed in range(1, 301):
        Faker.seed(seed)
        tokens = _sample_name(fake, sex).replace("-", " ").split()
        assert not set(tokens) & CURATED_MISFILED_FIRST_NAMES[sex], (seed, tokens)
        first = _first_name(tokens, pools)
        assert first is None or first in pools[sex], (seed, sex, tokens)
