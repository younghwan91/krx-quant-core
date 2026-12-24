"""``OrderManager`` 재시작 복원용 상태 파일 — 만들기·검증·원자적 쓰기(옵트인, issue #53).

``OrderManager(state_path=...)`` 를 줄 때만 쓰인다. 파일 한 개(JSON)에 메모리에만 있던 세
상태를 담는다: ``own_orders``(내 주문번호), 분할 청산 누적 손익(``_open_realized``), 킬스위치
상태. 줄 모양은 :class:`~.schemas.OmsStateSnapshot` 이고 ``tests/test_schemas.py`` 가 고정한다.

원칙:

* **쓰기는 원자적이다.** 같은 디렉터리의 임시 파일에 쓰고 ``fsync`` 한 뒤 ``os.replace`` —
  쓰다 죽어도 이전 파일이 그대로 남는다. 반쯤 쓴 파일을 읽는 일이 없다.
* **읽기는 전부 아니면 전무다.** :func:`parse_snapshot` 은 모든 키·타입·유한성을 먼저 검사하고,
  하나라도 어긋나면 :class:`StateFileError` 를 던진다. 호출부(``OrderManager``)는 그때 아무
  상태도 바꾸지 않는다 — 반쯤 복원된 상태가 가장 위험하다.
* 이 모듈은 주문을 내거나 취소하지 않는다. 파일 I/O 와 검증만 한다.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from ..risk.killswitch import KILL_INVALID_PNL, KillSwitch
from .events import normalize_ord_no
from .schemas import KillStateRow, OmsStateSnapshot

__all__ = [
    "STATE_VERSION",
    "KillState",
    "ParsedSnapshot",
    "RestoreReport",
    "StateFileError",
    "dumps_snapshot",
    "kill_is_pristine",
    "kill_state_row",
    "parse_snapshot",
    "quarantine",
    "write_atomic",
]

#: 상태 파일 형식 버전. 모르는 버전은 손상으로 본다(추측해서 읽지 않는다).
STATE_VERSION = 1

_KILL_KEYS = (
    "day",
    "realized_krw",
    "peak_realized_krw",
    "consecutive_losses",
    "wins",
    "losses",
    "killed",
    "kill_reason",
)
_TOP_KEYS = ("version", "day", "own_orders", "open_realized", "kill")


class StateFileError(ValueError):
    """상태 파일이 손상됐거나 형식이 다르다. 복원은 아무것도 바꾸지 않아야 한다."""


@dataclass(frozen=True)
class KillState:
    """검증을 마친 킬스위치 상태(:class:`~krx_quant_core.risk.killswitch.KillSwitch` 공개 필드).

    Attributes:
        day: 킬스위치가 마지막으로 관측한 날짜. 관측 전이면 None.
        realized_krw: 그날 누적 실현손익(원).
        peak_realized_krw: 그날 실현손익 정점(원).
        consecutive_losses: 연속 손절 횟수.
        wins: 그날 이긴 청산 수.
        losses: 그날 진 청산 수.
        killed: 킬 발동 여부.
        kill_reason: 킬 사유(킬 전이면 빈 문자열).
    """

    day: date | None
    realized_krw: float
    peak_realized_krw: float
    consecutive_losses: int
    wins: int
    losses: int
    killed: bool
    kill_reason: str


@dataclass(frozen=True)
class ParsedSnapshot:
    """검증을 마친 상태 파일 내용.

    Attributes:
        day: 저장한 날(매니저 시계 날짜). 같은 날 재시작일 때만 주문번호·분할 누적을 되살린다.
        own_orders: 정규화한 내 주문번호.
        open_realized: 종목 → 분할 청산 누적 손익(원).
        kill: 킬스위치 상태. 매니저에 킬스위치가 없었으면 None.
    """

    day: date
    own_orders: frozenset[str]
    open_realized: dict[str, float]
    kill: KillState | None


@dataclass(frozen=True)
class RestoreReport:
    """재시작 복원 결과. :meth:`~.oms.OrderManager.reconcile` 처럼 **보고만** 한다.

    ``status``:

    * ``"restored"`` — 같은 날 상태를 되살렸다.
    * ``"stale"`` — 다른 날 상태다. 주문번호·분할 누적은 되살리지 않고, 킬 상태는 그대로 넣어
      킬스위치 자신의 날짜 규칙(다음 ``check`` 에서 날짜가 앞으로 갔으면 리셋)에 맡긴다.
    * ``"missing"`` — 파일이 없다(첫 실행이거나 파일을 잃었다). 아무것도 되살리지 않았다.
    * ``"corrupt"`` — 읽지 못했거나 형식이 다르다. 아무것도 되살리지 않았고, 파일은
      증거로 옆에 옮겨 두었다(``error`` 에 경로).

    ``kill``: ``"none"``(킬스위치나 저장된 킬 상태가 없음·복원 안 함), ``"restored"``(빈 킬스위치에
    저장 상태를 그대로 넣음), ``"escalated"``(이미 기록이 있는 킬스위치에 같은 날 킬만 덧씌움),
    ``"kept"``(이미 기록이 있어 그대로 둠 — 복원은 킬을 풀지 않는다).

    Attributes:
        status: 복원 결과(위 넷 중 하나).
        path: 상태 파일 경로.
        state_day: 파일이 저장된 날. 읽지 못했으면 None.
        own_orders: 되살린 주문번호 수.
        open_realized: 되살린 분할 청산 누적(종목 → 원).
        kill: 킬 상태 처리 결과.
        error: ``corrupt`` 일 때 사유. 아니면 빈 문자열.
    """

    status: Literal["restored", "stale", "missing", "corrupt"]
    path: Path
    state_day: date | None
    own_orders: int
    open_realized: dict[str, float]
    kill: Literal["none", "restored", "escalated", "kept"]
    error: str = ""

    @property
    def restored(self) -> bool:
        """같은 날 상태를 되살렸는가.

        Returns:
            ``status == "restored"`` 이면 True.
        """
        return self.status == "restored"


# ----- 만들기 -------------------------------------------------------------------


def kill_state_row(kill: KillSwitch) -> KillStateRow:
    """킬스위치 공개 필드를 상태 파일 행으로 옮긴다.

    Args:
        kill: 킬스위치.

    Returns:
        상태 파일의 ``kill`` 값. 손익이 NaN·inf 면 손익은 0 으로, 킬은 켜진 것으로 적는다 —
        그대로 두면 저장이 계속 실패해 재시작이 킬과 주문번호를 잃는다.
    """
    if not (math.isfinite(kill.realized_krw) and math.isfinite(kill.peak_realized_krw)):
        return {
            "day": kill.day.isoformat() if kill.day is not None else None,
            "realized_krw": 0.0,
            "peak_realized_krw": 0.0,
            "consecutive_losses": int(kill.consecutive_losses),
            "wins": int(kill.wins),
            "losses": int(kill.losses),
            "killed": True,
            "kill_reason": str(kill.kill_reason) or KILL_INVALID_PNL,
        }
    return {
        "day": kill.day.isoformat() if kill.day is not None else None,
        "realized_krw": float(kill.realized_krw),
        "peak_realized_krw": float(kill.peak_realized_krw),
        "consecutive_losses": int(kill.consecutive_losses),
        "wins": int(kill.wins),
        "losses": int(kill.losses),
        "killed": bool(kill.killed),
        "kill_reason": str(kill.kill_reason),
    }


def dumps_snapshot(
    *,
    day: date,
    own_orders: set[str],
    open_realized: dict[str, float],
    kill: KillSwitch | None,
) -> str:
    """상태를 파일 내용(JSON 문자열)으로 만든다. 같은 상태면 같은 문자열이다(정렬).

    Args:
        day: 저장하는 날(매니저 시계 날짜).
        own_orders: 정규화한 내 주문번호.
        open_realized: 종목 → 분할 청산 누적 손익(원).
        kill: 킬스위치. None 이면 ``kill`` 값이 null.

    Returns:
        JSON 문자열(끝에 개행).

    Raises:
        ValueError: 값에 NaN·inf 가 있을 때(``allow_nan=False`` — 읽을 때 손상으로 볼 값을
            쓰지 않는다).
    """
    snap: OmsStateSnapshot = {
        "version": STATE_VERSION,
        "day": day.isoformat(),
        "own_orders": sorted(own_orders),
        "open_realized": {c: float(v) for c, v in sorted(open_realized.items())},
        "kill": kill_state_row(kill) if kill is not None else None,
    }
    return json.dumps(snap, ensure_ascii=False, allow_nan=False, indent=1) + "\n"


# ----- 검증 ---------------------------------------------------------------------


def _exact_keys(obj: Any, keys: tuple[str, ...], where: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise StateFileError(f"{where}: 객체가 아니다({type(obj).__name__})")
    if set(obj) != set(keys):
        raise StateFileError(f"{where}: 키 불일치 {sorted(obj)} != {sorted(keys)}")
    return obj


def _finite(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise StateFileError(f"{where}: 숫자가 아니다({value!r})")
    out = float(value)
    if not math.isfinite(out):
        raise StateFileError(f"{where}: 유한하지 않다({value!r})")
    return out


def _count(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StateFileError(f"{where}: 0 이상 정수가 아니다({value!r})")
    return value


def _day(value: Any, where: str) -> date:
    if not isinstance(value, str):
        raise StateFileError(f"{where}: 날짜 문자열이 아니다({value!r})")
    try:
        return date.fromisoformat(value)
    except ValueError as e:
        raise StateFileError(f"{where}: 날짜가 아니다({value!r})") from e


def _parse_kill(obj: Any) -> KillState | None:
    if obj is None:
        return None
    k = _exact_keys(obj, _KILL_KEYS, "kill")
    killed = k["killed"]
    reason = k["kill_reason"]
    if not isinstance(killed, bool):
        raise StateFileError(f"kill.killed: bool 이 아니다({killed!r})")
    if not isinstance(reason, str):
        raise StateFileError(f"kill.kill_reason: 문자열이 아니다({reason!r})")
    if killed != bool(reason):
        # KillSwitch 는 킬과 사유를 함께 세우고 함께 지운다 — 어긋나면 어느 쪽도 믿지 않는다.
        raise StateFileError(f"kill: killed={killed} 와 kill_reason={reason!r} 가 어긋난다")
    return KillState(
        day=None if k["day"] is None else _day(k["day"], "kill.day"),
        realized_krw=_finite(k["realized_krw"], "kill.realized_krw"),
        peak_realized_krw=_finite(k["peak_realized_krw"], "kill.peak_realized_krw"),
        consecutive_losses=_count(k["consecutive_losses"], "kill.consecutive_losses"),
        wins=_count(k["wins"], "kill.wins"),
        losses=_count(k["losses"], "kill.losses"),
        killed=killed,
        kill_reason=reason,
    )


def parse_snapshot(text: str) -> ParsedSnapshot:
    """상태 파일 내용을 전부 검증해 읽는다. 하나라도 어긋나면 아무것도 돌려주지 않는다.

    Args:
        text: 파일 내용.

    Returns:
        검증을 마친 상태.

    Raises:
        StateFileError: JSON 이 아니거나, 버전·키·타입이 다르거나, 숫자가 유한하지 않을 때.
    """
    try:
        raw = json.loads(text)
    except ValueError as e:  # JSONDecodeError 는 ValueError
        raise StateFileError(f"JSON 이 아니다: {e}") from e
    top = _exact_keys(raw, _TOP_KEYS, "상태 파일")
    version = top["version"]
    if isinstance(version, bool) or version != STATE_VERSION:
        raise StateFileError(f"모르는 버전 {version!r}(지원 {STATE_VERSION})")
    day = _day(top["day"], "day")
    orders = top["own_orders"]
    if not isinstance(orders, list) or not all(isinstance(o, str) and o.strip() for o in orders):
        raise StateFileError("own_orders: 비지 않은 문자열 목록이 아니다")
    realized = top["open_realized"]
    if not isinstance(realized, dict):
        raise StateFileError("open_realized: 객체가 아니다")
    open_realized = {}
    for code, value in realized.items():
        if not code:
            raise StateFileError("open_realized: 빈 종목코드")
        open_realized[code] = _finite(value, f"open_realized[{code}]")
    return ParsedSnapshot(
        day=day,
        own_orders=frozenset(normalize_ord_no(o) for o in orders),
        open_realized=open_realized,
        kill=_parse_kill(top["kill"]),
    )


def kill_is_pristine(kill: KillSwitch) -> bool:
    """킬스위치에 아직 잃을 기록이 없는가(날짜 관측만 했어도 빈 것으로 본다).

    Args:
        kill: 킬스위치.

    Returns:
        킬 전이고 손익·정점·카운터가 전부 0 이면 True.
    """
    return (
        not kill.killed
        and not kill.kill_reason
        and kill.realized_krw == 0.0
        and kill.peak_realized_krw == 0.0
        and kill.consecutive_losses == 0
        and kill.wins == 0
        and kill.losses == 0
    )


# ----- 파일 I/O -----------------------------------------------------------------


def write_atomic(path: Path, text: str) -> None:
    """``text`` 를 ``path`` 에 원자적으로 쓴다(임시 파일 → ``fsync`` → ``os.replace``).

    Args:
        path: 대상 경로.
        text: 쓸 내용.

    Raises:
        OSError: 쓰기·교체에 실패했을 때(임시 파일은 지운다, 대상 파일은 그대로다).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    # 교체를 디렉터리 항목까지 내려 둔다(전원 차단 대비). 실패해도 파일 내용은 이미 안전하다.
    with contextlib.suppress(OSError):
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


def quarantine(path: Path, now: datetime) -> Path | None:
    """손상된 상태 파일을 옆으로 옮겨 증거로 남긴다. 다음 저장이 덮어쓰지 않게 한다.

    Args:
        path: 손상된 상태 파일.
        now: 이름에 붙일 시각.

    Returns:
        옮긴 경로. 옮기지 못했으면 None.
    """
    dest = path.with_name(f"{path.name}.corrupt-{now.strftime('%Y%m%dT%H%M%S')}")
    try:
        os.replace(path, dest)
    except OSError:
        return None
    return dest
