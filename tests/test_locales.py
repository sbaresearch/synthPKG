"""Locale system tests.

Verifies that all 5 locale YAML files load correctly and produce
the expected holiday counts.
"""
import pytest

from privpkg.config.locale_config import get_locale


EXPECTED_HOLIDAYS = {
    "AT": 13,   # 9 fixed + 4 Easter-relative
    "US": 11,   # 5 fixed + 6 nth-weekday federal
    "DE": 9,    # 9 federal (no regional)
    "GB": 8,    # England & Wales bank holidays
    "FR": 11,   # 8 fixed + 3 Easter-relative
}


@pytest.mark.parametrize("country_code,expected", EXPECTED_HOLIDAYS.items())
def test_locale_loads(country_code, expected):
    """Each locale must load without error and have correct holiday count."""
    lc = get_locale(country_code)
    assert lc is not None
    assert lc.country_code == country_code


@pytest.mark.parametrize("country_code,expected", EXPECTED_HOLIDAYS.items())
def test_holiday_count(country_code, expected):
    """Holiday count must match the documented national calendar."""
    lc = get_locale(country_code)
    holidays = lc.get_holidays(2025)
    assert len(holidays) == expected, (
        f"{country_code}: expected {expected} holidays in 2025, got {len(holidays)}: {sorted(holidays)}"
    )


def test_locale_currency():
    """EUR/USD/GBP currencies are correct per locale."""
    assert get_locale("AT").currency == "EUR"
    assert get_locale("DE").currency == "EUR"
    assert get_locale("FR").currency == "EUR"
    assert get_locale("US").currency == "USD"
    assert get_locale("GB").currency == "GBP"


def test_locale_salary_template():
    """Salary label templates must contain {employer} placeholder."""
    for cc in EXPECTED_HOLIDAYS:
        lc = get_locale(cc)
        assert "{employer}" in lc.salary_label_template, (
            f"{cc}: salary_label_template missing {{employer}}: {lc.salary_label_template!r}"
        )


def test_locale_coworking_types():
    """Each locale must provide at least one coworking place type."""
    for cc in EXPECTED_HOLIDAYS:
        lc = get_locale(cc)
        assert len(lc.coworking_place_types) >= 1, (
            f"{cc}: coworking_place_types is empty"
        )


def test_at_easter_relative_holidays():
    """Austria: Easter-relative holidays shift correctly between years."""
    lc = get_locale("AT")
    h2024 = lc.get_holidays(2024)
    h2025 = lc.get_holidays(2025)
    # Easter 2024 = March 31; Easter 2025 = April 20
    # Ostermontag 2024 = April 1; 2025 = April 21
    import datetime
    assert datetime.date(2024, 4, 1)  in h2024, "Ostermontag 2024 missing"
    assert datetime.date(2025, 4, 21) in h2025, "Ostermontag 2025 missing"


def test_us_thanksgiving():
    """US: Thanksgiving must be the 4th Thursday of November."""
    import datetime
    lc = get_locale("US")
    h2024 = lc.get_holidays(2024)
    # 4th Thursday of November 2024 = November 28
    assert datetime.date(2024, 11, 28) in h2024, "Thanksgiving 2024 missing"
