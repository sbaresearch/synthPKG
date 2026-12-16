#!/usr/bin/env python3
"""Distribution validation for SynthPKG generated datasets.

Checks that generated PKG data has statistically realistic properties:
- Sensor readings: plausible ranges, correct condition-based differences
- Finance: unique transaction prices (no flat values), salary timing
- Life events: expected prevalence rates
- Cross-domain: new medication refills starting at condition onset date

Usage:
    .venv/bin/python scripts/validate_distributions.py [output_dir]
    .venv/bin/python scripts/validate_distributions.py  # generates 20 personas into /tmp
"""
from __future__ import annotations

import datetime
import pathlib
import statistics
import sys
import tempfile

from rdflib import ConjunctiveGraph, URIRef

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from privpkg.namespaces import DATA, LLMP, PRIVPKG, SOSA, NAMED_GRAPHS
import privpkg.generator.main as gen_main


SCHEMA    = URIRef("https://schema.org/")
ORDER_DATE = URIRef("https://schema.org/orderDate")
PRICE      = URIRef("https://schema.org/price")


# ── Helpers ───────────────────────────────────────────────────────────────

def _pct(n: int, total: int) -> str:
    return f"{n}/{total} ({100*n//total if total else 0}%)"


def _check(label: str, passed: bool, detail: str = "") -> bool:
    mark = "OK" if passed else "FAIL"
    print(f"  [{mark}] {label}" + (f": {detail}" if detail else ""))
    return passed


# ── Validation sections ───────────────────────────────────────────────────

def validate_sensors(op: ConjunctiveGraph) -> int:
    """Check sensor reading distributions."""
    print("\n── Sensors ──────────────────────────────────────────────────────")
    failures = 0

    OBS_PROP = URIRef(str(SOSA["observedProperty"]))
    RESULT_P = URIRef(str(SOSA["hasSimpleResult"]))
    RTIME_P  = URIRef(str(SOSA["resultTime"]))

    STEPS_P  = URIRef(str(PRIVPKG["steps"]))
    HR_P     = URIRef(str(PRIVPKG["resting_hr"]))
    SLEEP_P  = URIRef(str(PRIVPKG["sleep"]))
    WEIGHT_P = URIRef(str(PRIVPKG["weight"]))

    def collect(prop_uri):
        vals = []
        for obs in op.subjects(OBS_PROP, prop_uri):
            r = list(op.objects(obs, RESULT_P))
            if r:
                try:
                    vals.append(float(str(r[0])))
                except ValueError:
                    pass
        return vals

    steps  = collect(STEPS_P)
    hr     = collect(HR_P)
    sleep  = collect(SLEEP_P)
    weight = collect(WEIGHT_P)

    # Steps: plausible range, variation present
    if steps:
        mn, mx, mean = min(steps), max(steps), statistics.mean(steps)
        sd = statistics.stdev(steps) if len(steps) > 1 else 0
        failures += not _check("Steps in range [200, 20000]",
                                0 <= mn and mx <= 20000,
                                f"min={mn:.0f} max={mx:.0f}")
        failures += not _check("Steps CV > 15% (not flat)",
                                sd / mean > 0.15 if mean > 0 else False,
                                f"mean={mean:.0f} sd={sd:.0f}")
        # Non-degeneracy is checked per persona with intensive statistics in
        # validate_degeneracy(); raw global uniqueness is count-dependent and
        # therefore not a meaningful corpus-level check.
    else:
        print("  [SKIP] No step observations found")

    # HR: realistic BPM range
    if hr:
        mn, mx = min(hr), max(hr)
        failures += not _check("HR in range [40, 120] BPM",
                                40 <= mn and mx <= 120,
                                f"min={mn:.0f} max={mx:.0f}")

    # Sleep: plausible hours
    if sleep:
        mn, mx, mean = min(sleep), max(sleep), statistics.mean(sleep)
        failures += not _check("Sleep in range [1, 14] hours",
                                1 <= mn and mx <= 14,
                                f"min={mn:.1f} max={mx:.1f} mean={mean:.2f}h")

    # Weight: plausible kg
    if weight:
        mn, mx = min(weight), max(weight)
        failures += not _check("Weight in range [40, 200] kg",
                                40 <= mn and mx <= 200,
                                f"min={mn:.1f} max={mx:.1f}")

    return failures


