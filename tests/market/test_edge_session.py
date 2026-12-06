"""market.session 경계 — HHMM 파싱·컷오프·시간창·정규장 판정(형식 오류는 막지 않는 규약)."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

from krx_quant_core.market.session import (
    CLOSING_AUCTION_START,
    KST,
    PRE_OPEN_AUCTION_START,
    REGULAR_CLOSE,
    REGULAR_OPEN,
    in_regular_session,
    in_window,
    now_kst,
    parse_hhmm,
    past_cutoff,
)

# 2026-08-14 금 · 15 토 · 17 월 (tests/market/test_trading_calendar.py 와 같은 달력)
FRI, SAT, MON = (14, 15, 17)


def test_session_constants_are_ordered():
    assert PRE_OPEN_AUCTION_START == time(8, 30)
    assert REGULAR_OPEN == time(9, 0)
    assert CLOSING_AUCTION_START == time(15, 20)
    assert REGULAR_CLOSE == time(15, 30)
    assert PRE_OPEN_AUCTION_START < REGULAR_OPEN < CLOSING_AUCTION_START < REGULAR_CLOSE


@pytest.mark.parametrize(
    ("text", "expected"),
    [("0930", time(9, 30)), ("09:30", time(9, 30)), (" 15:20 ", time(15, 20)),
     ("0000", time(0, 0)), ("2359", time(23, 59))],
)
def test_parse_hhmm_accepts_both_forms(text, expected):
    assert parse_hhmm(text) == expected


@pytest.mark.parametrize("text", ["", "930", "09300", "ab:cd", "-930", "9:3", "2400", "1260"])
def test_parse_hhmm_rejects_malformed_or_out_of_range(text):
    with pytest.raises(ValueError):
        parse_hhmm(text)


@pytest.mark.parametrize(
    ("now", "cutoff", "expected"),
    [("1001", "1000", True), ("1000", "1000", False), ("0959", "1000", False),
     ("10:01", "10:00", True), ("1001", " 10:00 ", True)],
)
def test_past_cutoff_is_strict(now, cutoff, expected):
    assert past_cutoff(now, cutoff) is expected


@pytest.mark.parametrize("cutoff", ["", "   ", "ab", "10:0x", "-100"])
def test_past_cutoff_malformed_cutoff_never_blocks(cutoff):
    assert past_cutoff("2359", cutoff) is False


@pytest.mark.parametrize(
    ("now", "expected"),
    [("0859", False), ("0900", True), ("0915", True), ("0930", True), ("0931", False),
     ("09:15", True)],
)
def test_in_window_is_inclusive_on_both_ends(now, expected):
    assert in_window(now, "0900-0930") is expected
    assert in_window(now, "09:00-09:30") is expected


@pytest.mark.parametrize("window", ["", "   ", "0900"])
def test_in_window_empty_or_malformed_window_is_open(window):
    # 빈 창 = 창 없음, 대시 없는 창 = 형식 오류 → 둘 다 막지 않는다.
    assert in_window("0300", window) is True


@pytest.mark.parametrize(
    ("hh", "mm", "ss", "expected"),
    [(8, 59, 59, False), (9, 0, 0, True), (12, 0, 0, True), (15, 29, 59, True),
     (15, 30, 0, False), (16, 0, 0, False)],
)
def test_in_regular_session_naive_is_kst_and_half_open(hh, mm, ss, expected):
    ts = datetime(2026, 8, MON, hh, mm, ss)
    assert ts.weekday() == 0
    assert in_regular_session(ts) is expected


def test_in_regular_session_skips_weekends():
    sat = datetime(2026, 8, SAT, 10, 0)
    assert sat.weekday() == 5
    assert in_regular_session(sat) is False
    assert in_regular_session(datetime(2026, 8, FRI, 10, 0)) is True


def test_in_regular_session_converts_aware_timestamps_to_kst():
    utc = UTC
    # KST = UTC+9: 00:00Z = 09:00 KST, 06:30Z = 15:30 KST
    assert in_regular_session(datetime(2026, 8, MON, 0, 0, tzinfo=utc)) is True
    assert in_regular_session(datetime(2026, 8, MON, 6, 29, tzinfo=utc)) is True
    assert in_regular_session(datetime(2026, 8, MON, 6, 30, tzinfo=utc)) is False
    # 일요일 23:30Z = 월요일 08:30 KST(장전 동시호가) → 정규장 아님
    assert in_regular_session(datetime(2026, 8, 16, 23, 30, tzinfo=utc)) is False
    assert in_regular_session(datetime(2026, 8, MON, 9, 0, tzinfo=KST)) is True


def test_now_kst_is_aware_with_kst_offset():
    now = now_kst()
    assert now.tzinfo is KST
    assert now.utcoffset() == timedelta(hours=9)
