"""``OrderManager`` — 브로커 위의 주문관리 한 겹. 매수는 킬·가드, 청산은 보유만 본다.

scalp-it·daytrade-it 데몬이 실계좌(``KiwoomBroker``)나 모의(``PaperBroker``) 위에 같은
코드로 두르는 층이다. 핵심 비대칭:

* **매수(신규 진입)** 는 킬스위치 → :meth:`OrderGuard.reason` 순으로 막는다. 사유
  문자열은 가드 것을 한 글자도 바꾸지 않는다(주문 로그로 사고를 추적하므로).
* **매도(청산)** 는 킬스위치·블록리스트·화이트리스트·횟수 상한으로 막지 **않는다**.
  킬이 걸린 날일수록 들고 있는 포지션은 빠져나가야 한다 — 청산을 막으면 실포지션이
  감시도 손절도 없이 남는다(가드 N-1 과 같은 이유). 막는 것은 셋뿐이다: 1주 미만,
  가용 보유(보유 − 걸린 매도 잔량)보다 많이 파는 것(공매도·중복 청산 사고), 0 이하 지정가.

:class:`InstanceLock` 은 같은 계좌를 도는 데몬이 두 번 뜨는 것을 막는다(두 프로세스가
같은 신호로 주문을 두 번 낸다). :meth:`OrderManager.reconcile` 은 장부와 브로커 보유를
비교해 **보고만** 한다 — 어느 쪽이 맞는지 코드가 판단해 고치면 실계좌에서 엉뚱한
주문이 나갈 수 있으니, 판단은 사람 몫으로 남긴다.

**공유 계좌.** scalp-it·daytrade-it 은 같은 키움 계좌를 쓴다. 체결 조회는 계좌 단위라
다른 데몬 주문의 체결도 섞여 온다. 그래서 :meth:`OrderManager.sync` 는 이 매니저가 낸
주문번호(:attr:`OrderManager.own_orders`, :func:`~.events.normalize_ord_no` 로 정규화)의
체결만 장부에 반영하고 나머지는 :attr:`OrderManager.foreign_fills` 로 뺀다.

**재시작 복원(옵트인).** ``_open_realized``(분할 청산 누적 손익)·킬스위치 상태·``own_orders``
는 기본으로 메모리에만 있다 — 재시작 전에 낸 주문의 체결은 ``foreign_fills`` 로 빠지고, 재시작을
끼운 분할 청산의 승패는 재시작 뒤 조각만으로 갈린다. ``state_path`` 를 주면 매니저가 공개 메서드
호출마다 세 상태를 그 파일에 원자적으로 저장하고, 생성할 때 같은 날 상태를 되살린다
(:attr:`OrderManager.restore_report`). 복원은 주문을 내거나 취소하지 않고, 킬을 풀지 않으며,
파일이 없거나 손상되면 아무것도 되살리지 않는다(:mod:`.oms_state`).

**알려진 한계(후속 과제).**

* 제출이 ``UNKNOWN`` 인데 응답에 주문번호가 없으면(타임아웃) ``own_orders`` 에 넣을 번호가
  없다. 그 주문이 실제로 나가 체결되면 ``foreign_fills`` 로 빠진다 — 호출부는 UNKNOWN 뒤에
  미체결·잔고·``foreign_fills`` 를 보고 사람이 판단한다(재시도 금지).
"""

from __future__ import annotations

import fcntl
import functools
import json
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Concatenate, Literal, ParamSpec, TypeVar

from ..market.session import now_kst
from ..risk.killswitch import KillSwitch
from .book import PositionBook
from .broker import Broker
from .events import Fill, OrderStatus, normalize_ord_no
from .guards import OrderGuard
from .kiwoom_spec import InvalidOrderBody
from .oms_state import (
    KillState,
    RestoreReport,
    StateFileError,
    dumps_snapshot,
    kill_is_pristine,
    parse_snapshot,
    quarantine,
    write_atomic,
)
from .orders import OrderIntent, OrderResult
from .schemas import FillLogRow, OrderLogLine, OrderLogRow, StateRestoreLogRow

__all__ = [
    "AlreadyRunning",
    "InstanceLock",
    "ManagedResult",
    "OrderManager",
    "ReconcileReport",
    "RestoreReport",
]

_log = logging.getLogger(__name__)

_P = ParamSpec("_P")
_R = TypeVar("_R")


def _locked(
    fn: Callable[Concatenate[OrderManager, _P], _R],
) -> Callable[Concatenate[OrderManager, _P], _R]:
    """``OrderManager`` 공개 메서드를 매니저 잠금(``_lock``) 안에서 돌린다.

    ``state_path`` 가 있으면 메서드가 끝날 때(예외여도) 같은 잠금 안에서 상태 파일을 저장한다.
    없으면 저장 호출은 바로 돌아온다(기본 동작 그대로).

    Args:
        fn: 감쌀 메서드.

    Returns:
        같은 시그니처로 잠금을 잡고 부르는 메서드.
    """

    @functools.wraps(fn)
    def wrapper(self: OrderManager, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with self._lock:
            try:
                return fn(self, *args, **kwargs)
            finally:
                self._persist_state()

    return wrapper


class AlreadyRunning(RuntimeError):
    """같은 잠금 파일을 다른 인스턴스가 이미 잡고 있다."""


def _lacks_final_newline(path: Path) -> bool:
    """파일이 개행 없이 끝났는가. 확인할 수 없으면 ``False`` — 확인 실패로 기록을 잃지 않는다.

    Args:
        path: 덧붙이기 직전의 JSONL. 일반 파일이 아니면(파이프 등) 열지 않는다.

    Returns:
        비어 있지 않은 일반 파일의 마지막 바이트가 개행이 아니면 ``True``.
    """
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) != b"\n"
    except OSError:
        return False


