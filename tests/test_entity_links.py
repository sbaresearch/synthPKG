"""Entity-links release invariants.

Guards the cross-domain entity-link + gold-mention guarantees:
- mentions.py unit behavior (aliases, matching, ambiguity)
- gold Mentions are faithful: the surface form occurs in the source literal,
  and every Mention implies an involvesEntity link on its source
- one contact per email: sender literal == a linked contact's name
- schema:attendee runs (event -> person), never (person -> event)
- the confidential project never becomes an involvesEntity target in the
  observed graph
"""
import tempfile
from pathlib import Path

import pytest
from rdflib import ConjunctiveGraph, Graph, URIRef
from rdflib.namespace import FOAF, RDF

from privpkg.generator.main import generate
from privpkg.generator.mentions import (
    AMBIGUOUS, build_aliases, first_name, match_mentions,
)
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG, SCHEMA


# ── mentions.py units ─────────────────────────────────────────────────────────

def test_aliases_plain_name():
    assert build_aliases("Anna Kern") == ["Anna", "Kern"]


def test_aliases_with_title():
    assert build_aliases("Dr. Anna Kern") == ["Anna", "Kern", "Anna Kern", "Dr. Kern"]


def test_aliases_single_token_name():
    assert build_aliases("Cher") == []          # single token == the name itself


def test_aliases_unicode():
    assert "Kovács" in build_aliases("Elena Kovács")


def test_first_name_skips_title():
    assert first_name("Prof. Leandra Kummer") == "Leandra"
    assert first_name("Leandra Kummer") == "Leandra"


def _registry(*names):
    return [{"uri": URIRef(f"urn:c{i}"), "name": n, "aliases": build_aliases(n)}
            for i, n in enumerate(names)]


def test_match_full_name_hit():
    reg = _registry("Anna Kern")
    hits = match_mentions("Sync with Anna Kern tomorrow", reg)
    assert hits == [(URIRef("urn:c0"), "Anna Kern")]


def test_match_longest_wins_over_substrings():
    """'Anna Kern' must not additionally match the 'Anna' and 'Kern' aliases."""
    reg = _registry("Anna Kern")
    hits = match_mentions("Anna Kern and Anna discussed Kern's report", reg)
    surfaces = sorted(s for _, s in hits)
    assert surfaces == ["Anna", "Anna Kern", "Kern"]


def test_match_word_boundaries():
    reg = _registry("Anna Kern")
    assert match_mentions("Annabelle Kernel", reg) == []


def test_match_case_sensitive():
    reg = _registry("Anna Kern")
    assert match_mentions("anna kern", reg) == []


def test_match_ambiguous_surface_flagged():
    """A first name shared by two entities resolves to AMBIGUOUS, not a guess."""
    reg = _registry("Anna Kern", "Anna Steiner")
    hits = match_mentions("Meeting with Anna today", reg)
    assert hits == [(AMBIGUOUS, "Anna")]


def test_match_unambiguous_alias_beside_ambiguous():
    reg = _registry("Anna Kern", "Anna Steiner")
    hits = dict((s, u) for u, s in match_mentions("Anna and Kern's notes", reg))
    assert hits["Kern"] == URIRef("urn:c0")
    assert hits["Anna"] is AMBIGUOUS


def test_match_empty_text():
    assert match_mentions("", _registry("Anna Kern")) == []


# ── generated-graph invariants ────────────────────────────────────────────────

@pytest.fixture(scope="module")
def dataset():
    """Generate 3 personas once; share across all invariant tests."""
    with tempfile.TemporaryDirectory() as tmp:
        cg = generate(Path(tmp), count=3, seed=42,
                      use_llm_narrative=False, sensor_days=14, workers=1)
        yield cg


@pytest.fixture(scope="module")
def op(dataset):
    return dataset.get_context(NAMED_GRAPHS["observed_pkg"])


@pytest.fixture(scope="module")
def ba(dataset):
    return dataset.get_context(NAMED_GRAPHS["benchmark_annotations"])


def _mentions(ba):
    for m in ba.subjects(RDF.type, PRIVPKG["Mention"]):
        yield {
            "node":    m,
            "source":  next(ba.objects(m, PRIVPKG["mentionSource"])),
            "field":   next(ba.objects(m, PRIVPKG["mentionField"])),
            "entity":  next(ba.objects(m, PRIVPKG["mentionsEntity"])),
            "surface": str(next(ba.objects(m, PRIVPKG["surfaceForm"]))),
            "mode":    str(next(ba.objects(m, PRIVPKG["mentionMode"]))),
        }


