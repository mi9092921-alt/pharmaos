"""F-012: the business date is the pharmacy's local day (Africa/Cairo, DST aware)."""

import datetime as dt

from pharmaos_api.timeutil import pharmacy_today


def test_midnight_boundary_winter() -> None:
    # 22:30 UTC on Dec 3 is 00:30 on Dec 4 in Cairo (UTC+2): UTC date would be wrong.
    assert pharmacy_today(dt.datetime(2026, 12, 3, 22, 30, tzinfo=dt.UTC)) == dt.date(2026, 12, 4)
    assert pharmacy_today(dt.datetime(2026, 12, 3, 21, 59, tzinfo=dt.UTC)) == dt.date(2026, 12, 3)


def test_midnight_boundary_summer_dst() -> None:
    # Egypt observes DST (UTC+3): 21:30 UTC on Jun 30 is already Jul 1 in Cairo.
    assert pharmacy_today(dt.datetime(2026, 6, 30, 21, 30, tzinfo=dt.UTC)) == dt.date(2026, 7, 1)
    assert pharmacy_today(dt.datetime(2026, 6, 30, 20, 59, tzinfo=dt.UTC)) == dt.date(2026, 6, 30)


def test_naive_input_is_treated_as_utc() -> None:
    assert pharmacy_today(dt.datetime(2026, 12, 3, 22, 30)) == dt.date(2026, 12, 4)
