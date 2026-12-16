"""Deterministic statistics helpers for the experiments (paired Wilcoxon, KS)."""
from __future__ import annotations

import math
from statistics import mean, pstdev


def msd(values: list[float]) -> tuple[float, float]:
    """Mean and population sd; (nan, nan) for empty input."""
    if not values:
        return float("nan"), float("nan")
    return mean(values), (pstdev(values) if len(values) > 1 else 0.0)


def wilcoxon_paired(a: list[float], b: list[float]) -> tuple[float, float]:
    """Paired Wilcoxon signed-rank test. Returns (statistic, p_value).

    Uses scipy when available. Returns (nan, nan) if all paired differences are
    zero (test undefined) or scipy is missing.
    """
    if len(a) != len(b) or not a:
        return float("nan"), float("nan")
    diffs = [x - y for x, y in zip(a, b)]
    if all(d == 0 for d in diffs):
        return float("nan"), float("nan")
    try:
        from scipy.stats import wilcoxon
        # zero_method='wilcox' drops zero-diffs (standard); two-sided.
        stat, p = wilcoxon(a, b, zero_method="wilcox", alternative="two-sided")
        return float(stat), float(p)
    except Exception:
        return float("nan"), float("nan")


def ks_1samp(values: list[float], cdf) -> tuple[float, float]:
    """One-sample KS test of `values` against a reference cdf callable."""
    try:
        from scipy.stats import kstest
        stat, p = kstest(values, cdf)
        return float(stat), float(p)
    except Exception:
        return float("nan"), float("nan")


def ks_normal(zscores: list[float]) -> tuple[float, float]:
    """One-sample KS test of standardized values against the standard normal N(0,1)."""
    try:
        from scipy.stats import kstest
        stat, p = kstest(zscores, "norm")
        return float(stat), float(p)
    except Exception:
        return float("nan"), float("nan")


def ks_2samp(a: list[float], b: list[float]) -> tuple[float, float]:
    """Two-sample KS test between two samples."""
    try:
        from scipy.stats import ks_2samp
        stat, p = ks_2samp(a, b)
        return float(stat), float(p)
    except Exception:
        return float("nan"), float("nan")


def fmt_p(p: float) -> str:
    """Compact p-value formatting for Markdown tables."""
    if isinstance(p, float) and math.isnan(p):
        return "--"
    if p < 1e-4:
        return "<1e-4"
    return f"{p:.4f}"


def fmt_p_tex(p: float) -> str:
    """LaTeX-safe p-value formatting (math mode for the inequality)."""
    if isinstance(p, float) and math.isnan(p):
        return "--"
    if p < 1e-4:
        return "$<\\!10^{-4}$"
    return f"{p:.4f}"