class InstanceLock:
    """``flock(LOCK_EX|LOCK_NB)`` 기반 단일 인스턴스 잠금. 컨텍스트 매니저로도 쓴다.

    flock 은 **열린 파일 기술(open file description)** 단위라, 같은 프로세스에서도
    ``InstanceLock`` 객체 두 개가 같은 경로를 잡으면 충돌한다. 프로세스가 죽으면 커널이
    잠금을 풀어 주므로 낡은 잠금 파일이 재기동을 막지 않는다. 파일 안의 pid 는 사람이
    "누가 잡고 있나"를 볼 때 쓰는 참고값일 뿐 판정에 쓰지 않는다.

    Attributes:
        path: 잠금 파일 경로.

    Args:
        path: 잠금 파일 경로(없으면 만든다).
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._fd: int | None = None

    def acquire(self) -> InstanceLock:
        """잠금을 잡고 파일에 pid 를 적는다. 이미 잡고 있으면 그대로 돌려준다.

        Returns:
            자기 자신.

        Raises:
            AlreadyRunning: 다른 인스턴스가 이미 잠금을 잡고 있을 때.
        """
        if self._fd is not None:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise AlreadyRunning(f"이미 실행 중: {self.path}") from None
        except BaseException:
            os.close(fd)
            raise
        # 잠금을 잡은 뒤에만 비운다 — 먼저 비우면 실행 중인 쪽의 pid 를 지운다.
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        self._fd = fd
        return self

    def release(self) -> None:
        """잠금을 풀고 닫는다. 잡고 있지 않으면 무동작(두 번 불러도 안전)."""
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def __enter__(self) -> InstanceLock:
        """잠금을 잡는다(:meth:`acquire`).

        Returns:
            자기 자신.
        """
        return self.acquire()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """잠금을 푼다(:meth:`release`). 예외는 삼키지 않는다.

        Args:
            exc_type: 블록 안에서 난 예외 타입.
            exc: 블록 안에서 난 예외.
            tb: 그 예외의 traceback.
        """
        self.release()


@dataclass(frozen=True)
class ReconcileReport:
    """장부 vs 브로커 보유 차이. 수량은 주 단위, ``qty_mismatch`` 값은 ``(장부, 브로커)``.

    Attributes:
        only_book: 장부에만 있는 종목 → 수량.
        only_broker: 브로커에만 있는 종목 → 수량.
        qty_mismatch: 양쪽에 있지만 수량이 다른 종목 → ``(장부, 브로커)``.
    """

    only_book: dict[str, int]
    only_broker: dict[str, int]
    qty_mismatch: dict[str, tuple[int, int]]

    @property
    def ok(self) -> bool:
        """차이가 하나도 없는가.

        Returns:
            세 표가 모두 비었으면 True.
        """
        return not (self.only_book or self.only_broker or self.qty_mismatch)


@dataclass
class ManagedResult:
    """브로커 결과 + 매니저가 매긴 상태.

    Attributes:
        result: 브로커(또는 매니저가 만든) 주문 결과.
        status: 매니저가 매긴 주문 상태.
    """

    result: OrderResult
    status: OrderStatus


def _is_unknown(result: OrderResult) -> bool:
    """실제 제출을 시도했는데 ``return_code`` 가 없다 — 나갔는지 모른다.

    ``KiwoomBroker`` 는 예외를 던지지 않는다. 타임아웃·응답 파싱 실패도
    ``submitted=True, return_code=None`` 결과로 돌려주므로, 이 모양을 거부로 읽으면
    "안 나간 주문"으로 오인해 재시도·한도 미차감 사고가 난다.

    Args:
        result: 판정할 주문 결과.

    Returns:
        막히지 않은 실제 제출인데 ``return_code`` 가 없으면 True.
    """
    return (
        not result.blocked
        and not result.dry_run
        and result.submitted
        and result.return_code is None
    )


def _status_of(result: OrderResult) -> OrderStatus:
    """신규 주문 결과에 상태를 매긴다(BLOCKED → UNKNOWN → SUBMITTED → REJECTED 순).

    Args:
        result: 주문 결과.

    Returns:
        주문 상태.
    """
    if result.blocked:
        return OrderStatus.BLOCKED
    if _is_unknown(result):
        return OrderStatus.UNKNOWN
    if result.ok:
        return OrderStatus.SUBMITTED
    return OrderStatus.REJECTED


class OrderManager:
    """킬·가드·장부·브로커를 묶는 주문 창구.

    가드의 일일 횟수 카운트(:meth:`OrderGuard.record_order`) 규칙: **매수가 가드를
    통과했고, dry-run 으로 통과했거나 실제 제출이 성공(``result.ok``)했거나 결과가
    ``UNKNOWN``(나갔는지 모름 — 예외·``return_code`` 없음)일 때** 센다. 브로커가
    거부(rc≠0)하거나 막은 주문은 세지 않는다 — 나가지 않은 주문으로 상한이 닳으면
    정작 필요한 진입이 막힌다. UNKNOWN 을 세는 이유는 반대다: 나간 주문을 안 세면
    상한을 넘겨 산다. 청산 매도는 가드를 거치지 않으므로 세지 않는다
    (세면 청산이 늘수록 매수 한도가 줄어드는 엉뚱한 결합이 생긴다).

    ``clock`` 은 킬스위치 날짜와 주문 로그 시각에 쓴다. 가드도 같은 시계로 만들어야
    일일 리셋 시점이 어긋나지 않는다.

    ``own_orders_only``(기본 ``True``)면 :meth:`sync` 는 :attr:`own_orders` 의 체결만
    반영한다(공유 계좌 — 모듈 docstring). 계좌를 혼자 쓰는 게 확실할 때만 ``False``.

    **소비 레포 규약 스위치**(기본값은 전부 위 규칙 그대로 — 2026-10-05 감사에서 scalp-it
    ``KiwoomOrderClient`` 가 코어 매니저로 갈아타지 못하던 차이 네 가지를 옵션으로 열었다):

    - ``preorder_holdings_check``: 매수 직전 ``broker.holdings()`` 를 조회해 보유 종목을 매수
      차단에 병합하고(:meth:`OrderGuard.holdings_reason`), 조회가 **실패하면 주문을 거부**한다
      (fail-closed — 사유 ``주문 직전 잔고조회 실패 → fail-closed 로 주문 거부: …``).
    - ``guard_sells``: 청산도 가드의 정적 판정(차단·화이트리스트·수량·밴드)과 횟수 상한을
      거치고 횟수에 센다. scalp-it 은 ``HELD_STOCK_CODES`` 를 어느 방향으로도 건드리지 않으려고
      이렇게 한다. 기본 ``False`` 가 코어 원칙("청산은 막지 않는다")이다.
    - ``count_rejected``: 가드를 통과한 주문은 브로커가 거부(rc≠0)해도 센다(scalp-it 은 POST
      전에 센다). 기본 ``False`` 는 "나간 주문만 센다".
    - ``loss_eps``: 승패 판정에서 ``cum < -loss_eps`` 를 손실로 본다. scalp-it 은 ``1e-9``
      (본전은 승).
    - ``exit_reserve_own_only``: 청산 가용 수량 = 보유 − 걸린 매도 잔량에서, 보유를 **장부**로
      셀 때는 걸린 매도도 :attr:`own_orders` 의 것만 뺀다. 기본 ``False`` 는 계좌의 모든 매도
      잔량을 빼서, 공유 계좌에서 다른 데몬의 매도가 걸려 있으면 내 청산이 "보유 초과"로 막힌다
      (청산은 막지 않는다는 원칙과 충돌 — AUDIT_MASTER H5). 켜기 전에 재시작 때 이전 세션의
      주문번호를 :attr:`own_orders` 에 되살려야 한다(``state_path``) — 비어 있으면 재시작 전에
      걸어 둔 내 매도를 예약하지 못해 같은 포지션을 두 번 청산 주문할 수 있다.
    - ``invalid_body_blocked``: 브로커가 POST 전에 :class:`~.kiwoom_spec.InvalidOrderBody`
      (바디가 공식 필드 표와 안 맞음)를 올리면 ``UNKNOWN`` 대신 ``BLOCKED``(사유
      ``invalid_body: …``)로 매기고 일일 횟수를 쓰지 않는다(``count_rejected`` 면 가드 통과 때
      이미 센 1건은 그대로다). 취소도 같은 예외면 ``BLOCKED``. 다른 예외는 지금처럼 ``UNKNOWN``.
      기본 ``False`` 는 지금 동작 — 이 예외도 "나갔는지 모름"으로 보고 센다(AUDIT_MASTER L5).
    - ``state_path``: 재시작 복원용 상태 파일(JSON, :mod:`.oms_state`). 주면 (1) 생성할 때 파일을
      읽어 **같은 날**(매니저 시계 날짜) 상태면 :attr:`own_orders`·분할 청산 누적을 되살리고,
      킬 상태는 빈 킬스위치에만 그대로 넣는다(다른 날 상태면 킬스위치 자신의 날짜 규칙이 다음
      ``check`` 에서 리셋한다). 기록이 이미 있는 킬스위치에는 같은 날 킬만 덧씌운다 — 복원은
      킬을 풀지 않는다. 결과는 :attr:`restore_report` 와 ``state_restore`` 로그 행. (2) 공개
      메서드가 끝날 때마다 바뀐 상태를 원자적으로 저장한다(임시 파일 → ``os.replace``). 파일이
      없거나 손상되면 아무것도 되살리지 않고 크게 로그를 남기며, 손상 파일은 옆으로 옮겨 둔다.
      복원·저장 실패는 예외로 올리지 않는다(청산을 막지 않는다). 매니저 하나에 파일 하나 —
      두 매니저가 같은 파일을 쓰면 서로 덮어쓴다. 기본 ``None`` 이면 파일 I/O 가 없다(지금 동작).

    **스레드.** :meth:`buy`·:meth:`sell`·:meth:`cancel`·:meth:`sync`·:meth:`reconcile`·
    :meth:`save_state` 은
    매니저 하나의 재진입 잠금(``threading.RLock``)으로 직렬화된다. 웹소켓 스레드의 ``buy`` 와
    타이머 스레드의 ``sync`` 가 겹쳐도 (1) 제출 응답을 받아 :attr:`own_orders` 에 넣기 전에
    그 체결을 조회해 ``foreign_fills`` 로 흘리거나 (2) 두 ``sync`` 가 같은 누적 체결을 읽어 한
    체결을 두 번 반영하지 않는다(AUDIT_MASTER M1). 잠금은 순서만 정한다 — 재시도·재제출은
    없다. 대가로 제출이 진행 중이면 조회가 그 한 번(~100ms)을 기다린다. 장부·킬스위치를
    매니저 밖에서 따로 고치는 코드는 이 잠금 밖이다.

    Attributes:
        broker: 주문을 낼 브로커.
        guard: 매수(와 ``guard_sells`` 면 청산) 안전 가드.
        book: 체결을 반영할 포지션 장부.
        kill: 킬스위치. None 이면 킬 판정·기록을 건너뛴다.
        own_orders: 이 매니저가 낸 주문번호(정규화).
        foreign_fills: 다른 주체의 체결(장부·킬에 반영 안 함).
        unmatched_fills: 장부가 적용하지 못한 체결.
        restore_report: ``state_path`` 를 줬을 때 생성 시 복원 결과. 안 줬으면 None.

    Args:
        broker: 주문을 낼 브로커.
        guard: 주문 안전 가드.
        book: 포지션 장부.
        kill: 킬스위치. None 이면 쓰지 않는다.
        clock: 현재 시각 함수(킬 날짜·로그 시각).
        order_log: 주문 로그 JSONL 경로. None 이면 기록하지 않는다.
        own_orders_only: 내 주문번호의 체결만 반영할지.
        preorder_holdings_check: 매수 직전 잔고조회로 보유 종목 매수를 막을지.
        guard_sells: 청산에도 가드·횟수 상한을 적용할지.
        count_rejected: 가드 통과 시점에 횟수를 셀지(거부돼도 센다).
        loss_eps: 손실 판정 임계값(``cum < -loss_eps`` 이면 손실).
        exit_reserve_own_only: 보유를 장부로 셀 때 청산 예약에서 내 매도 잔량만 뺄지.
        invalid_body_blocked: POST 전 ``InvalidOrderBody`` 를 UNKNOWN 대신 BLOCKED 로 매길지.
        state_path: 재시작 복원용 상태 파일 경로. None 이면 저장·복원하지 않는다.
    """

    def __init__(
        self,
        broker: Broker,
        *,
        guard: OrderGuard,
        book: PositionBook,
        kill: KillSwitch | None = None,
        clock: Callable[[], datetime] = now_kst,
        order_log: Path | str | None = None,
        own_orders_only: bool = True,
        preorder_holdings_check: bool = False,
        guard_sells: bool = False,
        count_rejected: bool = False,
        loss_eps: float = 0.0,
        exit_reserve_own_only: bool = False,
        invalid_body_blocked: bool = False,
        state_path: Path | str | None = None,
    ) -> None:
        self.broker = broker
        self.guard = guard
        self.book = book
        self.kill = kill
        self._clock = clock
        self._order_log = Path(order_log) if order_log is not None else None
        self._own_orders_only = own_orders_only
        self._preorder_holdings_check = preorder_holdings_check
        self._guard_sells = guard_sells
        self._count_rejected = count_rejected
        self._loss_eps = float(loss_eps)
        self._exit_reserve_own_only = exit_reserve_own_only
        self._invalid_body_blocked = invalid_body_blocked
        #: 공개 표면(buy·sell·cancel·sync·reconcile) 직렬화. 재진입 — 콜백이 다시 불러도 안 막힌다.
        self._lock = threading.RLock()
        #: 이 매니저가 낸 주문번호(정규화). 상태가 SUBMITTED·UNKNOWN 이고 번호가 있는 것.
        self.own_orders: set[str] = set()
        #: 다른 주체(같은 계좌의 다른 데몬·HTS 수동 주문 등)의 체결 — 장부·킬에 반영 안 함.
        self.foreign_fills: list[Fill] = []
        #: 장부가 적용하지 못한 체결(``PositionBook.apply`` 가 ``ValueError``). 대개 장부
        #: 밖에서 이미 들고 있던 보유(브로커 보유로 청산한 경우)나 중복 체결이다. 킬스위치에는
        #: 반영하지 않았다 — :meth:`reconcile` 결과와 함께 호출부·사람이 확인한다.
        self.unmatched_fills: list[Fill] = []
        #: 종목별로 "포지션이 열린 뒤 지금까지" 분할 청산 실현손익 합. 완전 청산 때 리셋.
        #: 날짜로는 리셋하지 않는다 — 장중 데몬은 매일 청산하고 끝난다는 전제(오버나잇
        #: 분할 청산이면 전날 조각이 다음 날 승패 판정에 섞인다).
        self._open_realized: dict[str, float] = {}
        self._state_path = Path(state_path) if state_path is not None else None
        #: 마지막으로 파일에 쓴 상태 문자열 — 안 바뀌었으면 다시 쓰지 않는다.
        self._state_saved: str | None = None
        #: 생성 때 복원 결과(``state_path`` 가 없으면 None).
        self.restore_report: RestoreReport | None = None
        if self._state_path is not None:
            with self._lock:
                self.restore_report = self._restore_state(self._state_path)

    @property
    def _dry_run(self) -> bool:
        """브로커가 dry-run 모드인가(``dry_run`` 속성이 없으면 False).

        Returns:
            브로커의 ``dry_run`` 값.
        """
        return bool(getattr(self.broker, "dry_run", False))

    # ----- 주문 --------------------------------------------------------------

    @_locked
    def buy(self, code: str, qty: int, price: int, *, ref_price: float | None) -> ManagedResult:
        """신규 진입. 킬스위치 → 가드 → 제출 순. 먼저 걸린 사유 하나로 막는다.

        브로커 호출이 예외를 던지거나 ``return_code`` 없는 제출 결과면 ``UNKNOWN`` 으로
        기록하고 돌려준다(데몬을 죽이지 않는다). 주문이 실제로 나갔는지 알 수 없으므로
        횟수는 **보수적으로 센다**. UNKNOWN 은 재시도 금지 — 미체결·잔고로 확인한다.

        Args:
            code: 종목코드.
            qty: 매수 수량(주).
            price: 지정가(원).
            ref_price: 가격 밴드 판정의 참조가.

        Returns:
            브로커 결과와 매니저가 매긴 상태.
        """
        intent = OrderIntent(side="buy", code=code, qty=qty, price=price)
        if self.kill is not None:
            kill_reason = self.kill.check(self._clock().date())
            if kill_reason:
                return self._finish(self._blocked(intent, f"kill:{kill_reason}"))
        guard_reason = self.guard.reason(intent, ref_price)
        if guard_reason:
            return self._finish(self._blocked(intent, guard_reason))
        if self._preorder_holdings_check:
            holdings_reason = self._holdings_reason(intent)
            if holdings_reason:
                return self._finish(self._blocked(intent, holdings_reason))
        if self._count_rejected:
            self.guard.record_order(code)  # scalp-it 규약: 가드 통과 = 1건, POST 결과 무관
        try:
            result = self.broker.submit(intent)
        except Exception as e:  # 어떤 브로커 예외든 기록하고 계속 돈다
            if self._is_blocked_body(e):
                return self._finish(self._blocked(intent, f"invalid_body: {e}"))
            if not self._count_rejected:
                self.guard.record_order(code)
            return self._finish(self._errored(intent, e), OrderStatus.UNKNOWN, track=True)
        if not self._count_rejected and (result.ok or _is_unknown(result)):
            self.guard.record_order(code)  # dry-run 통과·제출 성공·나갔는지 모름
        return self._finish(result, track=True)

    def _holdings_reason(self, intent: OrderIntent) -> str | None:
        """매수 직전 잔고조회 → 보유 종목 매수 차단 병합. 조회 실패는 fail-closed(거부).

        Args:
            intent: 낼 매수 주문.

        Returns:
            차단 사유(조회 실패 포함). 통과면 None.
        """
        try:
            held = list(self.broker.holdings().keys())
        except Exception as e:
            return f"주문 직전 잔고조회 실패 → fail-closed 로 주문 거부: {e}"
        return self.guard.holdings_reason(intent, held)

    @_locked
    def sell(
        self, code: str, qty: int, price: int, *, ref_price: float | None = None
    ) -> ManagedResult:
        """청산. **킬·가드로 막지 않는다** — 막으면 실포지션이 무감시로 남는다.

        막는 것: 1주 미만, 가용 보유 초과, 0 이하 지정가. 가용 보유 = 보유 − 브로커에
        이미 걸린 매도 잔량(같은 포지션을 두 번 청산 주문하는 사고 방지). 잔고·미체결
        조회가 예외면 order_log 에 남기고 그 검사만 건너뛴다(청산 경로는 죽지 않는다).

        보유는 **장부가 있으면 장부가 우선**이고, 장부에 없을 때만 브로커 보유를 본다
        (재시작 직후 장부가 비어 있어도 실계좌 포지션은 청산할 수 있어야 한다). 그래서
        장부 밖에서 들고 있던 주식은 장부 포지션이 있는 동안 청산 한도에 안 잡히고,
        :meth:`reconcile` 의 ``qty_mismatch`` 로 드러난다. 브로커 보유로 낸 청산의 체결은
        장부가 적용하지 못할 수 있다 — :meth:`sync` 가 :attr:`unmatched_fills` 로 뺀다.

        ``ref_price`` 는 매수와 호출 모양을 맞추려고 받을 뿐 판정에 쓰지 않는다 — 급락 중
        청산 지정가가 밴드 밖이라고 막히면 안 된다.

        Args:
            code: 종목코드.
            qty: 매도 수량(주).
            price: 지정가(원).
            ref_price: ``guard_sells`` 일 때만 가드 판정에 쓰는 참조가.

        Returns:
            브로커 결과와 매니저가 매긴 상태.
        """
        intent = OrderIntent(side="sell", code=code, qty=qty, price=price)
        if self._guard_sells:
            guard_reason = self.guard.reason(intent, ref_price)
            if guard_reason:
                return self._finish(self._blocked(intent, guard_reason))
        del ref_price
        if qty < 1:
            return self._finish(self._blocked(intent, f"청산 수량이 1주 미만: {qty}"))
        held = self._held_for_exit(code)
        if held is not None:
            own_only = self._exit_reserve_own_only and self.book.position(code) is not None
            available = held - self._pending_sell_qty(code, own_only=own_only)
            if qty > available:
                return self._finish(
                    self._blocked(intent, f"청산 수량이 보유 초과: {qty} > {available}")
                )
        if price <= 0:
            return self._finish(self._blocked(intent, f"지정가가 0 이하: {price}"))
        if self._guard_sells and self._count_rejected:
            self.guard.record_order(code)
        try:
            result = self.broker.submit(intent)
        except Exception as e:
            if self._is_blocked_body(e):
                return self._finish(self._blocked(intent, f"invalid_body: {e}"))
            if self._guard_sells and not self._count_rejected:
                self.guard.record_order(code)
            return self._finish(self._errored(intent, e), OrderStatus.UNKNOWN, track=True)
        if self._guard_sells and not self._count_rejected and (result.ok or _is_unknown(result)):
            self.guard.record_order(code)
        return self._finish(result, track=True)

    @_locked
    def cancel(self, ord_no: str, intent: OrderIntent) -> ManagedResult:
        """미체결 취소. 킬·가드와 무관(취소는 위험을 줄이는 쪽).

        예외·``return_code`` 없음은 UNKNOWN(취소가 먹혔는지 모름 — 미체결로 확인).

        Args:
            ord_no: 취소할 원주문번호.
            intent: 원주문의 intent.

        Returns:
            브로커 결과와 매니저가 매긴 상태.
        """
        try:
            result = self.broker.cancel(ord_no, intent)
        except Exception as e:
            if self._is_blocked_body(e):
                return self._finish(self._blocked(intent, f"invalid_body: {e}"))
            return self._finish(self._errored(intent, e), OrderStatus.UNKNOWN)
        if result.blocked:
            status = OrderStatus.BLOCKED
        elif _is_unknown(result):
            status = OrderStatus.UNKNOWN
        elif result.ok:
            status = OrderStatus.CANCELED
        else:
            status = OrderStatus.REJECTED
        return self._finish(result, status)

    # ----- 체결·대사 ----------------------------------------------------------

    @_locked
    def sync(self) -> list[Fill]:
        """새 체결을 장부에 반영하고, 청산 손익을 킬스위치에 기록한다. 반영 대상 fill 을 돌려준다.

        ``poll_fills`` 가 예외면 ``poll_fills_failed`` 로그만 남기고 ``[]`` — 체결 조회
        한 번 실패로 :meth:`EngineCore.feed` 가 매 이벤트마다 터지면 청산 로직까지 멈춘다.

        ``own_orders_only`` 면 :attr:`own_orders` 에 없는 주문번호의 fill 은
        :attr:`foreign_fills` 와 ``foreign_fill`` 로그 행으로 빼고 돌려주지 않는다(같은
        계좌 다른 데몬의 체결이 이 장부·킬스위치에 섞이면 안 된다).

        ``poll_fills`` 는 이미 커서를 넘겼으므로 한 fill 이 실패해도 나머지는 **각각**
        처리한다 — 예외로 빠져나가면 남은 체결이 장부·킬스위치에서 영영 사라진다.
        장부가 적용 못 한 fill 은 :attr:`unmatched_fills` 에 쌓고 킬스위치는 건드리지 않는다.

        킬스위치 기록: 분할 청산 중간 조각은 ``record_realized``(손익만, 승패 없음), 포지션이
        닫히는 조각에서 ``record_trade`` 한 번 — 승패는 그 포지션의 분할 손익 **합계**로
        가른다. 조각마다 한 거래로 세면 3분할 손절 한 번이 연속손절 3회가 된다.
        ``record_trade`` 도 손익을 더하므로 마지막 조각 손익만 넘긴다(이중 합산 방지).

        Returns:
            이번에 장부 반영 대상이 된 내 체결. 조회 실패면 빈 목록.
        """
        try:
            polled = self.broker.poll_fills()
        except Exception as e:
            self._log_row(
                {
                    "ts": self._clock().isoformat(sep=" ", timespec="seconds"),
                    "event": "poll_fills_failed",
                    "error": f"{type(e).__name__}: {e}",
                }
            )
            return []
        fills: list[Fill] = []
        for fill in polled:
            if self._own_orders_only and normalize_ord_no(fill.ord_no) not in self.own_orders:
                self.foreign_fills.append(fill)
                self._log_row({**self._fill_row(fill), "event": "foreign_fill"})
                continue
            fills.append(fill)
        for fill in fills:
            try:
                realized = self.book.apply(fill)
            except ValueError as e:
                self.unmatched_fills.append(fill)
                self._log_row({**self._fill_row(fill), "event": "unmatched_fill", "error": str(e)})
                continue
            except Exception as e:  # journal I/O 등 — 남은 fill 을 잃지 않게 각각 처리한다
                # journal 쓰기에서 터졌다면 메모리 장부는 이미 반영됐을 수 있다 — 킬스위치는
                # 이 fill 손익을 모른다. 이벤트명을 달리 남겨 사람이 reconcile 로 대사한다.
                self.unmatched_fills.append(fill)
                self._log_row(
                    {
                        **self._fill_row(fill),
                        "event": "book_apply_failed",
                        "error": f"{type(e).__name__}: {e}",
                    }
                )
                continue
            if fill.side != "sell":
                continue
            cum = self._open_realized.get(fill.code, 0.0) + realized
            on = fill.ts.date()
            if self.book.position(fill.code) is not None:
                self._open_realized[fill.code] = cum
                if self.kill is not None:
                    self.kill.record_realized(realized, on=on)
            else:
                self._open_realized.pop(fill.code, None)
                if self.kill is not None:
                    self.kill.record_trade(realized, on=on, is_loss=cum < -self._loss_eps)
        return fills

    @_locked
    def reconcile(self) -> ReconcileReport:
        """장부 vs 브로커 보유. **고치지 않고 보고만 한다.**

        Returns:
            장부와 브로커 보유의 차이.
        """
        book = {c: h.qty for c, h in self.book.positions().items()}
        broker = {c: h.qty for c, h in self.broker.holdings().items() if h.qty > 0}
        return ReconcileReport(
            only_book={c: q for c, q in book.items() if c not in broker},
            only_broker={c: q for c, q in broker.items() if c not in book},
            qty_mismatch={
                c: (q, broker[c]) for c, q in book.items() if c in broker and broker[c] != q
            },
        )

    # ----- 재시작 복원 ---------------------------------------------------------

    @_locked
    def save_state(self) -> bool:
        """지금 상태를 ``state_path`` 에 저장한다(바뀌었을 때만 쓴다).

        공개 메서드는 끝날 때 알아서 저장한다. 매니저 밖에서 킬스위치를 직접 고쳤을 때
        (``kill.force_stop()``·소비 레포의 ``record_trade``) 바로 남기려면 부른다.

        Returns:
            파일이 지금 메모리 상태와 같으면 True. ``state_path`` 가 없으면 True(할 일 없음).
            저장에 실패하면 False(로그만 남기고 예외는 올리지 않는다).
        """
        return self._persist_state()

    def _persist_state(self) -> bool:
        """상태가 바뀌었으면 상태 파일에 원자적으로 쓴다. 어떤 실패도 올리지 않는다.

        Returns:
            파일이 지금 메모리 상태와 같으면 True, 쓰기에 실패하면 False.
        """
        if self._state_path is None:
            return True
        try:
            text = dumps_snapshot(
                day=self._clock().date(),
                own_orders=self.own_orders,
                open_realized=self._open_realized,
                kill=self.kill,
            )
            if text == self._state_saved:
                return True
            write_atomic(self._state_path, text)
        except Exception:
            # 주문은 이미 나갔다 — 여기서 올리면 호출부가 실패로 읽고 재시도할 수 있다.
            _log.error("OMS state save failed (%s)", self._state_path, exc_info=True)
            return False
        self._state_saved = text
        return True

    def _restore_state(self, path: Path) -> RestoreReport:
        """상태 파일을 읽어 되살린다. 주문을 내지 않고, 실패하면 아무것도 바꾸지 않는다.

        같은 날 상태면 :attr:`own_orders`·``_open_realized`` 를 되살린다. 킬 상태는
        빈 킬스위치(:func:`~.oms_state.kill_is_pristine`)에만 그대로 넣고, 다른 날 상태라도
        넣는다 — 날짜가 앞으로 갔으면 킬스위치가 다음 ``check`` 에서 스스로 리셋한다. 기록이
        이미 있는 킬스위치는 건드리지 않되, 같은 날 저장된 킬은 덧씌운다(킬을 풀지 않는다).

        Args:
            path: 상태 파일 경로.

        Returns:
            복원 결과. 같은 내용을 ``state_restore`` 로그 행과 표준 로거에도 남긴다.
        """
        now = self._clock()
        today = now.date()
        if not path.exists():
            return self._report_restore(
                RestoreReport("missing", path, None, 0, {}, "none"), now
            )
        try:
            snap = parse_snapshot(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, StateFileError) as e:
            moved = quarantine(path, now)
            where = f"; moved to {moved}" if moved is not None else "; could not move it aside"
            return self._report_restore(
                RestoreReport(
                    "corrupt", path, None, 0, {}, "none", f"{type(e).__name__}: {e}{where}"
                ),
                now,
            )
        # 검증이 끝났다 — 여기부터는 실패할 수 없는 대입뿐이다(반쯤 복원된 상태가 없다).
        kill_outcome = self._restore_kill(snap.kill)
        if snap.day == today:
            self.own_orders |= snap.own_orders
            self._open_realized.update(snap.open_realized)
            report = RestoreReport(
                "restored",
                path,
                snap.day,
                len(snap.own_orders),
                dict(snap.open_realized),
                kill_outcome,
            )
        else:
            report = RestoreReport("stale", path, snap.day, 0, {}, kill_outcome)
        return self._report_restore(report, now)

    def _restore_kill(
        self, saved: KillState | None
    ) -> Literal["none", "restored", "escalated", "kept"]:
        """저장된 킬 상태를 킬스위치에 넣는다. 킬을 풀지 않는다.

        Args:
            saved: 검증을 마친 킬 상태. None 이면 할 일 없음.

        Returns:
            처리 결과(:class:`~.oms_state.RestoreReport` 의 ``kill``).
        """
        kill = self.kill
        if kill is None or saved is None:
            return "none"
        if kill_is_pristine(kill):
            # 잃을 기록이 없다 — 저장 상태를 그대로 넣고 날짜 판단은 킬스위치에 맡긴다.
            kill.day = saved.day
            kill.realized_krw = saved.realized_krw
            kill.peak_realized_krw = saved.peak_realized_krw
            kill.consecutive_losses = saved.consecutive_losses
            kill.wins = saved.wins
            kill.losses = saved.losses
            kill.killed = saved.killed
            kill.kill_reason = saved.kill_reason
            return "restored"
        if saved.killed and not kill.killed and saved.day is not None and saved.day == kill.day:
            kill.killed = True
            kill.kill_reason = saved.kill_reason
            return "escalated"
        return "kept"

    def _report_restore(self, report: RestoreReport, now: datetime) -> RestoreReport:
        """복원 결과를 주문 로그와 표준 로거에 남긴다.

        Args:
            report: 복원 결과.
            now: 로그 시각.

        Returns:
            받은 ``report`` 그대로.
        """
        row: StateRestoreLogRow = {
            "ts": now.isoformat(sep=" ", timespec="seconds"),
            "event": "state_restore",
            "status": report.status,
            "state_day": report.state_day.isoformat() if report.state_day else None,
            "own_orders": report.own_orders,
            "open_realized": len(report.open_realized),
            "kill": report.kill,
        }
        if report.error:
            row["error"] = report.error
        self._log_row(row)
        if report.status == "corrupt":
            _log.error(
                "OMS state file unreadable — restored NOTHING (own_orders empty, kill not "
                "restored; exits are not blocked): %s: %s",
                report.path,
                report.error,
            )
        elif report.status == "missing":
            _log.warning("OMS state file missing — restored nothing: %s", report.path)
        elif report.status == "stale":
            _log.warning(
                "OMS state file is from %s (today %s) — own_orders/partial-exit PnL not restored, "
                "kill state handed to KillSwitch day rollover (kill=%s)",
                report.state_day,
                now.date(),
                report.kill,
            )
        else:
            _log.info(
                "OMS state restored from %s: own_orders=%d open_realized=%d kill=%s",
                report.path,
                report.own_orders,
                len(report.open_realized),
                report.kill,
            )
        return report

    # ----- 내부 --------------------------------------------------------------

    def _held_for_exit(self, code: str) -> int | None:
        """청산 한도용 보유. 장부 우선, 없으면 브로커. 브로커 조회 실패면 ``None``.

        ``None`` 이면 보유 검사를 건너뛴다 — 잔고 조회가 실패했다고 청산을 막으면
        포지션이 무감시로 남는다. 실제 초과 매도는 브로커(증권사)가 보유 부족으로 거부한다.

        Args:
            code: 종목코드.

        Returns:
            청산 한도용 보유 수량. 브로커 조회 실패면 None.
        """
        pos = self.book.position(code)
        if pos is not None:
            return pos.qty
        try:
            broker_pos = self.broker.holdings().get(code)
        except Exception as e:
            self._log_failure("holdings_failed", code, e)
            return None
        return broker_pos.qty if broker_pos is not None else 0

    def _pending_sell_qty(self, code: str, *, own_only: bool = False) -> int:
        """브로커에 걸린 이 종목 매도 잔량. 조회 실패면 0(예약 없이 내보낸다 — 이유는 위와 같다).

        ``own_only`` 면 :attr:`own_orders` 에 있는 주문의 잔량만 센다.

        Args:
            code: 종목코드.
            own_only: 내 주문번호(:attr:`own_orders`)의 잔량만 셀지.

        Returns:
            미체결 매도 잔량 합(주). 조회 실패면 0.
        """
        try:
            return sum(
                o.remaining
                for o in self.broker.open_orders()
                if o.code == code
                and o.side == "sell"
                and (not own_only or normalize_ord_no(o.ord_no) in self.own_orders)
            )
        except Exception as e:
            self._log_failure("open_orders_failed", code, e)
            return 0

    def _fill_row(self, fill: Fill) -> FillLogRow:
        """체결 1건을 주문 로그 행으로 만든다.

        Args:
            fill: 체결.

        Returns:
            로그 행(dict).
        """
        return {
            "ts": self._clock().isoformat(sep=" ", timespec="seconds"),
            "ord_no": fill.ord_no,
            "code": fill.code,
            "side": fill.side,
            "qty": fill.qty,
            "price": fill.price,
            "fill_ts": fill.ts.isoformat(),
        }

    def _log_failure(
        self, event: Literal["holdings_failed", "open_orders_failed"], code: str, exc: Exception
    ) -> None:
        """조회 실패를 주문 로그에 남긴다.

        Args:
            event: 로그 이벤트 이름(예: ``holdings_failed``).
            code: 종목코드.
            exc: 조회 중 난 예외.
        """
        self._log_row(
            {
                "ts": self._clock().isoformat(sep=" ", timespec="seconds"),
                "event": event,
                "code": code,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )

    def _is_blocked_body(self, exc: Exception) -> bool:
        """``invalid_body_blocked`` 이고 예외가 POST 전 바디 검사 실패인가.

        기본(``False``)이면 언제나 False — 예외는 지금처럼 UNKNOWN 이다.

        Args:
            exc: 브로커 제출·취소 중 난 예외.

        Returns:
            BLOCKED 로 매길 예외면 True.
        """
        return self._invalid_body_blocked and isinstance(exc, InvalidOrderBody)

    def _blocked(self, intent: OrderIntent, reason: str) -> OrderResult:
        """매니저가 막은 주문의 결과를 만든다.

        Args:
            intent: 막힌 주문.
            reason: 차단 사유.

        Returns:
            ``blocked=True`` 인 결과.
        """
        return OrderResult(
            intent=intent,
            dry_run=self._dry_run,
            submitted=False,
            blocked=True,
            blocked_reason=reason,
        )

    def _errored(self, intent: OrderIntent, exc: Exception) -> OrderResult:
        """브로커 호출 예외를 나갔는지 모르는(UNKNOWN 모양) 결과로 바꾼다.

        Args:
            intent: 내려던 주문.
            exc: 브로커 호출 중 난 예외.

        Returns:
            ``submitted=True``·``return_code=None`` 인 결과.
        """
        # submitted=True: 요청이 브로커에 닿았는지 모른다 — 안 나갔다고 가정하지 않는다.
        # dry_run=False: 예외는 "아무것도 확인되지 않았다"는 뜻이다. dry-run 브로커라도
        # dry_run=True 로 두면 OrderResult.ok 가 True 가 되어 실패가 통과로 읽힌다.
        return OrderResult(
            intent=intent,
            dry_run=False,
            submitted=True,
            return_code=None,
            return_msg=f"{type(exc).__name__}: {exc}",
        )

    def _finish(
        self, result: OrderResult, status: OrderStatus | None = None, *, track: bool = False
    ) -> ManagedResult:
        """상태를 매기고, 필요하면 주문번호를 추적하고, 주문 로그를 남긴다.

        Args:
            result: 주문 결과.
            status: 매길 상태. None 이면 결과에서 판정한다.
            track: 제출·UNKNOWN 이면 주문번호를 ``own_orders`` 에 넣을지.

        Returns:
            결과와 상태.
        """
        managed = ManagedResult(result=result, status=status or _status_of(result))
        # 취소는 넣지 않는다 — 남의 주문을 취소한 기록이 그 주문을 "내 것"으로 만들면 안 된다.
        if (
            track
            and managed.status in (OrderStatus.SUBMITTED, OrderStatus.UNKNOWN)
            and result.ord_no
        ):
            self.own_orders.add(normalize_ord_no(result.ord_no))
        row: OrderLogRow = {**result.to_record(ts=self._clock()), "status": str(managed.status)}
        if result.return_msg:
            row["return_msg"] = result.return_msg
        self._log_row(row)
        return managed

    def _log_row(self, row: OrderLogLine) -> None:
        """주문 로그에 JSONL 한 줄을 append 한다. 로그 경로가 없으면 무동작.

        쓰기 실패는 예외로 올리지 않고 표준 로거(``logging.error``)에 행 전체를 남긴다.
        앞 쓰기가 개행 없이 끊겼으면 개행부터 넣어 새 행이 거기 붙지 않게 한다. 쓰다 만
        조각은 주문 기록의 증거라 지우지 않는다 — 로그를 읽는 쪽은 못 읽는 줄을 견뎌야 한다.
        줄 모양은 :data:`~.schemas.OrderLogLine`.

        Args:
            row: 기록할 행.
        """
        # 주문 로그는 broker.submit **뒤에** 쓴다 — 여기서 예외가 나가면 이미 나간 주문이
        # 호출부에 "실패"로 보이고, 예외를 재시도로 다루는 데몬이 같은 주문을 두 번 낸다.
        # sync 안에서는 커서가 이미 넘어간 남은 fill 을 잃는다. 그래서 어떤 실패도 삼키고
        # 표준 로거에 행 전체를 남긴다. 직렬화는 default=str — 지금 직렬화되는 행은 그대로다.
        if self._order_log is None:
            return
        try:
            line = json.dumps(row, ensure_ascii=False, default=str) + "\n"
            self._order_log.parent.mkdir(parents=True, exist_ok=True)
            if _lacks_final_newline(self._order_log):
                line = "\n" + line
            with open(self._order_log, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
        except Exception:
            _log.error("order_log write failed (%s): %r", self._order_log, row, exc_info=True)
