"""``OrderManager`` 잠금·판별 실패 체결 경고·``invalid_body_blocked``.

이슈 #51, AUDIT_MASTER M1·L3·L5.

`fills_verified=True` 로 체결 조회를 켜면 타이머 스레드의 ``sync()`` 와 전략 스레드의
``buy()`` 가 겹친다. 그때 (1) 제출 응답 전에 들어온 내 체결이 ``foreign_fills`` 로 새거나
(2) 같은 누적 체결이 두 번 반영되면 안 된다. 경합 창은 이벤트·몽키패치로 벌려서 잠금이
없으면 **반드시** 겹치게 만든다(잠금이 있으면 기다림 제한시간만큼 늦어질 뿐 통과한다).

실주문 없음 — 가짜 브로커와 가짜 kiwoom-client api 만 쓴다.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest

import krx_quant_core.execution.kiwoom_broker as kb
from krx_quant_core.execution.book import PositionBook
from krx_quant_core.execution.events import Fill, Holding, OrderStatus
from krx_quant_core.execution.guards import OrderGuard, OrderGuardConfig
from krx_quant_core.execution.kiwoom_broker import KiwoomBroker
from krx_quant_core.execution.kiwoom_spec import InvalidOrderBody
from krx_quant_core.execution.oms import OrderManager
from krx_quant_core.execution.orders import OrderIntent, OrderResult
from krx_quant_core.execution.paper import PaperBroker

CODE = "005930"
T0 = datetime(2026, 9, 16, 9, 0, 0)
#: 잠금이 없을 때 두 번째 스레드가 겹쳐 들어오기를 기다리는 시간. 잠금이 있으면 이만큼 늦어진다.
OVERLAP_WAIT = 0.3
JOIN = 10.0


def _clock() -> datetime:
    return T0


def _oms(broker: Any, **kw: Any) -> tuple[OrderManager, OrderGuard, PositionBook]:
    guard = OrderGuard(OrderGuardConfig(max_qty=100, price_band_pct=0.03), clock=_clock)
    book = PositionBook()
    om = OrderManager(broker, guard=guard, book=book, clock=_clock, **kw)
    return om, guard, book


def _start(fn: Any) -> threading.Thread:
    t = threading.Thread(target=fn, daemon=True)
    t.start()
    return t


# ------------------------------------------------- M1: buy ↔ 타이머 sync 경합


class _FilledBeforeResponseBroker:
    """POST 가 응답을 돌려주기 **전에** 거래소가 이미 체결한 상황을 흉내 낸다.

    ``submit`` 은 체결을 조회 대기열에 넣은 뒤 ``release`` 까지 멈춘다. 그 사이 ``poll_fills``
    가 불리면(잠금이 없으면) 아직 ``own_orders`` 에 없는 주문번호의 체결을 받는다.
    """

    ORD_NO = "0000042"

    def __init__(self) -> None:
        self.in_submit = threading.Event()
        self.release = threading.Event()
        self.submitting = False
        self.polled_during_submit = False
        self.pending: list[Fill] = []

    def submit(self, intent: OrderIntent) -> OrderResult:
        self.submitting = True
        self.pending.append(
            Fill(self.ORD_NO, intent.code, intent.side, intent.qty, float(intent.price), T0)
        )
        self.in_submit.set()
        self.release.wait(JOIN)
        self.submitting = False
        return OrderResult(
            intent=intent, dry_run=False, submitted=True, ord_no=self.ORD_NO, return_code=0
        )

    def cancel(self, ord_no: str, intent: OrderIntent) -> OrderResult:  # pragma: no cover
        raise AssertionError("not used")

    def open_orders(self) -> list[Any]:
        return []

    def holdings(self) -> dict[str, Holding]:
        return {}

    def poll_fills(self) -> list[Fill]:
        if self.submitting:
            self.polled_during_submit = True
        out, self.pending = self.pending, []
        return out


def test_timer_sync_during_buy_does_not_leak_own_fill_to_foreign():
    broker = _FilledBeforeResponseBroker()
    om, guard, book = _oms(broker)
    results: list[Any] = []
    synced: list[Fill] = []

    t_buy = _start(lambda: results.append(om.buy(CODE, 5, 10_000, ref_price=10_000)))
    assert broker.in_submit.wait(JOIN)
    t_sync = _start(lambda: synced.extend(om.sync()))  # 타이머 스레드
    t_sync.join(OVERLAP_WAIT)  # 잠금이 없으면 여기서 이미 foreign 으로 분류하고 끝난다
    broker.release.set()
    t_buy.join(JOIN)
    t_sync.join(JOIN)
    assert not t_buy.is_alive() and not t_sync.is_alive()

    assert broker.polled_during_submit is False  # 제출이 끝날 때까지 조회가 기다렸다
    assert results[0].status is OrderStatus.SUBMITTED
    assert om.own_orders == {"42"}  # normalize_ord_no
    assert om.foreign_fills == []
    assert [f.ord_no for f in synced] == [broker.ORD_NO]
    assert book.position(CODE).qty == 5
    assert guard.count_total == 1  # 잠금은 순서만 정한다 — 재제출·이중 계수 없음


# ------------------------------------------- M1: 같은 누적 체결을 두 스레드가 읽음


def _kiwoom(fills_row: dict[str, Any]) -> KiwoomBroker:
    api = SimpleNamespace(
        order=SimpleNamespace(
            buy_order=lambda **kw: {"return_code": 0, "ord_no": "0000001"},
            sell_order=lambda **kw: {"return_code": 0, "ord_no": "0000002"},
            cancel_order=lambda **kw: {"return_code": 0},
        ),
        account=SimpleNamespace(
            evaluation_balance_detail=lambda **kw: {},
            unfilled_orders=lambda **kw: {},
            filled_orders=lambda **kw: {"cntr": [dict(fills_row)]},
        ),
    )
    return KiwoomBroker(api, dry_run=False, fills_verified=True)


def _overlap_probe(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """``_diff_fills`` 가 기준선을 읽고(prev) 고치기 전 구간에서 다른 스레드를 기다린다.

    ``_side_from_row`` 는 증분이 있을 때 그 구간 한가운데서 불린다. 잠금이 없으면 두 스레드가
    여기서 만나 둘 다 prev=0 으로 같은 증분을 낸다. 잠금이 있으면 첫 스레드만 들어와
    ``OVERLAP_WAIT`` 뒤 혼자 나가고, 두 번째는 갱신된 기준선을 보고 증분 0 이 된다.
    """
    real = kb._side_from_row
    state = {"inside": 0, "max_inside": 0}
    lock = threading.Lock()
    other = threading.Event()

    def probe(row: dict[str, Any]) -> str | None:
        with lock:
            state["inside"] += 1
            state["max_inside"] = max(state["max_inside"], state["inside"])
            if state["inside"] > 1:
                other.set()
        other.wait(OVERLAP_WAIT)
        with lock:
            state["inside"] -= 1
        return real(row)

    monkeypatch.setattr(kb, "_side_from_row", probe)
    return state


FILL_ROW = {
    "ord_no": "0000001", "stk_cd": "A005930", "io_tp_nm": "매수",
    "cntr_qty": "10", "cntr_pric": "10000",
}


def test_two_sync_threads_apply_cumulative_fill_once(monkeypatch):
    broker = _kiwoom(FILL_ROW)
    # 매니저 잠금만으로 막히는지 본다 — 브로커 쪽 잠금은 일부러 끈다
    # (잠금 없는 다른 Broker 구현 위에서도 안전해야 한다).
    broker._fills_lock = contextlib.nullcontext()  # type: ignore[assignment]
    om, _, book = _oms(broker)
    assert om.buy(CODE, 10, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    state = _overlap_probe(monkeypatch)

    out: list[list[Fill]] = [[], []]
    threads = [_start(lambda i=i: out[i].extend(om.sync())) for i in range(2)]
    for t in threads:
        t.join(JOIN)
    assert not any(t.is_alive() for t in threads)

    assert state["max_inside"] == 1
    assert sum(f.qty for f in out[0] + out[1]) == 10
    assert book.position(CODE).qty == 10  # 두 번 반영되면 20
    assert om.foreign_fills == [] and om.unmatched_fills == []


def test_kiwoom_poll_fills_threads_emit_cumulative_increment_once(monkeypatch):
    """매니저를 거치지 않고 브로커를 직접 두 스레드가 불러도 증분은 한 번만 나온다."""
    broker = _kiwoom(FILL_ROW)
    state = _overlap_probe(monkeypatch)

    out: list[list[Fill]] = [[], []]
    threads = [_start(lambda i=i: out[i].extend(broker.poll_fills())) for i in range(2)]
    for t in threads:
        t.join(JOIN)
    assert not any(t.is_alive() for t in threads)

    assert state["max_inside"] == 1
    assert sorted(len(o) for o in out) == [0, 1]
    assert sum(f.qty for f in out[0] + out[1]) == 10


def test_manager_lock_is_reentrant():
    """잠금 안에서 다시 공개 메서드를 불러도(콜백 등) 교착하지 않는다."""
    om, _, _ = _oms(PaperBroker())
    with om._lock:
        assert om.buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
        assert om.sync() == []
        assert om.reconcile().ok


# ------------------------------------------------- L3: 판별 실패 체결 경고


@pytest.mark.parametrize(
    ("row", "why"),
    [
        ({"ord_no": "0000007", "stk_cd": "A005930", "cntr_qty": "5", "cntr_pric": "1"}, "side"),
        ({"ord_no": "0000007", "stk_cd": "", "io_tp_nm": "매도", "cntr_qty": "5"}, "code"),
    ],
)
def test_unclassified_fill_logs_warning(caplog, row, why):
    broker = _kiwoom(row)
    with caplog.at_level(logging.WARNING, logger="krx_quant_core.execution.kiwoom_broker"):
        assert broker.poll_fills() == []
        assert broker.poll_fills() == []  # 기준선이 넘어가 같은 증분은 다시 경고하지 않는다
    assert broker.skipped_rows == 1
    warns = [r.getMessage() for r in caplog.records if "판별 실패" in r.getMessage()]
    assert len(warns) == 1, why
    msg = warns[0]
    assert "ord_no=0000007" in msg and "qty=5" in msg
    assert "code=" in msg and "side=" in msg


def test_prime_does_not_warn_on_unclassified_baseline(caplog):
    row = {"ord_no": "0000007", "stk_cd": "A005930", "cntr_qty": "5"}
    broker = _kiwoom(row)
    with caplog.at_level(logging.WARNING, logger="krx_quant_core.execution.kiwoom_broker"):
        broker.prime()
    assert caplog.records == [] and broker.skipped_rows == 0


# ------------------------------------------------- L5: InvalidOrderBody 분류


BODY_MSG = "kt10000 바디에 필수 필드 누락·빈 값: ['ord_qty']"


class _InvalidBodyBroker(PaperBroker):
    """POST 전 바디 검사에서 막히는 브로커(KiwoomBroker 의 validate_order_body 와 같은 자리)."""

    def __init__(self, exc: Exception | None = None, **kw: Any) -> None:
        super().__init__(**kw)
        self.exc = exc or InvalidOrderBody(BODY_MSG)

    def submit(self, intent: OrderIntent) -> OrderResult:
        raise self.exc

    def cancel(self, ord_no: str, intent: OrderIntent) -> OrderResult:
        raise self.exc


def _held() -> dict[str, Holding]:
    return {CODE: Holding(CODE, 5, 10_000.0)}


def test_invalid_body_default_stays_unknown_and_counted(tmp_path):
    """기본(``invalid_body_blocked=False``)은 지금 동작 그대로 — UNKNOWN, 횟수 씀."""
    log = tmp_path / "orders.jsonl"
    om, guard, _ = _oms(_InvalidBodyBroker(holdings=_held()), order_log=log)
    b = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert b.status is OrderStatus.UNKNOWN
    assert b.result.submitted and b.result.return_code is None and not b.result.blocked
    assert b.result.return_msg == f"InvalidOrderBody: {BODY_MSG}"
    assert guard.count_total == 1
    assert om.sell(CODE, 1, 10_000).status is OrderStatus.UNKNOWN
    assert om.cancel("P1", b.result.intent).status is OrderStatus.UNKNOWN
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in rows] == ["unknown", "unknown", "unknown"]


def test_invalid_body_blocked_opt_in(tmp_path):
    log = tmp_path / "orders.jsonl"
    om, guard, _ = _oms(
        _InvalidBodyBroker(holdings=_held()), order_log=log, invalid_body_blocked=True
    )
    reason = f"invalid_body: {BODY_MSG}"
    b = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert b.status is OrderStatus.BLOCKED
    assert b.result.blocked and not b.result.submitted
    assert b.result.blocked_reason == reason
    assert guard.count_total == 0  # 확실히 안 나갔다 — 한도를 쓰지 않는다
    s = om.sell(CODE, 1, 10_000)
    assert s.status is OrderStatus.BLOCKED and s.result.blocked_reason == reason
    c = om.cancel("P1", b.result.intent)
    assert c.status is OrderStatus.BLOCKED and c.result.blocked_reason == reason
    assert om.own_orders == set()
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in rows] == ["blocked", "blocked", "blocked"]


def test_invalid_body_blocked_leaves_other_exceptions_unknown():
    om, guard, _ = _oms(
        _InvalidBodyBroker(RuntimeError("boom"), holdings=_held()), invalid_body_blocked=True
    )
    b = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert b.status is OrderStatus.UNKNOWN and b.result.return_msg == "RuntimeError: boom"
    assert guard.count_total == 1


def test_invalid_body_blocked_with_count_rejected_keeps_pre_post_count():
    """``count_rejected`` 는 가드 통과 때 이미 센다 — opt-in 이 그 1건을 되돌리지 않는다."""
    om, guard, _ = _oms(
        _InvalidBodyBroker(holdings=_held()), invalid_body_blocked=True, count_rejected=True
    )
    assert om.buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.BLOCKED
    assert guard.count_total == 1


def test_invalid_body_blocked_guard_sells_not_counted():
    om, guard, _ = _oms(
        _InvalidBodyBroker(holdings=_held()), invalid_body_blocked=True, guard_sells=True
    )
    assert om.sell(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.BLOCKED
    assert guard.count_total == 0
