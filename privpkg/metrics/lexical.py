"""Deterministic, LLM-free cross-domain lexical-coherence metrics (LC1-LC7).

Ported from ``experiments/lib/coherence_metrics.py`` (itself a port of the
prior SWJ artifact) so that every consumer — the registry-ablation study, the
SCGR audit, and the tests — computes the metrics from one implementation.

The seven metrics measure how strongly named entities and topics are shared
*across* domains in ``graph/observed_pkg`` — the signal that cross-domain
coherence-by-construction is designed to produce. All computation is pure SPARQL
+ set arithmetic; there is no LLM and no randomness.

A contact "appears" in a text if its name's word set (tokens >= 4 chars)
intersects the text's word set. This is deliberately a *lexical* family: it
matches free-text surfaces (titles, subjects) against contact names. It is a
different measurement from registry-canonical-label matching, which lives in
``privpkg.generator.mentions`` and produces gold Mention annotations (exact,
case-sensitive, word-boundary, alias-aware) rather than a rate metric.
IRI-based *referential* recurrence metrics (RC family) are a further, stronger
family and are not part of LC.

LC1-LC5 are the primary contact-recurrence family; LC6 (merchant specificity)
and LC7 (document-meeting topic overlap) are controls whose inputs remain
shared under the registry ablation.
"""
from __future__ import annotations

import re
from pathlib import Path

from rdflib import Graph

from .base import Metric, MetricResult


def _q(g: Graph, sparql: str) -> list:
    # No except-to-empty: a failing metric query must raise, never score as
    # zero — silent zeros look like findings (see timeout_scope_audit.md).
    return [row for row in g.query(sparql)]


def _words(s: str) -> set[str]:
    """Lower-case words >= 4 chars — filters stopwords."""
    return {w for w in re.findall(r"[a-zA-ZÀ-ž]{4,}", s.lower())}


_PLACEHOLDER_RE = re.compile(
    r"^(grocery|pharmacy|transport|restaurant|books|travel|hotel|subscription"
    r"|utilities|fitness|education|cafe|health|financial|entertainment|personal"
    r"|shopping|clothing|electronics)\s+merchant\s+\d",
    re.IGNORECASE,
)

_EVERYDAY_CATS = {
    "grocery", "pharmacy", "restaurant", "cafe", "fitness", "education",
    "shopping", "clothing", "electronics", "personal", "entertainment",
    "health", "subscription", "utilities", "books",
}


def _is_specific_merchant(name: str) -> bool:
    """True if a merchant name is specific (not a placeholder, not trivially short)."""
    if _PLACEHOLDER_RE.match(name):
        return False
    if len(name) < 4:
        return False
    if name.lower() in {"supermarket", "pharmacy", "restaurant", "café", "cafe",
                        "gym", "bank", "shop", "store", "market"}:
        return False
    return len(name) >= 18 or bool(re.search(r"[A-ZÀÖÜ][a-zàöü]{3,}", name))


# --- SPARQL queries (verbatim from the original artifact) -------------------
_Q_CONTACTS = """
    SELECT DISTINCT ?n WHERE {
      ?p <https://schema.org/knows> ?c .
      ?c <http://xmlns.com/foaf/0.1/name> ?n .
    }
"""
_Q_MEETINGS = """
    SELECT DISTINCT ?n WHERE {
      ?e a <https://schema.org/Event> ;
         <https://schema.org/name> ?n .
      FILTER(!CONTAINS(LCASE(STR(?n)), 'birthday'))
    }
"""
_Q_EMAILS = """
    SELECT DISTINCT ?s WHERE {
      ?t a <http://rdfs.org/sioc/ns#Thread> ;
         <https://schema.org/name> ?s .
    }
"""
_Q_DOCS = """
    SELECT DISTINCT ?a WHERE {
      ?d a <https://schema.org/DigitalDocument> ;
         <https://schema.org/about> ?a .
      FILTER(isLiteral(?a))
    }
"""
_Q_TX = """
    SELECT DISTINCT ?n ?cat WHERE {
      ?tx <https://w3id.org/synthpkg/transactionCategory> ?cat ;
          <https://schema.org/name> ?n .
    }
"""

_MATCH_NOTE = ("# match: lower-cased word sets (tokens >= 4 chars) intersect "
               "(token-overlap, not substring, not registry-label)")

