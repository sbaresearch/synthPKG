"""Shared primitives for the SynthPKG evaluation metrics.

A :class:`Metric` describes *what* is measured: identity (``id``/``key``),
constraint form, the applicable set, the per-item predicate, and the prose
numerator/denominator that goes into tables and the paper. A
:class:`MetricResult` carries one computed observation of a metric on one
persona/condition.

Every metric is a satisfaction score in the sense of the paper (Definition 1):
``satisfied_n / applicable_n`` over the applicable set, reported as *not
applicable* (``score is None``) when the applicable set is empty. A score of
0.0 therefore always means "applicable and violated", never "nothing to
check".
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

#: Serialized form of "the applicable set was empty". Results writers must emit
#: this — never 0.0 (looks like a violation) and never 1.0 (looks like ceiling).
NOT_APPLICABLE = "n/a"


def score_cell(score: float | None) -> "float | str":
    """CSV/table cell for a score: the number, or ``"n/a"`` when not applicable."""
    return NOT_APPLICABLE if score is None else score


@dataclass(frozen=True)
class MetricResult:
    metric_id: str
    score: float | None      # None when applicable_n == 0
    applicable_n: int
    satisfied_n: int

    @classmethod
    def from_counts(cls, metric_id: str, applicable_n: int, satisfied_n: int,
                    ndigits: int | None = None) -> "MetricResult":
        """Build a result from counts; score is None for an empty applicable set."""
        if applicable_n <= 0:
            return cls(metric_id, None, 0, 0)
        score = satisfied_n / applicable_n
        if ndigits is not None:
            score = round(score, ndigits)
        return cls(metric_id, score, applicable_n, satisfied_n)


@dataclass(frozen=True)
class Metric:
    id: str                  # canonical short id: "SC3", "LC1"
    key: str                 # result/CSV column key, e.g. "SC3_travel_calendar"
    name: str
    form: Literal["requires", "forbids", "intra_domain", "lexical", "referential"]
    applicability_query: str  # SPARQL that yields the applicable set (see note)
    predicate_query: str      # SPARQL or predicate description over one item
    numerator: str            # prose, used in --list output, docstrings, paper
    denominator: str
    # Constraint-registry fields (paper Table 4). obligation is the encoded
    # cross-domain obligation; backbone_event_type names the shared backbone
    # event (or context) the constraint hangs on; participating_projections
    # are the domain projections able to write into the constrained region.
    obligation: str = ""
    backbone_event_type: str | None = None
    participating_projections: tuple[str, ...] = ()

    # NOTE on the two query fields: the lexical metrics are pure
    # SPARQL-extraction + set arithmetic, so their queries are executable
    # verbatim. The structural metrics are hybrid: the applicable set partly
    # comes from the deterministically recomputed causal skeleton (flare
    # dates, travel ranges, holidays), which is derived from the persona, not
    # from the graph. For those, the query field holds the observed-graph
    # extraction query plus a comment describing the Python part.
