"""Gold mention annotations for text-to-entity resolution.

Two gold modes (both written ONLY to graph/benchmark_annotations — the
observed graph stays realistic and never carries aliases or gold links):

deterministic  — the generator authored the string from the entity
                 (e.g. "Sprint Planning with Elena" seeded from the linked
                 contact), so the (source, field, entity, surface) tuple is
                 exact by construction.
registry-match — the text was LLM-authored; gold is recovered by longest-match
                 word-boundary search of registry names + aliases over the
                 text. This is a lower bound: semantic references ("my
                 colleague") and unlisted spellings are not annotated.
                 Surfaces shared by two or more registry entities are
                 ambiguous and excluded from gold (returned separately so the
                 exclusion can be counted).
"""
from __future__ import annotations

import re
from rdflib import Graph, Literal, RDF, XSD

from privpkg.namespaces import DATA, PRIVPKG

# Honorifics that produce a "Title Lastname" alias (e.g. "Dr. Kummer").
_TITLES = ("Dr.", "Prof.", "Mr.", "Mrs.", "Ms.", "Herr", "Frau")

AMBIGUOUS = "__AMBIGUOUS__"


def emit_mention(ann_graph: Graph, source_node, field_prop, entity_uri,
                 surface: str, mode: str, idx: int) -> None:
    """Write one synthpkg:Mention node into the benchmark_annotations graph."""
    m = DATA[f"{str(source_node).rsplit('/', 1)[-1]}_mention_{idx}"]
    ann_graph.add((m, RDF.type, PRIVPKG["Mention"]))
    ann_graph.add((m, PRIVPKG["mentionSource"], source_node))
    ann_graph.add((m, PRIVPKG["mentionField"], field_prop))
    ann_graph.add((m, PRIVPKG["mentionsEntity"], entity_uri))
    ann_graph.add((m, PRIVPKG["surfaceForm"], Literal(surface, datatype=XSD.string)))
    ann_graph.add((m, PRIVPKG["mentionMode"], Literal(mode, datatype=XSD.string)))


def first_name(name: str) -> str:
    """First given name of a contact, skipping a leading honorific."""
    parts = name.split()
    if not parts:
        return name
    if parts[0].rstrip(".") in {t.rstrip(".") for t in _TITLES} and len(parts) > 1:
        return parts[1]                              # "Dr. Ann Lee" and the British "Dr Ann Lee"
    return parts[0]


def build_aliases(name: str) -> list[str]:
    """Derive registry-side aliases from a contact's full name.

    "Dr. Anna Kern" → ["Anna", "Kern", "Dr. Kern", "Anna Kern"].
    Aliases live only in the in-memory registry — never in the graph.
    """
    parts = name.split()
    title = parts[0] if parts and parts[0] in _TITLES else None
    core = parts[1:] if title else parts
    aliases: list[str] = []
    if len(core) >= 2:
        aliases.append(core[0])            # first name
        aliases.append(core[-1])           # last name
        aliases.append(" ".join(core))     # bare full name (without title)
    elif core:
        aliases.append(core[0])
    if title and core:
        aliases.append(f"{title} {core[-1]}")
    # Drop initials/one-letter fragments; dedupe preserving order.
    seen: set[str] = set()
    out = []
    for a in aliases:
        if len(a) >= 3 and a != name and a not in seen:
            seen.add(a)
            out.append(a)
    return out


def _surface_index(registry: list[dict]) -> list[tuple[str, object]]:
    """(surface, entity_uri) pairs, longest surface first; shared surfaces
    map to the AMBIGUOUS marker."""
    by_surface: dict[str, set] = {}
    for entry in registry:
        uri = entry["uri"]
        surfaces = [entry["name"]] + list(entry.get("aliases") or [])
        for s in surfaces:
            if len(s) >= 3:
                by_surface.setdefault(s, set()).add(uri)
    pairs = [
        (s, (next(iter(uris)) if len(uris) == 1 else AMBIGUOUS))
        for s, uris in by_surface.items()
    ]
    pairs.sort(key=lambda p: (-len(p[0]), p[0]))
    return pairs


def match_mentions(text: str, registry: list[dict]) -> list[tuple[object, str]]:
    """Longest-match-first, case-sensitive, word-boundary search of registry
    names + aliases over ``text``.

    Returns [(entity_uri, surface)] for unambiguous hits; ambiguous surfaces
    (shared by 2+ entities) are returned as (AMBIGUOUS, surface) so callers
    can count the exclusion. Text spans consumed by a longer match are not
    re-matched by its substrings ("Anna Kern" suppresses "Anna" and "Kern").
    """
    if not text:
        return []
    hits: list[tuple[object, str]] = []
    consumed: list[tuple[int, int]] = []
    for surface, uri in _surface_index(registry):
        pattern = r"(?<!\w)" + re.escape(surface) + r"(?!\w)"
        for m in re.finditer(pattern, text):
            span = (m.start(), m.end())
            if any(s < span[1] and span[0] < e for s, e in consumed):
                continue
            consumed.append(span)
            hits.append((uri, surface))
    return hits
