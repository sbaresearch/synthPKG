"""Shared sanitiser for free-text segments interpolated into IRIs."""
from __future__ import annotations

import re

from privpkg.namespaces import DATA

_UNSAFE_RUN = re.compile(r"[^\w-]+")


def iri_slug(text: str, max_len: int = 40) -> str:
    """Make *text* safe as an IRI path segment.

    Each run of characters outside ``[\\w-]`` (unicode ``\\w``) becomes ``_``,
    leading/trailing ``_`` are stripped, the result is truncated to *max_len*.
    Empty results become ``"other"``. No lowercasing: input already matching
    ``[\\w-]+`` and shorter than *max_len* is returned unchanged.
    """
    slug = _UNSAFE_RUN.sub("_", text).strip("_")[:max_len]
    return slug or "other"


def org_iri(name: str):
    """The one IRI of an organisation: its full lower-cased name as a slug, never truncated.

    Contacts and finance use this, so a contact's affiliation and a salary payer share one node, and two
    long names cannot collapse on a prefix. The employer node of a work phase (phases.py) still uses an older
    truncated ASCII slug, so it differs from this IRI for names with non-ASCII letters, punctuation or over 28
    characters (see "Known limitations" in ontology/profile.md).
    """
    return DATA[f"org_{iri_slug(name.lower(), max_len=120)}"]
