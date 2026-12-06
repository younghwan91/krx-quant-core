"""정규장 시각 헬퍼 — scalp-it 에서 옮긴 "형식 오류면 막지 않는다" 규약을 고정한다.

``past_cutoff`` 는 형식 오류에 ``False``(진입을 막지 않음),
``in_window`` 는 ``True``(창을 닫지 않음).
이 규약을 "고치면" 소비 레포 동작이 조용히 바뀐다 — 바꾸려면 새 함수·옵션으로 낸다.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta, timezone

import pytest

from krx_quant_core.market.session import (
    KST,
    in_regular_session,
    in_window,
    now_kst,
    parse_hhmm,
    past_cutoff,
)

# ---- parse_hhmm ---------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("0930", time(9, 30)),
        ("09:30", time(9, 30)),
        (" 09:30 ", time(9, 30)),
        ("1530", time(15, 30)),
        ("0000", time(0, 0)),
    ],
)
def test_parse_hhmm(text, expected):
    assert parse_hhmm(text) == expected


@pytest.mark.parametrize("text", ["930", "9:30", "ab:cd", "", "09300", "10시", "2400", "0960"])
def test_parse_hhmm_rejects_malformed(text):
    with pytest.raises(ValueError):
        parse_hhmm(text)


# ---- past_cutoff --------------------------------------------------------------


@pytest.mark.parametrize(
    "now,cutoff,expected",
    [
        ("1001", "1000", True),  # 지남
        ("0959", "1000", False),  # 안 지남
        ("1000", "1000", False),  # 같은 시각은 아직 안 지남
        ("10:01", "10:00", True),  # 콜론 꼴
        ("1001", " 1000 ", True),
    ],
)
def test_past_cutoff(now, cutoff, expected):
    assert past_cutoff(now, cutoff) is expected


@pytest.mark.parametrize("cutoff", ["", "   ", "10시", "ab:cd", "저녁"])
def test_past_cutoff_malformed_does_not_block(cutoff):
    # 형식 오류 → False: 설정 오타 하나로 그날 진입을 다 막지 않는다.
    assert past_cutoff("1430", cutoff) is False


# ---- in_window ----------------------------------------------------------------


@pytest.mark.parametrize(
    "now,window,expected",
    [
        ("0900", "0900-0930", True),  # 시작 포함
        ("0930", "0900-0930", True),  # 끝 포함
        ("0915", "0900-0930", True),
        ("0859", "0900-0930", False),  # 밖
        ("0931", "0900-0930", False),
        ("09:15", "09:00-09:30", True),  # 콜론 꼴
        ("0915", " 0900 - 0930 ", True),
    ],
)
def test_in_window(now, window, expected):
    assert in_window(now, window) is expected


@pytest.mark.parametrize("window", ["", "   ", "0900", "0900~0930"])
def test_in_window_empty_or_malformed_does_not_block(window):
    # 빈 창 = 창 없음, 하이픈 없는 형식 오류도 True: 낙점 창을 닫지 않는다.
    assert in_window("1430", window) is True


# ---- 현재 동작 기록(애매한 입력) ------------------------------------------------
# 아래는 규약이 의도한 동작이라기보다 문자열 비교에서 나오는 지금 동작이다. 바꾸지 않고
# 기록만 한다 — 바뀌면 소비 레포에 알릴 일이므로 테스트가 먼저 깨지게 둔다(이슈 #36).


def test_past_cutoff_three_digit_cutoff_never_fires():
    # "930" 은 숫자라 형식 검사를 통과하지만 "0931"·"1500" 모두 문자열로 "930" 보다 작다.
    assert past_cutoff("0931", "930") is False
    assert past_cutoff("1500", "930") is False


def test_in_window_three_digit_bound_compares_as_string():
    # "930-1000": "0945" < "930"(문자열) 이라 창 안인데도 False.
    assert in_window("0945", "930-1000") is False


@pytest.mark.parametrize(
    "window,expected",
    [
        ("0900-", False),  # 끝이 비면 "" 와 비교 → 항상 False(막는다)
        ("ab-cd", False),  # 하이픈이 있으면 형식 검사 없이 문자열 비교 → 막는다
        ("-0930", True),  # 시작이 비면 "" <= now 라 끝만 본다
    ],
)
def test_in_window_hyphenated_malformed_current_behavior(window, expected):
    assert in_window("0915", window) is expected


# ---- in_regular_session -------------------------------------------------------

MON = (2026, 12, 7)  # 월요일
SAT = (2026, 12, 5)  # 토요일


@pytest.mark.parametrize(
    "hh,mm,expected",
    [
        (8, 59, False),
        (9, 0, True),  # 09:00 이상
        (15, 29, True),
        (15, 30, False),  # 15:30 미만
    ],
)
def test_in_regular_session_bounds(hh, mm, expected):
    assert in_regular_session(datetime(*MON, hh, mm, tzinfo=KST)) is expected


def test_in_regular_session_weekend():
    assert in_regular_session(datetime(*SAT, 10, 0, tzinfo=KST)) is False
    assert in_regular_session(datetime(2026, 12, 6, 10, 0, tzinfo=KST)) is False  # 일요일


def test_in_regular_session_naive_is_kst():
    assert in_regular_session(datetime(*MON, 9, 30)) is True
    assert in_regular_session(datetime(*MON, 0, 30)) is False


def test_in_regular_session_other_tz_converted_to_kst():
    # UTC 00:30 = KST 09:30 (같은 월요일)
    assert in_regular_session(datetime(*MON, 0, 30, tzinfo=UTC)) is True
    # UTC 09:30 = KST 18:30 → 장 밖
    assert in_regular_session(datetime(*MON, 9, 30, tzinfo=UTC)) is False
    # UTC 일요일 23:30 = KST 월요일 08:30 → 아직 장 전, 요일도 KST 기준
    assert in_regular_session(datetime(2026, 12, 6, 23, 30, tzinfo=UTC)) is False
    assert in_regular_session(datetime(2026, 12, 7, 0, 0, tzinfo=UTC)) is True
    # UTC 금요일 → KST 토요일로 넘어가면 장 밖
    assert in_regular_session(datetime(2026, 12, 4, 15, 30, tzinfo=UTC)) is False
    # 고정 오프셋도 같은 규칙
    assert in_regular_session(datetime(*MON, 9, 30, tzinfo=timezone(timedelta(hours=9)))) is True


def test_now_kst_is_aware_kst():
    assert now_kst().utcoffset() == timedelta(hours=9)
