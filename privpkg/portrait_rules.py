"""Pure formatters stating persona fields literally, as the persona and its card record them.

No randomness, no I/O. body_phrase and socioeconomic_phrase always return str; the
other phrase functions return text or None (None means "section omitted"). Unknown
vocabulary values raise ValueError.
"""
from __future__ import annotations

import re
from typing import Iterable

COUNTRY_NAMES = {
    "AT": "Austria",
    "DE": "Germany",
    "FR": "France",
    "GB": "United Kingdom",
    "US": "United States",
}

BIG_FIVE = ("openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism")
_PRONOUNS = {"male": "He", "female": "She"}


def _lookup(table: dict, field: str, value):
    if value not in table:
        raise ValueError(f"unknown {field}: {value!r}")
    return table[value]


def sentence(phrase: str) -> str:
    """Capitalise the first character only and append a period."""
    if not phrase:
        raise ValueError("cannot make a sentence from an empty phrase")
    return phrase[0].upper() + phrase[1:] + "."


def country_name(code: str) -> str:
    return _lookup(COUNTRY_NAMES, "country code", code)


def body_phrase(height_cm: int, weight_kg: float, bmi: float) -> str:
    return f"Height {height_cm} cm, weight {weight_kg:.1f} kg, BMI {bmi:.1f}."


def health_phrase(labels: list[str], sex: str) -> str | None:
    """``labels`` are persona-card condition labels, in the persona's order."""
    pronoun = _lookup(_PRONOUNS, "sex", sex)
    if not labels:
        return None
    listed = labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} and {labels[-1]}"
    return f"{pronoun} suffers from {listed}."


def _strip_expansion(name: str) -> str:
    return re.sub(r"\s*\(.*\)$", "", name)


def affiliation_phrase(religion: str | None, party: str | None,
                       union: str | None) -> str | None:
    parts = []
    if religion:
        parts.append(f"{religion}.")
    if party:
        name = _strip_expansion(party)
        parts.append("Politically independent." if name == "Independent"
                     else f"Supports {name}.")
    if union:
        parts.append(f"Member of {_strip_expansion(union)}.")
    return " ".join(parts) or None


def socioeconomic_phrase(income_tier: str, work_mode: str, travel_frequency: str) -> str:
    return (f"Income tier: {income_tier.replace('_', ' ')}. Work mode: {work_mode}. "
            f"Travel frequency: {travel_frequency}.")


def personality_phrase(traits: Iterable[tuple[str, int]]) -> str | None:
    levels = {}
    for name, intensity in traits:
        if name not in BIG_FIVE:
            raise ValueError(f"unknown personality trait: {name!r}")
        if not isinstance(intensity, int) or not 1 <= intensity <= 5:
            raise ValueError(f"trait intensity out of range 1-5: {name}={intensity!r}")
        levels[name] = intensity
    if not levels:
        return None
    listed = ", ".join(f"{n} {levels[n]}" for n in BIG_FIVE if n in levels)
    return f"Personality (1-5): {listed}."


def interests_phrase(entertainment: list[str], diet: str) -> str:
    if not diet:
        raise ValueError("diet must not be empty")
    article = "an" if diet[0].lower() in "aeiou" else "a"
    diet_part = f"follows {article} {diet} diet"
    items = entertainment[:3]
    if not items:
        return sentence(diet_part)
    listed = items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"
    return sentence(f"enjoys {listed}; {diet_part}")