LEXICAL_METRICS: list[Metric] = [
    Metric(
        id="LC1", key="contact_cross_domain_rate",
        name="Contact cross-domain (in both mtg+email)",
        form="lexical",
        applicability_query=_Q_CONTACTS,
        predicate_query=_Q_MEETINGS + _Q_EMAILS + _MATCH_NOTE,
        numerator="contacts named in >=1 meeting title AND >=1 email subject",
        denominator="distinct contact names (schema:knows / foaf:name)",
    ),
    Metric(
        id="LC2", key="contact_in_meetings_rate",
        name="Contact mentioned in meetings",
        form="lexical",
        applicability_query=_Q_CONTACTS,
        predicate_query=_Q_MEETINGS + _MATCH_NOTE,
        numerator="contacts named in >=1 meeting title",
        denominator="distinct contact names",
    ),
    Metric(
        id="LC3", key="contact_in_emails_rate",
        name="Contact mentioned in emails",
        form="lexical",
        applicability_query=_Q_CONTACTS,
        predicate_query=_Q_EMAILS + _MATCH_NOTE,
        numerator="contacts named in >=1 email subject",
        denominator="distinct contact names",
    ),
    Metric(
        id="LC4", key="meeting_specificity_rate",
        name="Meeting titles with contact name",
        form="lexical",
        applicability_query=_Q_MEETINGS,
        predicate_query=_Q_CONTACTS + _MATCH_NOTE,
        numerator="distinct meeting titles sharing a token with any contact name",
        denominator="distinct non-birthday meeting titles",
    ),
    Metric(
        id="LC5", key="email_contact_mention_rate",
        name="Email subjects with contact name",
        form="lexical",
        applicability_query=_Q_EMAILS,
        predicate_query=_Q_CONTACTS + _MATCH_NOTE,
        numerator="distinct email subjects sharing a token with any contact name",
        denominator="distinct email subjects",
    ),
    Metric(
        id="LC6", key="merchant_specificity_rate",
        name="Specific merchant names",
        form="lexical",
        applicability_query=_Q_TX,
        predicate_query="# satisfied: merchant name is specific (no placeholder pattern, capitalized or long)",
        numerator="everyday-category merchant names that are specific (non-placeholder)",
        denominator="distinct merchant names on everyday-category transactions",
    ),
    Metric(
        id="LC7", key="doc_meeting_overlap_rate",
        name="Document topics matching meetings",
        form="lexical",
        applicability_query=_Q_DOCS,
        predicate_query=_Q_MEETINGS + _MATCH_NOTE,
        numerator="document topics sharing a keyword with any meeting title",
        denominator="distinct document topics (given >=1 meeting title)",
    ),
]

_BY_KEY = {m.key: m for m in LEXICAL_METRICS}

# Ordered list of the seven coherence metric keys + human labels (used by tables).
METRIC_KEYS: list[tuple[str, str]] = [(m.key, m.name) for m in LEXICAL_METRICS]

COUNT_KEYS = ["n_contacts", "n_meetings", "n_emails", "n_merchants", "n_docs"]


def compute_lexical(observed: "Path | Graph") -> dict:
    """Compute the seven lexical-coherence metrics for one observed_pkg graph.

    ``observed`` may be a path to a Turtle file or an already-parsed rdflib
    Graph. Returns a dict holding the five raw counts (ints, keys in
    ``COUNT_KEYS``) and one :class:`MetricResult` per metric key in
    ``METRIC_KEYS`` (or ``{"error": …}`` if the graph cannot be parsed).
    """
    if isinstance(observed, Graph):
        g = observed
    else:
        g = Graph()
        try:
            g.parse(str(observed))
        except Exception as exc:  # pragma: no cover - defensive
            return {"error": str(exc)}

    contacts = [str(r[0]) for r in _q(g, _Q_CONTACTS) if r[0]]
    contact_word_sets = [_words(c) for c in contacts]

    def _name_in_text(text: str) -> bool:
        tw = _words(text)
        return any(bool(cw & tw) for cw in contact_word_sets)

    meetings = [str(r[0]) for r in _q(g, _Q_MEETINGS) if r[0]]
    emails = [str(r[0]) for r in _q(g, _Q_EMAILS) if r[0]]
    doc_abouts = [str(r[0]) for r in _q(g, _Q_DOCS) if r[0]]
    tx_rows = _q(g, _Q_TX)
    merchants = [
        str(r[0]) for r in tx_rows
        if r[0] and len(str(r[0])) > 2
        and str(r[1]).split("/")[-1].lower() in _EVERYDAY_CATS
    ]

    counts: dict[str, tuple[int, int]] = {}

    # LC1-LC3: contact cross-domain rates (per contact)
    n_contacts = len(contacts)
    in_meetings = sum(1 for cw in contact_word_sets
                      if any(bool(cw & _words(m)) for m in meetings))
    in_emails = sum(1 for cw in contact_word_sets
                    if any(bool(cw & _words(e)) for e in emails))
    in_both = sum(1 for cw in contact_word_sets
                  if any(bool(cw & _words(m)) for m in meetings)
                  and any(bool(cw & _words(e)) for e in emails))
    counts["contact_cross_domain_rate"] = (n_contacts, in_both)
    counts["contact_in_meetings_rate"] = (n_contacts, in_meetings)
    counts["contact_in_emails_rate"] = (n_contacts, in_emails)

    # LC4: meeting specificity (per distinct title)
    counts["meeting_specificity_rate"] = (
        len(meetings), sum(1 for m in meetings if _name_in_text(m)))

    # LC5: email contact mention (per distinct subject)
    counts["email_contact_mention_rate"] = (
        len(emails), sum(1 for e in emails if _name_in_text(e)))

    # LC6: merchant specificity (per distinct everyday merchant name)
    counts["merchant_specificity_rate"] = (
        len(merchants), sum(1 for m in merchants if _is_specific_merchant(m)))

    # LC7: document-meeting keyword overlap (per distinct document topic)
    if doc_abouts and meetings:
        mtg_words_all = set().union(*(_words(m) for m in meetings))
        doc_overlap = sum(1 for d in doc_abouts if bool(_words(d) & mtg_words_all))
        counts["doc_meeting_overlap_rate"] = (len(doc_abouts), doc_overlap)
    else:
        counts["doc_meeting_overlap_rate"] = (0, 0)

    out: dict = {
        "n_contacts": n_contacts,
        "n_meetings": len(meetings),
        "n_emails": len(emails),
        "n_merchants": len(merchants),
        "n_docs": len(doc_abouts),
    }
    # Scores keep the historical 3-decimal rounding so regenerated tables match.
    out.update({key: MetricResult.from_counts(_BY_KEY[key].id, app, sat, ndigits=3)
                for key, (app, sat) in counts.items()})
    return out
