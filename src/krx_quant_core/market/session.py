"""KRX 정규장 세션 시각과 KST 시계.

daytrade-it 은 ``brokers/base.py`` 와 ``quant_airflow_db_client.py`` 에 ``KST`` 를
두 번 정의했고, scalp-it 은 naive 로컬시각에 KST 를 가정했다. 여기가 정본이다.

시각 문자열 헬퍼(``past_cutoff``·``in_window``)는 scalp-it ``realtime/leader_scan.py``
에서 옮겼다 — 설정 오타 하나로 거래일을 날리지 않도록 **형식 오류는 막지 않는
쪽**으로 동작하는 규약을 그대로 유지한다. 형식 오류는 ``parse_hhmm`` 이 읽지 못하는
값 전부다(``"930"``·``"0900-"``·``"ab-cd"`` 포함). 막지 않는 대신 값마다 한 번
경고 로그를 남겨 오타가 조용히 묻히지 않게 한다.
"""

from __future__ import annotations

import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

_log = logging.getLogger(__name__)

__all__ = [
    "CLOSING_AUCTION_START",
    "KST",
    "PRE_OPEN_AUCTION_START",
    "REGULAR_CLOSE",
    "REGULAR_OPEN",
    "in_regular_session",
    "in_window",
    "now_kst",
    "parse_hhmm",
    "past_cutoff",
]

KST = ZoneInfo("Asia/Seoul")

#: 장전 동시호가 시작(08:30). 08:30~09:00 호가 접수, 09:00 단일가 체결.
PRE_OPEN_AUCTION_START = time(8, 30)
#: 정규장 시작.
REGULAR_OPEN = time(9, 0)
#: 장마감 동시호가 시작(15:20). 이후 15:30 까지 접수만, 15:30 단일가 체결.
CLOSING_AUCTION_START = time(15, 20)
#: 정규장 종료(단일가 체결 시각).
REGULAR_CLOSE = time(15, 30)


def now_kst() -> datetime:
    """현재 KST 시각(tz-aware).

    Returns:
        ``Asia/Seoul`` 시간대가 붙은 현재 시각.
    """
    return datetime.now(KST)


def parse_hhmm(text: str) -> time:
    """``"0930"``·``"09:30"`` → ``time(9, 30)``. 형식이 틀리면 ``ValueError``.

    Args:
        text: ``HHMM`` 또는 ``HH:MM`` 형식 문자열.

    Returns:
        해당 시각.

    Raises:
        ValueError: 네 자리 숫자 형식이 아닐 때.
    """
    digits = text.strip().replace(":", "")
    if len(digits) != 4 or not digits.isdigit():
        raise ValueError(f"expected HHMM or HH:MM, got {text!r}")
    return time(int(digits[:2]), int(digits[2:]))


_warned: set[tuple[str, str]] = set()


def _warn_once(kind: str, value: str, effect: str) -> None:
    """형식 오류 값마다 한 번만 경고한다 — 매 틱 부르는 루프에서 로그가 넘치지 않게.

    Args:
        kind: 값의 종류(로그 앞머리).
        value: 읽지 못한 원래 값.
        effect: 그 결과 어떻게 처리했는지(로그 끝).
    """
    key = (kind, value)
    if key in _warned:
        return
    _warned.add(key)
    _log.warning("%s %r 를 HHMM 시각으로 읽을 수 없다 — %s", kind, value, effect)


def past_cutoff(now_hhmm: str, cutoff: str) -> bool:
    """``now_hhmm`` 이 ``cutoff``(예 ``"1000"``)을 **지났나**.

    빈 값이면 ``False``(컷오프 없음). 형식 오류(``"930"``·``"10시"`` 등 ``parse_hhmm`` 이
    거부하는 값)도 ``False`` — 막지 않는다(오타로 하루를 날리지 않는다). 형식 오류는
    값마다 한 번 경고 로그를 남긴다.

    Args:
        now_hhmm: 현재 시각(``HHMM`` 또는 ``HH:MM``).
        cutoff: 마감 시각(``HHMM`` 또는 ``HH:MM``).

    Returns:
        ``now_hhmm`` 이 ``cutoff`` 보다 늦으면 True.
    """
    if not cutoff.strip():
        return False
    try:
        cut = parse_hhmm(cutoff)
    except ValueError:
        _warn_once("cutoff", cutoff, "컷오프를 걸지 않는다")
        return False
    try:
        now = parse_hhmm(now_hhmm)
    except ValueError:
        _warn_once("now", now_hhmm, "컷오프를 걸지 않는다")
        return False
    return now > cut


def in_window(now_hhmm: str, window: str) -> bool:
    """``now_hhmm`` 이 ``window``(예 ``"0900-0930"``, 양끝 포함) 안인가.

    빈 문자열이면 항상 ``True``(창 없음). 형식 오류도 ``True`` — 창을 닫지 않는다.
    형식 오류는 하이픈이 없거나 양끝 중 하나라도 ``parse_hhmm`` 이 거부하는 값이다
    (``"0900-"``·``"ab-cd"``·``"930-1000"`` 포함). 값마다 한 번 경고 로그를 남긴다.
    시작이 끝보다 늦은 창(``"1000-0900"``)은 형식 오류가 아니라 빈 창이다 — 늘 ``False``.

    Args:
        now_hhmm: 현재 시각(``HHMM`` 또는 ``HH:MM``).
        window: ``"HHMM-HHMM"`` 형식의 시간 창.

    Returns:
        창 안이거나 창이 없거나 형식이 틀리면 True.
    """
    if not window.strip():
        return True
    start_text, sep, end_text = window.partition("-")
    try:
        if not sep:
            raise ValueError("no '-'")
        start, end = parse_hhmm(start_text), parse_hhmm(end_text)
    except ValueError:
        _warn_once("window", window, "창을 닫지 않는다")
        return True
    try:
        now = parse_hhmm(now_hhmm)
    except ValueError:
        _warn_once("now", now_hhmm, "창을 닫지 않는다")
        return True
    return start <= now <= end


def in_regular_session(ts: datetime) -> bool:
    """``ts`` 가 정규장(09:00 이상 15:30 미만, KST) 안인가. 휴장일은 보지 않는다.

    naive datetime 은 KST 로 간주한다.

    Args:
        ts: 검사할 시각.

    Returns:
        평일 정규장 시간이면 True.
    """
    local = ts.astimezone(KST) if ts.tzinfo else ts
    t = local.time()
    return local.weekday() < 5 and REGULAR_OPEN <= t < REGULAR_CLOSE
