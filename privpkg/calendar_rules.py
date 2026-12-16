"""Shared calendar and opening-hours rules, used by the generator and the behavioural evaluator."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path

import yaml

from privpkg.config.locale_config import get_locale

OPENING_HOURS_YAML = Path(__file__).parent / "config" / "opening_hours.yaml"

#: Place types whose visits are physical activity (skipped on immobilising flare days).
ACTIVE_PLACE_TYPES = frozenset({"gym", "pool", "park"})

def commutes_to_workplace(persona) -> bool:
    """True when the persona travels to a workplace or campus (not remote). Gig workers and the
    self-employed have no fixed workplace (``realism.no_commute_archetypes``, ``no_commute_employer_types``)."""
    cfg = persona.generation_config.realism if getattr(persona, "generation_config", None) else {}
    if persona.archetype in cfg.get("no_commute_archetypes", []) \
            or getattr(persona, "employer_type", None) in cfg.get("no_commute_employer_types", []):
        return False
    return bool(persona.employer
                or str(persona.archetype).endswith("student")) \
        and persona.work_mode != "remote"


_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _expand_days(key: str) -> list[int]:
    if "-" in key:
        a, b = key.split("-", 1)
        return list(range(_DAYS.index(a), _DAYS.index(b) + 1))
    return [_DAYS.index(key)]


def _parse_value(v):
    if v in ("closed", "open"):
        return v
    a, b = v.split("-")
    return time.fromisoformat(a), time.fromisoformat(b)


def _parse_table(raw: dict) -> dict:
    """{locale: {place_type: {"days": {0..6: value}, "holiday": value|None}}}"""
    out: dict = {}
    for locale, types in raw.items():
        out[locale] = {}
        for ptype, spec in types.items():
            days: dict = {}
            holiday = None
            for key, val in spec.items():
                if key == "holiday":
                    holiday = _parse_value(val)
                else:
                    for d in _expand_days(key):
                        days[d] = _parse_value(val)
            out[locale][ptype] = {"days": days, "holiday": holiday}
    return out


@lru_cache(maxsize=1)
def _load() -> tuple[dict, dict]:
    with OPENING_HOURS_YAML.open() as fh:
        raw = yaml.safe_load(fh)
    tx_types = dict(raw.pop("transaction_place_type"))
    return _parse_table(raw), tx_types


def _hours_table() -> dict:
    return _load()[0]


def place_type_for_category(category: str) -> str | None:
    """Place type whose opening hours constrain a transaction category, if any."""
    return _load()[1].get(category)


@lru_cache(maxsize=256)
def _holidays_year(country: str, year: int) -> frozenset[date]:
    return frozenset(get_locale(country).get_holidays(year))


@lru_cache(maxsize=64)
def holidays_for(country: str, start: date, end: date) -> frozenset[date]:
    out: set[date] = set()
    for y in range(start.year, end.year + 1):
        out |= _holidays_year(country, y)
    return frozenset(out)


def is_holiday(country: str, d: date) -> bool:
    return d in _holidays_year(country, d.year)


def is_workday(country: str, d: date) -> bool:
    return d.weekday() < 5 and not is_holiday(country, d)


def day_hours(country: str, place_type: str, d: date):
    """"open", "closed", (open, close) times, or None for an unknown place type."""
    table = _hours_table()
    spec = table.get(country, {}).get(place_type) or table["_default"].get(place_type)
    if spec is None:
        return None
    if is_holiday(country, d) and spec["holiday"] is not None:
        return spec["holiday"]
    return spec["days"].get(d.weekday())


def is_open_on(country: str, place_type: str, d: date) -> bool:
    h = day_hours(country, place_type, d)
    return h is None or h != "closed"


def next_open_day(country: str, place_type: str, d: date, max_days: int = 7) -> date:
    for i in range(max_days + 1):
        cand = d + timedelta(days=i)
        if is_open_on(country, place_type, cand):
            return cand
    return d


def is_blocked(d: date, ranges: Iterable[tuple[date, date]] | None) -> bool:
    """True if ``d`` falls inside any inclusive (start, end) range; None/empty means False."""
    return bool(ranges) and any(s <= d <= e for s, e in ranges)


def overlaps(busy: Iterable[tuple[datetime, datetime]], start: datetime, end: datetime) -> bool:
    """True if [start, end) overlaps any half-open busy interval."""
    return any(s < end and start < e for s, e in busy)


def shift_into_open(
    country: str,
    place_type: str,
    dt: datetime,
    blocked_ranges: Iterable[tuple[date, date]] | None = None,
    max_days: int = 7,
) -> datetime | None:
    """Move ``dt`` to the next open day (clamping the time into opening hours).

    With ``blocked_ranges`` the target day must also not be blocked; returns None if no
    qualifying day exists within ``max_days``. Without it, behaviour is unchanged
    (falls back to the same date when nothing opens).
    """
    if blocked_ranges:
        day = next(
            (c for c in (dt.date() + timedelta(days=i) for i in range(max_days + 1))
             if is_open_on(country, place_type, c) and not is_blocked(c, blocked_ranges)),
            None,
        )
        if day is None:
            return None
    else:
        day = next_open_day(country, place_type, dt.date(), max_days)
    t = dt.time()
    h = day_hours(country, place_type, day)
    if isinstance(h, tuple):
        if t < h[0]:
            t = h[0]
        elif t >= h[1]:  # hours are half-open [open, close)
            t = (datetime.combine(day, h[1]) - timedelta(minutes=1)).time()
    return datetime.combine(day, t)
