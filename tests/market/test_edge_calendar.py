"""market.calendar 경계 — 한 날짜 달력·repr·문자열 입력·비거래일 조회."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest

from krx_quant_core.market.calendar import TradingCalendar, align_to_trading_days

D14, D17, D18 = date(2026, 8, 14), date(2026, 8, 17), date(2026, 8, 18)


def test_repr_empty_and_nonempty():
    assert repr(TradingCalendar([])) == "TradingCalendar(empty)"
    cal = TradingCalendar([D18, D14, D17])
    assert repr(cal) == "TradingCalendar(2026-08-14..2026-08-18, n=3)"


def test_iteration_is_sorted_and_sessions_are_immutable_tuple():
    cal = TradingCalendar(["2026-08-18", "2026-08-14", "2026-08-17"])
    assert list(cal) == [D14, D17, D18]
    assert isinstance(cal.sessions, tuple)


def test_single_day_calendar_boundaries():
    cal = TradingCalendar([D17])
    assert cal.first == cal.last == D17
    assert cal.offset(D17, 0) == D17
    with pytest.raises(LookupError):
        cal.offset(D17, 1)
    with pytest.raises(LookupError):
        cal.offset(D17, -1)
    with pytest.raises(LookupError):
        cal.previous_session(D17)
    with pytest.raises(LookupError):
        cal.next_session(D17)
    # 범위 밖이어도 앞쪽 날짜는 다음 거래일을 안다
    assert cal.next_session(D14) == D17
    assert cal.previous_session(D18) == D17


def test_string_and_timestamp_inputs_to_queries():
    cal = TradingCalendar([D14, D17, D18])
    assert cal.next_session("2026-08-15") == D17
    assert cal.previous_session(pd.Timestamp("2026-08-17 15:30")) == D14
    assert cal.sessions_between("2026-08-15", datetime(2026, 8, 18, 9, 0)) == [D17, D18]
    assert cal.offset("2026-08-14", 2) == D18


def test_sessions_between_single_point_and_outside_range():
    cal = TradingCalendar([D14, D17, D18])
    assert cal.sessions_between(D17, D17) == [D17]
    assert cal.sessions_between(date(2026, 8, 15), date(2026, 8, 16)) == []
    assert cal.sessions_between(date(2027, 1, 1), date(2027, 12, 31)) == []


def test_contains_rejects_unparseable_values_quietly():
    cal = TradingCalendar([D14])
    assert "xyz" not in cal
    assert "2026-08-14" in cal
    assert datetime(2026, 8, 14, 23, 59) in cal


def test_align_keeps_existing_published_date_column():
    cal = pd.Series(pd.to_datetime(["2026-08-14", "2026-08-17"]))
    arts = pd.DataFrame(
        {"date": pd.to_datetime(["2026-08-15"]), "published_date": pd.to_datetime(["2026-08-15"])}
    )
    out = align_to_trading_days(arts, cal)
    assert out["date"].tolist() == [pd.Timestamp("2026-08-17")]
    assert out["published_date"].tolist() == [pd.Timestamp("2026-08-15")]
