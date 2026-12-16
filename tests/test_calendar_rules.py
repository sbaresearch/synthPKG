from datetime import date, datetime, time

from privpkg import calendar_rules as cr


def test_holidays_span_two_years():
    hs = cr.holidays_for("AT", date(2024, 3, 1), date(2025, 2, 28))
    assert date(2025, 1, 1) in hs
    assert date(2024, 12, 25) in hs


def test_at_supermarket_closed_sunday():
    assert cr.is_open_on("AT", "supermarket", date(2024, 10, 27)) is False
    assert cr.is_open_on("AT", "supermarket", date(2024, 10, 28)) is True


def test_next_open_day_skips_sunday_and_holiday():
    assert cr.next_open_day("AT", "pharmacy", date(2024, 12, 22)) == date(2024, 12, 23)
    assert cr.next_open_day("AT", "pharmacy", date(2024, 12, 25)) == date(2024, 12, 27)


def test_unknown_place_type_is_open():
    d = date(2024, 10, 27)
    assert cr.is_open_on("AT", "museum", d) is True
    assert cr.next_open_day("AT", "museum", d) == d


def test_next_open_day_gives_up(monkeypatch):
    monkeypatch.setattr(cr, "is_open_on", lambda *a: False)
    d = date(2024, 10, 27)
    assert cr.next_open_day("AT", "pharmacy", d) == d


def test_doctor_saturday_closed():
    assert cr.is_workday("AT", date(2025, 3, 1)) is False
    assert cr.is_open_on("AT", "doctor", date(2025, 3, 1)) is False


def test_shift_into_open_clamps_time():
    out = cr.shift_into_open("AT", "pharmacy", datetime(2024, 10, 19, 15, 0))
    assert out.date() == date(2024, 10, 19)
    assert time(8, 0) <= out.time() <= time(12, 0)


def test_backbone_holidays_cover_window_end():
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.main import _build_narrative
    from privpkg.generator.personas import PersonaFactory
    from privpkg.projections import build_generator_state

    p = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                       generation_config=DEFAULT_GEN_CONFIG).generate_batch(1)[0]
    state = build_generator_state(p, _build_narrative(p, None, None), sensor_days=7)
    gc = p.generation_config
    end = gc.timeline_anchor.toordinal() + p.appt_offset_days + gc.timeline_window
    assert date.fromordinal(end).year >= 2025
    assert date(2025, 1, 1) in state.backbone.holidays
    assert date(2025, 1, 6) in state.backbone.holidays


def test_is_blocked_inclusive():
    r = [(date(2024, 10, 18), date(2024, 10, 21))]
    assert cr.is_blocked(date(2024, 10, 18), r) is True
    assert cr.is_blocked(date(2024, 10, 21), r) is True
    assert cr.is_blocked(date(2024, 10, 22), r) is False
    assert cr.is_blocked(date(2024, 10, 18), None) is False
    assert cr.is_blocked(date(2024, 10, 18), []) is False


def test_overlaps_half_open():
    busy = [(datetime(2024, 10, 18, 10), datetime(2024, 10, 18, 11))]
    assert cr.overlaps(busy, datetime(2024, 10, 18, 11), datetime(2024, 10, 18, 12)) is False
    assert cr.overlaps(busy, datetime(2024, 10, 18, 10, 30), datetime(2024, 10, 18, 11, 30)) is True
    assert cr.overlaps([], datetime(2024, 10, 18, 10), datetime(2024, 10, 18, 11)) is False


def test_shift_into_open_skips_blocked_days():
    r = [(date(2024, 10, 18), date(2024, 10, 21))]
    out = cr.shift_into_open("AT", "pharmacy", datetime(2024, 10, 18, 10), blocked_ranges=r)
    assert out is not None
    assert out.date() >= date(2024, 10, 22)
    assert cr.is_open_on("AT", "pharmacy", out.date())


def test_shift_into_open_gives_up_returns_none():
    r = [(date(2024, 10, 1), date(2024, 12, 31))]
    assert cr.shift_into_open("AT", "pharmacy", datetime(2024, 10, 18, 10), blocked_ranges=r) is None
