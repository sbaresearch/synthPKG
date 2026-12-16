"""Fast unit tests for the graph-only SC3-SC5 metrics on hand-built graphs."""
from datetime import date

import pytest
from rdflib import XSD, BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF

from privpkg.config.locale_config import get_locale
from privpkg.metrics.structural_graph import (compute_structural_graph_only,
                                              holidays_for_window,
                                              load_persona_nq)

PRIV = Namespace("https://w3id.org/synthpkg/")
SCHEMA = Namespace("https://schema.org/")
TIME = Namespace("http://www.w3.org/2006/time#")
EX = Namespace("http://example.org/")


def _observed(trips, meetings, refills=(), pharmacy=()):
    """trips: [(start, end)] ISO dates; meetings: [(startDate, category, recurring)];
    refills/pharmacy: ISO dates."""
    g = Graph()
    person = EX.person
    for i, (b, e) in enumerate(trips):
        t, bi, ei = EX[f"trip{i}"], BNode(), BNode()
        g.add((t, RDF.type, PRIV.Trip))
        g.add((t, TIME.hasBeginning, bi))
        g.add((t, TIME.hasEnd, ei))
        g.add((bi, RDF.type, TIME.Instant))
        g.add((ei, RDF.type, TIME.Instant))
        g.add((bi, TIME.inXSDDateTimeStamp,
               Literal(f"{b}T00:00:00+00:00", datatype=XSD.dateTimeStamp)))
        g.add((ei, TIME.inXSDDateTimeStamp,
               Literal(f"{e}T23:59:59+00:00", datatype=XSD.dateTimeStamp)))
    for i, (dt, cat, rec) in enumerate(meetings):
        ev = EX[f"event{i}"]
        g.add((ev, RDF.type, SCHEMA.Event))
        g.add((ev, SCHEMA.attendee, person))
        g.add((ev, PRIV.eventCategory, Literal(cat)))
        g.add((ev, PRIV.isRecurring, Literal(rec, datatype=XSD.boolean)))
        g.add((ev, SCHEMA.startDate, Literal(dt, datatype=XSD.dateTime)))
    for i, d in enumerate(refills):
        r = EX[f"refill{i}"]
        g.add((person, PRIV.hasMedicationRefill, r))
        g.add((r, PRIV.refillDate, Literal(d, datatype=XSD.date)))
    for i, d in enumerate(pharmacy):
        t = EX[f"tx{i}"]
        g.add((person, PRIV.hasTransaction, t))
        g.add((t, PRIV.transactionCategory, Literal("pharmacy")))
        g.add((t, SCHEMA.orderDate, Literal(d, datatype=XSD.date)))
    return g


def _work(day):
    return (f"{day}T09:00:00+00:00", "work", True)


TRIP = [("2024-03-10", "2024-03-14")]
OUTSIDE = [_work("2024-03-04"), _work("2024-03-20")]


def _run(g, locale="AT"):
    return compute_structural_graph_only(g, Graph(), locale)


def test_sc3_satisfied_when_no_meeting_in_trip():
    r = _run(_observed(TRIP, OUTSIDE))["SC3_travel_calendar"]
    assert (r.applicable_n, r.satisfied_n, r.score) == (1, 1, 1.0)


def test_sc3_violated_by_meeting_inside_trip():
    r = _run(_observed(TRIP, OUTSIDE + [_work("2024-03-11")]))["SC3_travel_calendar"]
    assert (r.applicable_n, r.satisfied_n, r.score) == (1, 0, 0.0)


def test_sc3_ignores_non_recurring_and_non_work():
    meetings = OUTSIDE + [("2024-03-11T09:00:00+00:00", "work", False),
                          ("2024-03-12T09:00:00+00:00", "personal", True)]
    assert _run(_observed(TRIP, meetings))["SC3_travel_calendar"].score == 1.0


def test_sc3_na_without_meetings():
    r = _run(_observed(TRIP, []))["SC3_travel_calendar"]
    assert r.score is None and r.applicable_n == 0


