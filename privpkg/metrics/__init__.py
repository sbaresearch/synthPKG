"""Single home for every SynthPKG evaluation metric.

Structural (SC1-SC7) and lexical (LC1-LC7) coherence metrics live here; the
registry-ablation study, the SCGR audit, and the tests all import from this
package so that a shared metric id always means the same computation.

``python -m privpkg.metrics list`` prints the full registry.
"""
from __future__ import annotations

from .base import NOT_APPLICABLE, Metric, MetricResult, score_cell
from .lexical import LEXICAL_METRICS, compute_lexical
from .referential import REFERENTIAL_METRICS, compute_referential
from .structural import STRUCTURAL_METRICS, compute_structural

ALL_METRICS: list[Metric] = [*STRUCTURAL_METRICS, *LEXICAL_METRICS,
                             *REFERENTIAL_METRICS]

_BY_ID = {m.id: m for m in ALL_METRICS}


def get(metric_id: str) -> Metric:
    """Look up a metric by its canonical id (e.g. ``"SC3"``, ``"LC1"``)."""
    return _BY_ID[metric_id]


def by_form(form: str) -> list[Metric]:
    """All metrics of one constraint form, in registry order."""
    return [m for m in ALL_METRICS if m.form == form]


def forbidding() -> list[Metric]:
    """The forbids-form constraints (SC3, SC4, SC5).

    Forbidding constraints are not preserved under assertion-adding refinement
    (paper Proposition 2), so post-refinement validation dispatches on this
    subset and recomputes them even when no backbone date moves.
    """
    return by_form("forbids")


__all__ = [
    "ALL_METRICS", "LEXICAL_METRICS", "NOT_APPLICABLE", "REFERENTIAL_METRICS",
    "STRUCTURAL_METRICS", "Metric", "MetricResult", "by_form",
    "compute_lexical", "compute_referential", "compute_structural",
    "forbidding", "get", "score_cell",
]
