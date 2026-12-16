"""Regression: rdflib's per-triple Dataset.default_context DeprecationWarning must not be recorded by pytest
(~20k per SPARQL query; recording them OOM-killed the full suite)."""
import warnings


def test_rdflib_default_context_deprecation_is_not_recorded():
    with warnings.catch_warnings(record=True) as w:
        warnings.warn("Dataset.default_context is deprecated, use Dataset.default_graph instead.", DeprecationWarning)
    assert w == []
