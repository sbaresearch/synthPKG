"""Closed activity vocabulary for the preference policy (loaded from YAML, validated)."""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

import yaml

_YAML = Path(__file__).parent / "config" / "preference_policy.yaml"
_DAYS = {"weekday", "weekend", "any"}
_METRIC_CAP = {"steps": 500, "sleep_hours": 0.15, "weight_kg": 0.5}
_DOMAINS = {None, "health"}
_ALT_RE = re.compile(r"^\^\((.*)\)\$$")


@dataclass(frozen=True)
class Evidence:
    cls: str
    predicate: str
    regex: str


@dataclass(frozen=True)
class Activity:
    key: str
    lexicon: tuple[str, ...]
    place_types: tuple[str, ...]
    merchant_categories: tuple[str, ...]
    event_title: str | None
    cadence_per_week: float
    time_window: tuple[int, int]
    days: str
    with_role: str | None
    domain: str | None
    metric: str | None
    direction: int
    monthly_delta: float
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class Vocabulary:
    enabled: bool
    activities: Mapping[str, Activity]
    # key -> other keys whose evidence patterns overlap with its own
    shared_evidence: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # alternation of words; any text containing one as a whole word maps to no key
    privacy_exclusion: str = ""


def _tokens(ev: Evidence) -> set[tuple[str, str, str]]:
    """Evidence split into comparable atoms: alternations ^(a|b)$ yield one atom per branch."""
    m = _ALT_RE.match(ev.regex)
    parts = m.group(1).split("|") if m else [ev.regex]
    return {(ev.cls, ev.predicate, p) for p in parts}


def _shared_evidence(acts: Mapping[str, Activity]) -> dict[str, tuple[str, ...]]:
    atoms = {k: set().union(*(_tokens(e) for e in a.evidence)) if a.evidence else set()
             for k, a in acts.items()}
    out = {}
    for k in acts:
        others = tuple(sorted(o for o in acts if o != k and atoms[k] & atoms[o]))
        if others:
            out[k] = others
    return out


def _parse(key: str, raw: dict, errors: list[str]) -> Activity | None:
    n = len(errors)
    where = f"activities.{key}"
    lex = tuple(raw.get("lexicon") or ())
    for e in lex:
        if not isinstance(e, str) or e != e.lower():
            errors.append(f"{where}: lexicon entry {e!r} must be a lower-case string")
        else:
            try:
                re.compile(e)
            except re.error as exc:
                errors.append(f"{where}: lexicon entry {e!r} is not a valid regex ({exc})")
    days = raw.get("days", "any")
    if days not in _DAYS:
        errors.append(f"{where}: days {days!r} not in {sorted(_DAYS)}")
    win = raw.get("time_window")
    if not (isinstance(win, (list, tuple)) and len(win) == 2
            and all(isinstance(x, int) for x in win) and 0 <= win[0] < win[1] <= 24):
        errors.append(f"{where}: time_window {win!r} must be [start, end] with 0 <= start < end <= 24")
        win = (0, 24)
    direction = raw.get("direction", 0)
    if direction not in (-1, 0, 1):
        errors.append(f"{where}: direction {direction!r} not in (-1, 0, 1)")
    metric = raw.get("metric")
    if metric is not None and metric not in _METRIC_CAP:
        errors.append(f"{where}: metric {metric!r} not in {sorted(_METRIC_CAP)}")
    delta = raw.get("monthly_delta", 0.0)
    if delta and metric is None:
        errors.append(f"{where}: monthly_delta given without a metric")
    elif metric in _METRIC_CAP and abs(delta) > _METRIC_CAP[metric]:
        errors.append(f"{where}: monthly_delta {delta} exceeds the cap {_METRIC_CAP[metric]} for {metric}")
    domain = raw.get("domain")
    if domain not in _DOMAINS:
        errors.append(f"{where}: domain {domain!r} not in {sorted(d for d in _DOMAINS if d)}")
    cadence = raw.get("cadence_per_week", 0)
    if not isinstance(cadence, (int, float)) or cadence < 0:
        errors.append(f"{where}: cadence_per_week {cadence!r} must be >= 0")
    ev = []
    for item in raw.get("evidence") or ():
        if not (isinstance(item, (list, tuple)) and len(item) == 3):
            errors.append(f"{where}: evidence {item!r} must be [class, predicate, regex]")
            continue
        try:
            re.compile(item[2])
        except re.error as exc:
            errors.append(f"{where}: evidence regex {item[2]!r} invalid ({exc})")
        ev.append(Evidence(*item))
    if len(errors) > n:
        return None
    return Activity(
        key=key, lexicon=lex, place_types=tuple(raw.get("place_types") or ()),
        merchant_categories=tuple(raw.get("merchant_categories") or ()),
        event_title=raw.get("event_title"), cadence_per_week=float(cadence),
        time_window=(win[0], win[1]), days=days, with_role=raw.get("with_role"),
        domain=domain, metric=metric, direction=direction,
        monthly_delta=float(delta), evidence=tuple(ev))


@functools.lru_cache(maxsize=None)
def load_vocabulary(path: Path = _YAML) -> Vocabulary:
    """Load and validate the vocabulary. Raises ValueError listing every defect."""
    raw = yaml.safe_load(Path(path).read_text())
    errors: list[str] = []
    if not isinstance(raw, dict) or not isinstance(raw.get("activities"), dict):
        raise ValueError(f"{path}: expected a mapping with an 'activities' mapping")
    if not isinstance(raw.get("enabled"), bool):
        errors.append("enabled: expected true or false")
    excl = raw.get("privacy_exclusion", "")
    if not isinstance(excl, str):
        errors.append("privacy_exclusion: expected a string")
        excl = ""
    else:
        try:
            re.compile(excl)
        except re.error as exc:
            errors.append(f"privacy_exclusion: invalid regex ({exc})")
    acts: dict[str, Activity] = {}
    owner: dict[str, str] = {}
    for key, body in raw["activities"].items():
        for e in (body or {}).get("lexicon") or ():
            if e in owner and owner[e] != key:
                errors.append(f"lexicon entry {e!r} is shared by {owner[e]!r} and {key!r}")
            owner.setdefault(e, key)
        act = _parse(key, body or {}, errors)
        if act:
            acts[key] = act
    if errors:
        raise ValueError(f"{path}: invalid preference vocabulary:\n  " + "\n  ".join(errors))
    return Vocabulary(enabled=raw["enabled"], activities=acts,
                      shared_evidence=_shared_evidence(acts), privacy_exclusion=excl)


def lexicon_matches(entry: str, text: str) -> bool:
    """B1 match rule: whole-word match allowing up to two trailing word characters."""
    return re.search(r"\b(?:" + entry + r")\w{0,2}\b", text.lower()) is not None


def is_excluded(vocab: Vocabulary, text: str) -> bool:
    """True when ``text`` mentions a privacy/data/security word (never mapped to an activity)."""
    return bool(vocab.privacy_exclusion) and re.search(
        r"\b(?:" + vocab.privacy_exclusion + r")\b", text, re.IGNORECASE) is not None


def matching_keys(vocab: Vocabulary, text: str) -> tuple[str, ...]:
    """Sorted activity keys whose lexicon matches ``text`` (none for excluded text)."""
    if is_excluded(vocab, text):
        return ()
    return tuple(sorted(k for k, a in vocab.activities.items()
                        if any(lexicon_matches(e, text) for e in a.lexicon)))