def test_sc4_violated_by_refill_inside_trip():
    assert _run(_observed(TRIP, [], refills=["2024-03-12"]))["SC4_travel_refills"].score == 0.0
    assert _run(_observed(TRIP, [], refills=["2024-03-20"]))["SC4_travel_refills"].score == 1.0


def test_sc4_pharmacy_fallback():
    r = _run(_observed(TRIP, [], pharmacy=["2024-03-12"]))["SC4_travel_refills"]
    assert (r.applicable_n, r.satisfied_n) == (1, 0)


def test_sc5_counts_weekday_holiday_in_window():
    hol = get_locale("AT").get_holidays(2024)
    assert date(2024, 5, 1) in hol and date(2024, 5, 1).weekday() < 5
    meetings = [_work("2024-04-02"), _work("2024-06-03")]
    r = _run(_observed([], meetings))["SC5_holiday_calendar"]
    assert r.applicable_n >= 1 and r.score == 1.0


def test_sc5_violated_by_meeting_on_holiday():
    meetings = [_work("2024-04-02"), _work("2024-05-01"), _work("2024-06-03")]
    assert _run(_observed([], meetings))["SC5_holiday_calendar"].score < 1.0


def test_sc5_weekend_holiday_not_applicable():
    assert date(2024, 1, 6) in get_locale("AT").get_holidays(2024)
    assert date(2024, 1, 6).weekday() == 5
    meetings = [_work("2024-01-05"), _work("2024-01-08")]
    r = _run(_observed([], meetings))["SC5_holiday_calendar"]
    assert r.applicable_n == 0 and r.score is None


def test_sc5_na_without_meetings():
    assert _run(_observed([], []))["SC5_holiday_calendar"].score is None


def test_sc5_spans_two_years():
    hol25 = get_locale("AT").get_holidays(2025)
    assert date(2025, 1, 1) in hol25 and date(2025, 1, 6) in hol25
    win = holidays_for_window("AT", date(2024, 12, 2), date(2025, 1, 13))
    assert date(2025, 1, 1) in win and date(2025, 1, 6) in win
    meetings = [_work("2024-12-02"), _work("2025-01-13")]
    r = _run(_observed([], meetings))["SC5_holiday_calendar"]
    # weekday holidays in window: 2024-12-25, 12-26, 2025-01-01, 01-06 (12-08 is Sunday)
    assert r.applicable_n == 4 and r.score == 1.0


def test_dates_truncate_to_calendar_day():
    meetings = [("2024-05-01T23:30:00+02:00", "work", True),
                _work("2024-04-02"), _work("2024-06-03")]
    r = _run(_observed([], meetings))["SC5_holiday_calendar"]
    assert r.score < 1.0


def test_unknown_locale_raises():
    with pytest.raises(ValueError):
        _run(_observed([], [_work("2024-04-02")]), locale="ZZ")


def test_unknown_locale_raises_without_meetings():
    with pytest.raises(ValueError):
        _run(_observed(TRIP, []), locale="ZZ")


def test_result_keys_and_ids():
    res = _run(_observed(TRIP, OUTSIDE))
    assert set(res) == {"SC3_travel_calendar", "SC4_travel_refills",
                        "SC5_holiday_calendar"}
    assert [res[k].metric_id for k in sorted(res)] == ["SC3", "SC4", "SC5"]


def test_empty_graph_all_na():
    for r in _run(Graph()).values():
        assert (r.score, r.applicable_n, r.satisfied_n) == (None, 0, 0)


def test_load_persona_nq_splits_named_graphs(tmp_path):
    p = tmp_path / "persona.nq"
    p.write_text(
        '<http://e.org/a> <http://e.org/p> "obs" '
        '<https://w3id.org/synthpkg/graph/observed_pkg> .\n'
        '<http://e.org/a> <http://e.org/p> "priv" '
        '<https://w3id.org/synthpkg/graph/private_truth> .\n')
    obs, priv = load_persona_nq(p)
    assert isinstance(obs, Graph) and isinstance(priv, Graph)
    assert [str(o) for o in obs.objects()] == ["obs"]
    assert [str(o) for o in priv.objects()] == ["priv"]