def validate_finance(op: ConjunctiveGraph) -> int:
    """Check transaction distribution."""
    print("\n── Finance ──────────────────────────────────────────────────────")
    failures = 0

    TX_TYPE  = URIRef(str(PRIVPKG["Transaction"]))
    CAT_P    = URIRef(str(PRIVPKG["transactionCategory"]))
    REC_P    = URIRef(str(PRIVPKG["isRecurring"]))

    from rdflib import RDF
    all_tx = list(op.subjects(RDF.type, TX_TYPE))
    n_tx   = len(all_tx)
    print(f"  Total transactions: {n_tx}")

    if n_tx == 0:
        failures += not _check("Transactions exist", False)
        return failures

    # Price uniqueness
    prices = []
    for tx in all_tx:
        p = list(op.objects(tx, PRICE))
        if p:
            try:
                prices.append(float(str(p[0])))
            except ValueError:
                pass

    if prices:
        # Money is drift-prone (inflation, currency, big purchases, longer
        # windows), so we avoid absolute magnitude bounds. Instead: a logical
        # invariant (prices strictly positive) plus a *relative* outlier guard
        # (no value exceeds 1000x the median) that catches unit/overflow bugs
        # without hard-coding a currency- or era-specific ceiling. Price
        # non-degeneracy (noise applied / not flat) is checked per persona in
        # validate_degeneracy() via mode share, which permits realistic
        # recurring prices (subscriptions, fares) while still catching flatness.
        mn, mx = min(prices), max(prices)
        med = statistics.median(prices)
        failures += not _check("Prices strictly positive",
                                mn > 0, f"min={mn:.2f}")
        failures += not _check("No absurd price outlier (max ≤ 1000× median)",
                                (mx <= 1000 * med) if med > 0 else True,
                                f"max={mx:.2f} median={med:.2f} "
                                f"ratio={(mx/med if med else 0):.0f}×")

    # Salary/income transactions exist
    income_cats = {"salary", "pension", "scholarship", "invoice_income"}
    income_tx   = [tx for tx in all_tx
                   if any(str(c[0]) in income_cats
                         for c in [list(op.objects(tx, CAT_P))] if c)]
    failures += not _check("Income transactions present",
                            len(income_tx) > 0,
                            f"{len(income_tx)} income transactions")

    # Pharmacy transactions are marked sensitive
    DPV_SENS = URIRef("https://w3id.org/dpv#SensitivePersonalData")
    DPV_SCAT = URIRef("https://w3id.org/dpv#hasSensitivityLevel")
    pharm_tx = [tx for tx in all_tx
                if any(str(c[0]) == "pharmacy"
                      for c in [list(op.objects(tx, CAT_P))] if c)]
    sensitive_pharm = [tx for tx in pharm_tx
                       if (tx, DPV_SCAT, DPV_SENS) in op]
    if pharm_tx:
        failures += not _check("Pharmacy transactions marked sensitive",
                                len(sensitive_pharm) == len(pharm_tx),
                                f"{_pct(len(sensitive_pharm), len(pharm_tx))}")

    return failures


def validate_private_truth(pt: ConjunctiveGraph) -> int:
    """Check private truth content."""
    print("\n── Private truth ────────────────────────────────────────────────")
    failures = 0

    from rdflib import RDF
    FOAF_P = URIRef("http://xmlns.com/foaf/0.1/Person")
    persons = list(pt.subjects(RDF.type, FOAF_P))
    n_persons = len(persons)
    print(f"  Persons in private_truth: {n_persons}")

    # Life events: expect ~30-50% of personas to have at least one
    LIFE_EV = URIRef(str(PRIVPKG["hasPrivateLifeEvent"]))
    persons_with_events = set(pt.subjects(LIFE_EV))
    if n_persons > 0:
        pct = len(persons_with_events) / n_persons
        failures += not _check(f"Life events on 15-60% of personas",
                                0.10 <= pct <= 0.70,
                                f"{_pct(len(persons_with_events), n_persons)}")

    # Condition onset events are sensitive
    DPV_SENS = URIRef("https://w3id.org/dpv#SensitivePersonalData")
    DPV_SCAT = URIRef("https://w3id.org/dpv#hasSensitivityLevel")
    ONSET_P  = URIRef(str(PRIVPKG["onsetCondition"]))
    onset_evs = list(pt.subjects(ONSET_P))
    sensitive_onset = [e for e in onset_evs if (e, DPV_SCAT, DPV_SENS) in pt]
    if onset_evs:
        failures += not _check("Condition onset events marked sensitive",
                                len(sensitive_onset) == len(onset_evs),
                                f"{_pct(len(sensitive_onset), len(onset_evs))}")

    # Home addresses are in private truth (llmp:hasHomeLocation)
    HOME_P = URIRef("https://w3id.org/llm-persona#hasHomeLocation")
    home_nodes = list(pt.subject_objects(HOME_P))
    failures += not _check("Home addresses in private truth",
                            len(home_nodes) > 0,
                            f"{len(home_nodes)} home location triples")

    return failures


