"""Referential-coherence metrics (RC1-RC3): entity recurrence over IRIs.

Definition 3 of the paper separates *referential* coherence (occurrences of
one modeled entity in different structured domains use the same RDF
identifier) from *lexical* coherence (text fields use a canonical label).
The LC family measures the lexical property; RC1-RC3 measure the referential
property directly, over IRIs, with no substring or token matching anywhere:

  RC1  contacts linked by IRI from BOTH a calendar event and a message thread
  RC2  contacts linked by IRI from >=1 calendar event
  RC3  contacts linked by IRI from >=1 message thread

The applicable set is the persona's contact registry as published in the
observed graph (objects of schema:knows). A contact counts as linked when a
typed event/thread references its IRI via schema:attendee / schema:organizer
/ schema:sender / schema:recipient / synthpkg:involvesEntity.

Honesty note: the paper's registry-splitting operator nu_R is defined to
leave the RDF triple skeleton unchanged (Sec. 3.3), so under nu_R as
published these metrics are expected to move little or not at all - they
bound the claim exactly the way the link-prediction probe does, but
deterministically and without training. Severing referential coherence would
require an operator variant that splits the IRIs themselves, which is an
author-level design decision.
"""
from __future__ import annotations

from pathlib import Path

from rdflib import Graph

from .base import Metric, MetricResult

_Q_CONTACTS = """
    SELECT DISTINCT ?c WHERE { ?p <https://schema.org/knows> ?c . }
"""

_Q_EVENT_LINKED = """
    SELECT DISTINCT ?c WHERE {
      ?e a <https://schema.org/Event> .
      { ?e <https://schema.org/attendee> ?c }
      UNION { ?e <https://schema.org/organizer> ?c }
      UNION { ?e <https://w3id.org/synthpkg/involvesEntity> ?c }
      FILTER(isIRI(?c))
    }
"""

_Q_THREAD_LINKED = """
    SELECT DISTINCT ?c WHERE {
      ?t a <http://rdfs.org/sioc/ns#Thread> .
      { ?t <https://schema.org/sender> ?c }
      UNION { ?t <https://schema.org/recipient> ?c }
      UNION { ?t <https://w3id.org/synthpkg/involvesEntity> ?c }
      FILTER(isIRI(?c))
    }
"""

REFERENTIAL_METRICS: list[Metric] = [
    Metric(
        id="RC1", key="contact_iri_cross_domain_rate",
        name="Contact IRI in both meetings+messages",
        form="referential",
        applicability_query=_Q_CONTACTS,
        predicate_query=_Q_EVENT_LINKED + _Q_THREAD_LINKED,
        numerator="registry contacts referenced by IRI from >=1 event AND >=1 thread",
        denominator="distinct contact IRIs (objects of schema:knows)",
    ),
    Metric(
        id="RC2", key="contact_iri_in_meetings_rate",
        name="Contact IRI in meetings",
        form="referential",
        applicability_query=_Q_CONTACTS,
        predicate_query=_Q_EVENT_LINKED,
        numerator="registry contacts referenced by IRI from >=1 calendar event",
        denominator="distinct contact IRIs",
    ),
    Metric(
        id="RC3", key="contact_iri_in_messages_rate",
        name="Contact IRI in messages",
        form="referential",
        applicability_query=_Q_CONTACTS,
        predicate_query=_Q_THREAD_LINKED,
        numerator="registry contacts referenced by IRI from >=1 message thread",
        denominator="distinct contact IRIs",
    ),
]

_BY_KEY = {m.key: m for m in REFERENTIAL_METRICS}

METRIC_KEYS: list[tuple[str, str]] = [(m.key, m.name) for m in REFERENTIAL_METRICS]


def compute_referential(observed: "Path | Graph") -> dict:
    """Compute RC1-RC3 for one observed_pkg graph (path or parsed Graph)."""
    if isinstance(observed, Graph):
        g = observed
    else:
        g = Graph()
        try:
            g.parse(str(observed))
        except Exception as exc:  # pragma: no cover - defensive
            return {"error": str(exc)}

    def _iris(q):
        # No except-to-empty: a failing metric query must raise, never
        # score as zero (see timeout_scope_audit.md).
        return {str(r[0]) for r in g.query(q)}

    contacts = _iris(_Q_CONTACTS)
    in_events = _iris(_Q_EVENT_LINKED) & contacts
    in_threads = _iris(_Q_THREAD_LINKED) & contacts

    n = len(contacts)
    counts = {
        "contact_iri_cross_domain_rate": (n, len(in_events & in_threads)),
        "contact_iri_in_meetings_rate": (n, len(in_events)),
        "contact_iri_in_messages_rate": (n, len(in_threads)),
    }
    out: dict = {"n_contacts": n}
    out.update({key: MetricResult.from_counts(_BY_KEY[key].id, app, sat, ndigits=3)
                for key, (app, sat) in counts.items()})
    return out