def test_load_persona_nq_raises_when_observed_empty(tmp_path):
    p = tmp_path / "persona.nq"
    p.write_text('<http://e.org/a> <http://e.org/p> "x" '
                 '<http://w3id.org/synthpkg/graph/observed_pkg> .\n')  # near-miss IRI (http): observed graph stays empty
    with pytest.raises(ValueError, match="https://w3id.org/synthpkg/graph/observed_pkg"):
        load_persona_nq(p)


# ---------------------------------------------------------------------------
# Slow section: equivalence and severing against the real CLI output.
# ---------------------------------------------------------------------------
import subprocess  # noqa: E402
import sys  # noqa: E402

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG  # noqa: E402
from privpkg.cli import _gen_config_with_years  # noqa: E402
from privpkg.generator.personas import PersonaFactory  # noqa: E402
from privpkg.metrics.structural import (compute_structural,  # noqa: E402
                                        extract_travel_intervals)
from privpkg.metrics.structural_graph import (extract_meeting_dates,  # noqa: E402
                                              extract_refill_dates,
                                              sc5_counts)

SC3, SC4, SC5 = "SC3_travel_calendar", "SC4_travel_refills", "SC5_holiday_calendar"


@pytest.fixture(scope="module", params=["AT", "DE"])
def cli_run(request, tmp_path_factory):
    cc = request.param
    outdir = tmp_path_factory.mktemp(f"cli_{cc}")
    proc = subprocess.run(
        [sys.executable, "-m", "privpkg.cli", "generate", "--no-llm", "-n", "5",
         "-l", cc, "--years", "1", "--per-persona-dirs", "-o", str(outdir)],
        check=False, capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, f"CLI failed: {proc.stderr}"
    files = sorted(outdir.glob("persona_*/persona.nq"))
    assert files, f"no persona.nq under {outdir}"
    stub = PersonaFactory(
        seed=42, locale_config=get_locale(cc),
        generation_config=_gen_config_with_years(DEFAULT_GEN_CONFIG, 1.0),
    ).generate_batch(1)[0]
    loaded = [load_persona_nq(p) for p in files]
    return cc, loaded, stub


@pytest.mark.slow
def test_sc3_sc4_equivalent_to_persona_based(cli_run):
    cc, loaded, stub = cli_run
    sc3_applicable = 0
    for obs, priv in loaded:
        a = compute_structural(obs, priv, stub)
        b = compute_structural_graph_only(obs, priv, cc)
        for k in (SC3, SC4):
            assert ((a[k].applicable_n, a[k].satisfied_n, a[k].score)
                    == (b[k].applicable_n, b[k].satisfied_n, b[k].score)), k
        sc3_applicable += b[SC3].applicable_n
    assert sc3_applicable > 0, "vacuous: no persona had an applicable SC3"


@pytest.mark.slow
def test_sc5_equivalent_on_anchor_year_holidays(cli_run):
    cc, loaded, stub = cli_run
    anchor_hol = get_locale(cc).get_holidays(stub.generation_config.timeline_anchor.year)
    applicable = 0
    for obs, priv in loaded:
        a = compute_structural(obs, priv, stub)[SC5]
        got = sc5_counts(extract_meeting_dates(obs), anchor_hol)
        assert got == (a.applicable_n, a.satisfied_n)
        applicable += a.applicable_n
    assert applicable > 0, "vacuous: no persona had an applicable SC5"


@pytest.mark.slow
def test_sc5_graph_only_difference_is_exactly_other_year_holidays(cli_run):
    cc, loaded, stub = cli_run
    anchor_year = stub.generation_config.timeline_anchor.year
    n_sc3 = n_sc4 = n_sc5 = n_match = 0
    extra_by_persona = []
    for obs, priv in loaded:
        a = compute_structural(obs, priv, stub)
        b = compute_structural_graph_only(obs, priv, cc)
        n_match += all((a[k].applicable_n, a[k].satisfied_n)
                       == (b[k].applicable_n, b[k].satisfied_n) for k in (SC3, SC4))
        n_sc3 += b[SC3].applicable_n > 0
        n_sc4 += b[SC4].applicable_n > 0
        n_sc5 += b[SC5].applicable_n > 0
        meetings = extract_meeting_dates(obs)
        extra = []
        if meetings:
            extra = sorted(h for h in holidays_for_window(cc, min(meetings), max(meetings))
                           if h.weekday() < 5 and h.year != anchor_year)
        met = set(meetings)
        assert b[SC5].applicable_n == a[SC5].applicable_n + len(extra)
        assert b[SC5].satisfied_n == (a[SC5].satisfied_n
                                      + len([h for h in extra if h not in met]))
        if not extra:
            assert b[SC5].score == a[SC5].score
        extra_by_persona.append(extra)
    assert n_sc5 > 0, "vacuous: no persona had an applicable SC5"
    with_extra = [e for e in extra_by_persona if e]
    dates = sorted({str(h) for e in with_extra for h in e})
    print(f"\nSC-graph-only summary {cc}: n={len(loaded)}, SC3 applicable in {n_sc3} "
          f"personas, SC4 in {n_sc4}, SC5 in {n_sc5}; SC3/SC4 exact match "
          f"{n_match}/{len(loaded)}; SC5 extra-year holidays in "
          f"{len(with_extra)} personas: {dates}")


@pytest.mark.slow
def test_severed_backbone_drops_scores(cli_run):
    cc, loaded, _ = cli_run
    chosen = None
    for original, priv in loaded:
        trips = extract_travel_intervals(original)
        meetings = extract_meeting_dates(original)
        if not trips or not meetings:
            continue
        lo, hi, met = min(meetings), max(meetings), set(meetings)
        inside = [t for t in trips if lo <= t[0] and t[1] <= hi]
        free = sorted(h for h in holidays_for_window(cc, lo, hi)
                      if h.weekday() < 5 and h not in met)
        base = compute_structural_graph_only(original, priv, cc)
        if (not inside or not free
                or any((base[k].score or 0) <= 0 for k in (SC3, SC4, SC5))):
            continue
        chosen = (original, priv, inside[0], free[0], base)
        break
    assert chosen is not None, "no persona qualifies for the severing test"
    original, priv, trip, holiday, base = chosen
    obs = Graph()  # copy: the fixture graphs are module-scoped and shared
    obs += original
    person = next(iter(obs.subjects(PRIV.hasTrip, None)))
    n_meetings = len(extract_meeting_dates(obs))
    n_refills = len(extract_refill_dates(obs))
    start = trip[0]
    for i, day in enumerate((start, holiday)):
        ev = EX[f"injected_event{i}"]
        obs.add((ev, RDF.type, SCHEMA.Event))
        obs.add((ev, SCHEMA.attendee, person))
        obs.add((ev, PRIV.eventCategory, Literal("work")))
        obs.add((ev, PRIV.isRecurring, Literal(True, datatype=XSD.boolean)))
        obs.add((ev, SCHEMA.startDate,
                 Literal(f"{day}T09:00:00+00:00", datatype=XSD.dateTime)))
    refill = EX.injected_refill
    obs.add((person, PRIV.hasMedicationRefill, refill))
    obs.add((refill, PRIV.refillDate, Literal(start.isoformat(), datatype=XSD.date)))
    # The exact metric queries must pick up every injection.
    assert len(extract_meeting_dates(obs)) == n_meetings + 2
    assert len(extract_refill_dates(obs)) == n_refills + 1
    r = compute_structural_graph_only(obs, priv, cc)
    # Injections lie inside the meeting window, so the applicable sets are unchanged.
    for k in (SC3, SC4, SC5):
        assert r[k].applicable_n == base[k].applicable_n, k
    for k in (SC3, SC4, SC5):
        assert r[k].score < 1.0, k
        assert base[k].score > r[k].score, k