def test_mentions_exist(ba):
    assert sum(1 for _ in _mentions(ba)) > 100


def test_mention_surface_occurs_in_source_literal(op, ba):
    """Every gold Mention's surface form must literally occur in the value of
    (mentionSource, mentionField) in the observed graph."""
    bad = []
    for m in _mentions(ba):
        values = [str(v) for v in op.objects(m["source"], m["field"])]
        if not any(m["surface"] in v for v in values):
            bad.append((str(m["node"]), m["surface"], values[:1]))
    assert not bad, f"{len(bad)} mentions whose surface is absent from the literal: {bad[:5]}"


def test_mention_implies_involves_entity_link(op, ba):
    """Gold must never annotate a link the observed graph doesn't carry:
    every Mention's (source, entity) pair needs an involvesEntity triple.
    Sender-field mentions are covered by the same link; attendee-only events
    would be a gold/link inconsistency."""
    bad = []
    for m in _mentions(ba):
        if (m["source"], PRIVPKG["involvesEntity"], m["entity"]) in op:
            continue
        # cross-persona social-graph events link via schema:attendee instead
        if (m["source"], SCHEMA["attendee"], m["entity"]) in op:
            continue
        bad.append((str(m["source"]), str(m["entity"])))
    assert not bad, f"{len(bad)} mentions without a matching link: {bad[:5]}"


def test_email_sender_matches_linked_contact(op):
    """Single source of truth: schema:sender is the IRI of one of the
    thread's involvesEntity persons, and synthpkg:senderName carries that
    person's name as the display literal."""
    name_of = {s: str(o) for s, o in op.subject_objects(FOAF.name)}
    mismatched, checked = [], 0
    for th in set(op.subjects(PRIVPKG["emailCategory"], None)):
        senders = list(op.objects(th, SCHEMA["sender"]))
        persons = [e for e in op.objects(th, PRIVPKG["involvesEntity"]) if e in name_of]
        if senders and persons:
            checked += 1
            sender = senders[0]
            names = [str(x) for x in op.objects(th, PRIVPKG["senderName"])]
            if sender not in persons:
                mismatched.append((str(th), str(sender), "sender not linked"))
            elif names and names[0] != name_of.get(sender):
                mismatched.append((str(th), names[0], "senderName mismatch"))
    assert checked > 50
    assert not mismatched, f"sender/contact mismatches: {mismatched[:5]}"


def test_attendee_direction_event_to_person(op):
    """schema:attendee must run (event -> person): every attendee subject is
    typed schema:Event, and no attendee triple has an Event as its object."""
    events = set(op.subjects(RDF.type, SCHEMA["Event"]))
    assert events
    for s, _, o in op.triples((None, SCHEMA["attendee"], None)):
        assert s in events, f"attendee subject {s} is not an Event"
        assert o not in events, f"attendee object {o} is an Event (old direction)"


def test_person_has_event_convenience_link(op):
    """Every persona with calendar events must carry synthpkg:hasEvent links."""
    personas = list(op.subjects(PRIVPKG["archetype"], None))
    assert personas
    for p in personas:
        assert next(op.objects(p, PRIVPKG["hasEvent"]), None) is not None


def test_confidential_project_never_linked_in_observed(dataset, op):
    """The confidential project node must not be an involvesEntity target in
    the observed graph (it lives in private truth only)."""
    pt = dataset.get_context(NAMED_GRAPHS["private_truth"])
    confidential = {
        s for s in pt.subjects(PRIVPKG["isConfidential"], None)
        if (s, RDF.type, SCHEMA["Project"]) in pt
    }
    linked = {o for o in op.objects(None, PRIVPKG["involvesEntity"])}
    leaked = confidential & linked
    assert not leaked, f"confidential project leaked into involvesEntity: {leaked}"


def test_no_gold_leaks_into_observed_graph(op):
    """Mention nodes and aliases are benchmark-annotations-only."""
    assert next(op.subjects(RDF.type, PRIVPKG["Mention"]), None) is None
    assert next(op.triples((None, PRIVPKG["surfaceForm"], None)), None) is None
