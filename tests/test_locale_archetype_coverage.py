import pytest
from privpkg.config.locale_config import get_locale

# Scope of full-experimentv1 (eval/experiments/full-experimentv1.yaml)
LOCALES = ["AT", "DE"]
ARCHETYPES = ["frequent_traveler", "healthcare_worker", "parent_caregiver", "academic_researcher", "retiree"]
REQUIRED = {"merchant", "category", "amount_eur", "recurring"}


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("archetype", ARCHETYPES)
def test_every_archetype_has_transactions(locale, archetype):
    pool = get_locale(locale).archetype_transactions.get(archetype)
    assert pool, f"{locale}/{archetype} has no transactions pool"
    assert len(pool) >= 5
    for entry in pool:
        assert REQUIRED <= set(entry), entry
        assert entry["amount_eur"] > 0


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("archetype", ARCHETYPES)
def test_pharmacy_merchants_use_the_pharmacy_category(locale, archetype):
    # finance.py and the llm renderer key sensitive-data tagging on this literal
    for entry in get_locale(locale).archetype_transactions[archetype]:
        if "apothek" in entry["merchant"].lower():
            assert entry["category"] == "pharmacy", (locale, archetype, entry)