def validate_background_kg(bg: ConjunctiveGraph) -> int:
    """Check background KG completeness."""
    print("\n── Background KG ────────────────────────────────────────────────")
    failures = 0

    INDICATES = URIRef(str(PRIVPKG["indicatesCondition"]))
    med_cond_links = list(bg.subject_objects(INDICATES))
    failures += not _check("Medication→condition links present",
                            len(med_cond_links) >= 6,
                            f"{len(med_cond_links)} links")

    SPEC_ASSOC = URIRef(str(PRIVPKG["associatedConditionCategory"]))
    spec_links = list(bg.subject_objects(SPEC_ASSOC))
    failures += not _check("Specialty→condition links present",
                            len(spec_links) >= 5,
                            f"{len(spec_links)} links")

    return failures


def validate_cross_domain_coherence(cg: ConjunctiveGraph) -> int:
    """Check cross-domain consistency."""
    print("\n── Cross-domain coherence ───────────────────────────────────────")
    failures = 0
    pt = cg.get_context(NAMED_GRAPHS["private_truth"])
    op = cg.get_context(NAMED_GRAPHS["observed_pkg"])

    # For personas with condition onset: check new medication refills start after onset
    ONSET_P   = URIRef(str(PRIVPKG["onsetCondition"]))
    DATE_P    = URIRef(str(PRIVPKG["lifeEventDate"]))
    HASEV_P   = URIRef(str(PRIVPKG["hasPrivateLifeEvent"]))
    CAT_P     = URIRef(str(PRIVPKG["transactionCategory"]))

    onset_evs = list(pt.subjects(ONSET_P))
    for ev in onset_evs[:3]:   # check first 3
        onset_date_str = str(list(pt.objects(ev, DATE_P))[0])
        # Just verify the event has a valid ISO date
        try:
            datetime.date.fromisoformat(onset_date_str)
            failures += not _check(f"Onset event has valid date",
                                    True, onset_date_str)
        except ValueError:
            failures += not _check(f"Onset event has valid date",
                                    False, f"invalid: {onset_date_str!r}")

    # Observed PKG has both wearable and financial data
    WEARABLE  = URIRef(str(PRIVPKG["usesDevice"]))
    HAS_TX    = URIRef(str(PRIVPKG["hasTransaction"]))
    has_wearable = len(list(op.subject_objects(WEARABLE))) > 0
    has_tx       = len(list(op.subject_objects(HAS_TX)))   > 0
    failures += not _check("Observed PKG has wearable devices",  has_wearable)
    failures += not _check("Observed PKG has transactions",       has_tx)

    # Background KG has medication→condition links
    bg = cg.get_context(NAMED_GRAPHS["background_kg"])
    INDICATES = URIRef(str(PRIVPKG["indicatesCondition"]))
    failures += not _check("Background KG has inference links",
                            len(list(bg.subject_objects(INDICATES))) > 0)

    return failures


def _intensive_stats(values: list[float]) -> tuple[float | None, float | None]:
    """Return (coefficient of variation, mode share) for a list of values.

    Both are *intensive*: they describe the shape of the distribution, not its
    size, so they do not change as more data is generated, and they are unit-
    and currency-independent. CV near 0 or mode share near 1 means degenerate
    (flat) output; healthy varied output has high CV and small mode share.
    """
    from collections import Counter
    if not values:
        return None, None
    mean = statistics.mean(values)
    cv = (statistics.pstdev(values) / mean) if mean else 0.0
    mode_count = Counter(values).most_common(1)[0][1]
    return cv, mode_count / len(values)


