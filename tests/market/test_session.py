"""정규장 시각 헬퍼 — scalp-it 에서 옮긴 "형식 오류면 막지 않는다" 규약을 고정한다.

``past_cutoff`` 는 형식 오류에 ``False``(진입을 막지 않음),
``in_window`` 는 ``True``(창을 닫지 않음). 형식 오류 = ``parse_hhmm`` 이 거부하는 값.
제대로 된 HHMM 값에서는 옛 문자열 비교 구현과 결과가 같아야 한다(수치 동일성) —
``test_*_matches_legacy_on_valid_inputs`` 가 그것을 지킨다.
"""

from __future__ import annotations

import logging
import random
from datetime import UTC, datetime, time, timedelta, timezone

import pytest

from krx_quant_core.market import session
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


@pytest.mark.parametrize(
    "cutoff", ["", "   ", "10시", "ab:cd", "저녁", "930", "9:30", "2400", "0960", "10000"]
)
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


@pytest.mark.parametrize(
    "window",
    [
        "",
        "   ",
        "0900",  # 하이픈 없음
        "0900~0930",
        "0900-",  # 끝이 빔
        "-0930",  # 시작이 빔
        "ab-cd",
        "930-1000",  # 세 자리 시각
        "0900-0930-1000",
        "0900-2400",
    ],
)
def test_in_window_empty_or_malformed_does_not_block(window):
    # 빈 창 = 창 없음, 형식 오류도 True: 낙점 창을 닫지 않는다. 창 안팎 어느 시각이든.
    for now in ("0800", "0915", "1430"):
        assert in_window(now, window) is True


def test_in_window_reversed_is_an_empty_window():
    # 시작 > 끝 은 읽을 수 있는 값이라 형식 오류가 아니다 — 아무 시각도 안 들어가는 창.
    assert in_window("0930", "1000-0900") is False
    assert in_window("1000", "1000-0900") is False


def test_malformed_now_does_not_block():
    assert past_cutoff("나중", "1000") is False
    assert in_window("나중", "0900-0930") is True


# ---- 형식 오류 경고 -------------------------------------------------------------


@pytest.fixture
def fresh_warnings(monkeypatch):
    monkeypatch.setattr(session, "_warned", set())


def test_malformed_values_warn_once_per_value(fresh_warnings, caplog):
    with caplog.at_level(logging.WARNING, logger=session.__name__):
        for _ in range(3):  # 매 틱 불려도
            past_cutoff("1430", "930")
            in_window("0915", "0900-")
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 2  # 값마다 한 번
    assert any("'930'" in m for m in messages)
    assert any("'0900-'" in m for m in messages)


def test_valid_and_empty_values_do_not_warn(fresh_warnings, caplog):
    with caplog.at_level(logging.WARNING, logger=session.__name__):
        past_cutoff("1430", "1000")
        past_cutoff("1430", "")
        in_window("0915", "0900-0930")
        in_window("0915", "")
        in_window("0915", "1000-0900")
    assert caplog.records == []


# ---- 수치 동일성: 제대로 된 값에서는 옛 구현과 같다 ------------------------------
# 옛 구현(0.9.0 까지)은 숫자 문자열을 그대로 비교했다. 형식 오류 처리만 바로잡았고,
# 제대로 된 HHMM 값의 결과는 한 칸도 바뀌면 안 된다 — 소비 레포 숫자가 여기 달려 있다.


def _legacy_past_cutoff(now_hhmm: str, cutoff: str) -> bool:
    cut = cutoff.strip().replace(":", "")
    if not cut or not cut.isdigit():
        return False
    return now_hhmm.replace(":", "") > cut


def _legacy_in_window(now_hhmm: str, window: str) -> bool:
    if not window.strip():
        return True
    try:
        start, end = (p.strip().replace(":", "") for p in window.split("-", 1))
        return start <= now_hhmm.replace(":", "") <= end
    except ValueError:
        return True


ALL_HHMM = [f"{h:02d}{m:02d}" for h in range(24) for m in range(60)]


def _colon(hhmm: str) -> str:
    return f"{hhmm[:2]}:{hhmm[2:]}"


def test_past_cutoff_matches_legacy_on_valid_inputs():
    for cut in ALL_HHMM[::5] + ["0959", "1001", "1529"]:
        for now in ALL_HHMM:
            expected = _legacy_past_cutoff(now, cut)
            assert past_cutoff(now, cut) is expected, (now, cut)
        assert past_cutoff(_colon("1000"), _colon(cut)) is _legacy_past_cutoff("1000", cut)


def test_in_window_matches_legacy_on_valid_inputs():
    rng = random.Random(36)
    windows = ["0900-0930", "0900-1000", "0930-0930", "1000-0900", "0000-2359"]
    windows += [f"{rng.choice(ALL_HHMM)}-{rng.choice(ALL_HHMM)}" for _ in range(300)]
    for window in windows:
        for now in ALL_HHMM[::7] + ["0859", "0900", "0930", "0931", "1000", "1001"]:
            expected = _legacy_in_window(now, window)
            assert in_window(now, window) is expected, (now, window)
        start, end = window.split("-")
        assert in_window("0915", f"{_colon(start)} - {_colon(end)}") is _legacy_in_window(
            "0915", window
        )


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
