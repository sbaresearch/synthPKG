"""
Temporal utilities for realistic event generation.

Key findings from literature:
- Human activity is BURSTY: inter-event times are heavy-tailed (Weibull β<1),
  not Poisson (Barabási 2005; Karsai et al. 2011)
- Events follow circadian + weekly rhythms (Karsai et al. arXiv:1101.0377)
- Calendar events cluster in busy weeks; quiet weeks follow

API: all functions take a random.Random instance for reproducibility.
"""
from __future__ import annotations

import datetime
import math
import random
from collections.abc import Sequence

from rdflib import Literal, XSD

from privpkg.calendar_rules import is_blocked


# ---------------------------------------------------------------------------
# Circadian envelopes: probability mass per hour of day per event type
# Based on general burstiness + time-of-day studies
# ---------------------------------------------------------------------------

_HOURLY_WEIGHT: dict[str, list[float]] = {
    # Work meetings peak 9am–4pm weekdays
    "work": [0,0,0,0,0,0,0,0.5,1,3,4,3,2,3,4,3,2,1,0.5,0,0,0,0,0],
    # Medical appointments peak 8am–12pm
    "medical": [0,0,0,0,0,0,0,1,3,4,4,3,2,1,1,0.5,0,0,0,0,0,0,0,0],
    # Personal events cluster evenings and weekends
    "personal": [0,0,0,0,0,0,0,0,0.5,1,1,1,1,1,1,1,2,3,3,2,1,0.5,0,0],
    # Transactions peak evenings and Saturday
    "transaction": [0,0,0,0,0,0,0,0.5,1,2,3,3,3,3,3,4,4,5,5,4,3,2,1,0.5],
}

_WEEKDAY_WEIGHT: dict[str, list[float]] = {
    # Mon-Sun (0=Mon)
    "work":        [4, 4, 4, 4, 3, 1, 0.5],
    "medical":     [3, 3, 4, 3, 3, 1, 0],
    "personal":    [1, 1, 1, 1, 2, 4, 3],
    "transaction": [2, 2, 2, 2, 3, 4, 3],
}


def pick_datetime(
    rng: random.Random,
    after: datetime.date,
    before: datetime.date,
    event_type: str = "work",
    holidays: frozenset | None = None,
    blocked_ranges: list | None = None,
    hour_envelope: tuple[Sequence[float], Sequence[float]] | None = None,
) -> datetime.datetime | None:
    """
    Sample a datetime using circadian + weekly envelope.
    """
    span_days  = max(1, (before - after).days)
    hour_w     = _HOURLY_WEIGHT.get(event_type, _HOURLY_WEIGHT["personal"])
    weekday_w  = _WEEKDAY_WEIGHT.get(event_type, _WEEKDAY_WEIGHT["personal"])

    for _ in range(500):   # rejection sampling
        day_offset = rng.randint(0, span_days - 1)
        candidate  = after + datetime.timedelta(days=day_offset)
        # Skip public holidays
        if holidays and candidate in holidays:
            continue
        # Skip blocked date ranges (e.g. travel periods)
        if is_blocked(candidate, blocked_ranges):
            continue
        dow        = candidate.weekday()
        if rng.random() > weekday_w[dow] / max(weekday_w):
            continue
        if hour_envelope is None:
            weights = hour_w
        else:
            env = hour_envelope[1 if dow >= 5 else 0]
            weights = [b * e for b, e in zip(hour_w, env)]
        hour = rng.choices(range(24), weights=weights, k=1)[0]
        minute = rng.choice([0, 15, 30, 45])
        return datetime.datetime.combine(candidate, datetime.time(hour, minute))

    # Fallback: uniform over days that are neither holidays nor blocked.
    # Never return a blocked day: None means the whole window is excluded.
    days = [after + datetime.timedelta(days=i) for i in range(span_days)]
    free = [d for d in days
            if not (holidays and d in holidays)
            and not is_blocked(d, blocked_ranges)]
    if not free:
        return None
    day = rng.choice(free)
    return datetime.datetime.combine(day, datetime.time(9, 0))


def weibull_intervals(
    rng: random.Random,
    n: int,
    mean_days: float,
    shape: float = 0.7,
) -> list[float]:
    """
    Sample n inter-event intervals (in days) from a Weibull distribution.

    shape < 1.0 → bursty (heavy-tailed inter-event times, validated by Barabási 2005).
    shape = 1.0 → exponential (Poisson process).
    shape > 1.0 → regular (deterministic-ish).

    Default shape=0.7 produces realistic burstiness for human activity.
    """
    # Weibull scale λ such that mean = λ * Γ(1 + 1/shape) ≈ mean_days
    import math
    gamma_val = math.gamma(1.0 + 1.0 / shape)
    scale     = mean_days / gamma_val
    return [rng.weibullvariate(scale, shape) for _ in range(n)]