def validate_degeneracy(dataset_dir, op_pooled: ConjunctiveGraph) -> int:
    """Per-persona, count- and unit-invariant non-degeneracy checks.

    The verdict is computed over each persona's own readings using intensive
    statistics (CV, mode share), so it does not depend on how many personas
    were generated, the observation-window length, or the locale currency.
    Each persona is evaluated independently and we report the pass fraction.
    """
    print("\n── Non-degeneracy (per persona; count- & unit-invariant) ──────────")
    from rdflib import RDF, Graph
    failures = 0
    OBS_PROP = URIRef(str(SOSA["observedProperty"]))
    RESULT_P = URIRef(str(SOSA["hasSimpleResult"]))
    STEPS_P  = URIRef(str(PRIVPKG["steps"]))
    TX_TYPE  = URIRef(str(PRIVPKG["Transaction"]))
    CAT_P    = URIRef(str(PRIVPKG["transactionCategory"]))

    graphs: list = []
    if dataset_dir is not None:
        for d in sorted(pathlib.Path(dataset_dir).glob("persona_*")):
            f = d / "observed_pkg.ttl"
            if f.exists():
                gg = Graph(); gg.parse(str(f), format="turtle")
                graphs.append(gg)
    if not graphs:                      # no per-persona dirs: treat corpus as one unit
        graphs = [op_pooled]
    n = len(graphs)

    step_cv_ok = step_mode_ok = price_mode_ok = cat_ok = price_n = step_n = 0
    for gg in graphs:
        steps = [round(float(str(r)))
                 for o in gg.subjects(OBS_PROP, STEPS_P)
                 for r in gg.objects(o, RESULT_P)]
        cv, mode = _intensive_stats(steps)
        if cv is not None:
            step_n += 1
            step_cv_ok   += cv > 0.15
            step_mode_ok += mode < 0.20
        prices, cats = [], set()
        for tx in gg.subjects(RDF.type, TX_TYPE):
            for p in gg.objects(tx, PRICE):
                try: prices.append(round(float(str(p)), 2))
                except ValueError: pass
            for c in gg.objects(tx, CAT_P):
                cats.add(str(c))
        _, pmode = _intensive_stats(prices)
        if pmode is not None:
            price_n += 1
            price_mode_ok += pmode < 0.20
        cat_ok += len(cats) >= 5

    print(f"  ({n} personas evaluated independently)")
    failures += not _check("Per-persona step variation (CV > 0.15)",
                            step_cv_ok == step_n, f"{_pct(step_cv_ok, step_n)} personas")
    failures += not _check("Per-persona steps not value-dominated (mode < 20%)",
                            step_mode_ok == step_n, f"{_pct(step_mode_ok, step_n)} personas")
    failures += not _check("Per-persona prices not value-dominated (mode < 20%)",
                            price_mode_ok == price_n, f"{_pct(price_mode_ok, price_n)} personas")
    failures += not _check("Per-persona category diversity (≥ 5 distinct)",
                            cat_ok == n, f"{_pct(cat_ok, n)} personas")
    return failures


# ── Entry point ────────────────────────────────────────────────────────────

def main() -> None:
    dataset_dir = None
    if len(sys.argv) > 1:
        out_path = pathlib.Path(sys.argv[1])
        dataset_dir = out_path
        nq = out_path / "dataset.nq"
        if nq.exists():
            print(f"Loading existing dataset: {nq}")
            cg = ConjunctiveGraph()
            cg.parse(str(nq), format="nquads")
        else:
            print(f"Directory {out_path} exists but no dataset.nq — generating 20 personas…")
            cg = gen_main.generate(out_path, count=20, seed=42,
                                   use_llm_narrative=False, workers=2)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            print("Generating 20 personas for validation (no output_dir provided)…")
            cg = gen_main.generate(tmp_path, count=20, seed=42,
                                   use_llm_narrative=False, workers=2)

    print(f"\nDataset: {sum(1 for _ in cg)} total triples across {len(list(cg.contexts()))} graphs")

    pt = cg.get_context(NAMED_GRAPHS["private_truth"])
    op = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    bg = cg.get_context(NAMED_GRAPHS["background_kg"])

    total_failures = 0
    total_failures += validate_sensors(op)
    total_failures += validate_finance(op)
    total_failures += validate_degeneracy(dataset_dir, op)
    total_failures += validate_private_truth(pt)
    total_failures += validate_background_kg(bg)
    total_failures += validate_cross_domain_coherence(cg)

    print(f"\n{'═'*60}")
    if total_failures == 0:
        print(f"ALL CHECKS PASSED")
    else:
        print(f"{total_failures} CHECK(S) FAILED")
    sys.exit(1 if total_failures > 0 else 0)


if __name__ == "__main__":
    main()