def sample_lognormal_count(rng: random.Random, lo: int, hi: int, sigma: float = 0.5) -> int:
    """Sample from log-normal whose median = geometric_mean(lo, hi).

    lo/hi are soft anchors (approx. 25th-75th percentile). sigma=0.5 gives
    realistic intra-archetype spread with natural inter-archetype overlap.
    """
    mu = (math.log(max(1, lo)) + math.log(max(1, hi))) / 2.0
    return max(1, round(math.exp(rng.gauss(mu, sigma))))


def place_events_bursty(
    rng: random.Random,
    n: int,
    start: datetime.date,
    end: datetime.date,
    event_type: str = "work",
    mean_interval_days: float | None = None,
    holidays: frozenset | None = None,
    blocked_ranges: list | None = None,
    allow_multiple_per_day: bool = False,
    hour_envelope: tuple[Sequence[float], Sequence[float]] | None = None,
) -> list[datetime.datetime]:
    """
    Place n events in [start, end] with bursty inter-event spacing.

    allow_multiple_per_day: set True for high-frequency streams like email where
    multiple events naturally occur on the same day (multiple per hour even).
    Without this flag events are spaced at least 1 day apart, capping output at
    one per day regardless of n.
    """
    span      = max(1, (end - start).days)
    mean_gap  = mean_interval_days or span / max(n, 1)

    # High-frequency mode: just scatter events across the window using uniform +
    # small gaussian jitter so the distribution is realistic but uncapped.
    if allow_multiple_per_day or mean_gap < 1.0:
        datetimes: list[datetime.datetime] = []
        span_seconds = span * 86400
        for _ in range(n):
            for _try in range(50):   # resample out of blocked ranges
                offset_s = rng.uniform(0, span_seconds)
                dt_base  = datetime.datetime.combine(start, datetime.time()) \
                           + datetime.timedelta(seconds=offset_s)
                if not (blocked_ranges and any(
                        a <= dt_base.date() <= b for a, b in blocked_ranges)):
                    break
            else:
                continue   # window (almost) fully blocked: drop this event
            # Add realistic hour within day based on event_type envelope
            if event_type == "work":
                # work-hour email envelope: peak 9-11am and 2-4pm (13 hours: 7..19)
                hour = rng.choices(range(7, 20), weights=[1,3,6,9,9,8,7,5,8,9,8,6,4], k=1)[0]
            elif hour_envelope is not None:
                env = hour_envelope[1 if dt_base.weekday() >= 5 else 0]
                hour = rng.choices(range(8, 23), weights=env[8:23])[0]
            else:
                hour = rng.randint(8, 22)
            dt = dt_base.replace(hour=hour, minute=rng.randint(0, 59), second=0, microsecond=0)
            datetimes.append(dt)
        datetimes.sort()
        return datetimes

    intervals = weibull_intervals(rng, n - 1, mean_gap, shape=0.7)
    total     = sum(intervals)
    if total > 0:
        scale = span * 0.9 / total
        intervals = [iv * scale for iv in intervals]

    def _pick(lo, hi):
        return pick_datetime(rng, lo, hi, event_type,
                             holidays=holidays, blocked_ranges=blocked_ranges,
                             hour_envelope=hour_envelope)

    datetimes = []
    cursor    = start
    first     = _pick(cursor, min(cursor + datetime.timedelta(days=int(mean_gap * 2) + 1), end))
    if first is None:           # window fully blocked: retry once over the whole span
        first = _pick(cursor, end)
    if first is not None:
        datetimes.append(first)

    prev = datetimes[-1].date() if datetimes else cursor
    for gap in intervals:
        nxt_start = prev + datetime.timedelta(days=max(1, int(gap * 0.5)))
        nxt_end   = prev + datetime.timedelta(days=max(2, int(gap * 1.5)))
        nxt_end   = min(nxt_end, end)
        if nxt_start >= end:
            break
        dt = _pick(nxt_start, nxt_end)
        if dt is None:          # retry once with the widened window, then skip
            dt = _pick(prev + datetime.timedelta(days=1), end)
        if dt is None:
            continue
        datetimes.append(dt)
        prev = dt.date()

    return datetimes[:n]


def midday(day: datetime.date) -> Literal:
    """A day-only fact as an ``xsd:dateTime`` at 12:00, the placeholder time of visits whose clock time is unknown.

    A class keeps one datatype per date property (a mix of ``xsd:date`` and ``xsd:dateTime`` makes
    ``?a < ?b`` a type error in strict SPARQL engines), and ``LocationVisit`` already has timed visits.
    """
    return Literal(f"{day.isoformat()}T12:00:00", datatype=XSD.dateTime)
