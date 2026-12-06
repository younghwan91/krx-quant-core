"""``OrderManager``·``InstanceLock``·``ReconcileReport`` — 매수는 킬·가드, 청산은 보유만 본다.

브로커는 :class:`PaperBroker` 를 쓴다(실주문 없음). 시계는 가드와 매니저가 같은
가짜 시계를 공유한다 — 둘의 날짜가 어긋나면 일일 카운터 리셋 시점이 달라진다.
"""

from __future__ import annotations

import json
import os
from datetime import datetime

import pytest

from krx_quant_core.execution.book import PositionBook
from krx_quant_core.execution.events import Fill, Holding, OrderStatus
from krx_quant_core.execution.guards import OrderGuard, OrderGuardConfig
from krx_quant_core.execution.oms import (
    AlreadyRunning,
    InstanceLock,
    OrderManager,
    ReconcileReport,
)
from krx_quant_core.execution.orders import OrderIntent, OrderResult
from krx_quant_core.execution.paper import PaperBroker
from krx_quant_core.risk.killswitch import KillSwitch, KillSwitchConfig

CODE = "005930"
T0 = datetime(2026, 9, 16, 9, 0, 0)


class _Clock:
    def __init__(self, t: datetime = T0) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def _guard(clock: _Clock, **kw) -> OrderGuard:
    cfg = OrderGuardConfig(**{"max_qty": 10, "price_band_pct": 0.03, **kw})
    return OrderGuard(cfg, clock=clock)


def _oms(
    *,
    broker=None,
    kill: KillSwitch | None = None,
    order_log=None,
    guard_kw: dict | None = None,
    book: PositionBook | None = None,
) -> tuple[OrderManager, PaperBroker, OrderGuard, PositionBook, _Clock]:
    clock = _Clock()
    broker = broker if broker is not None else PaperBroker()
    guard = _guard(clock, **(guard_kw or {}))
    book = book if book is not None else PositionBook()
    om = OrderManager(broker, guard=guard, book=book, kill=kill, clock=clock, order_log=order_log)
    return om, broker, guard, book, clock


# ------------------------------------------------------------------ buy


def test_buy_passes_and_counts():
    om, broker, guard, _, _ = _oms()
    mr = om.buy(CODE, 5, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.SUBMITTED
    assert mr.result.ok and mr.result.ord_no == "P000001"
    assert guard.count_total == 1 and guard.count_by_code == {CODE: 1}
    assert len(broker.open_orders()) == 1


def test_kill_blocks_buy_but_not_sell():
    kill = KillSwitch()
    kill.force_stop()
    broker = PaperBroker(holdings={CODE: Holding(CODE, 10, 10_000.0)})
    om, broker, guard, _, _ = _oms(broker=broker, kill=kill)

    mr = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.BLOCKED
    assert mr.result.blocked and mr.result.blocked_reason == "kill:manual_stop"
    assert not mr.result.submitted
    assert guard.count_total == 0
    assert broker.open_orders() == []

    sell = om.sell(CODE, 10, 9_000)
    assert sell.status is OrderStatus.SUBMITTED
    assert sell.result.ok


def test_guard_reason_string_is_identical():
    om, broker, guard, _, _ = _oms()
    # 가격 밴드 밖 지정가
    intent = OrderIntent(side="buy", code=CODE, qty=1, price=11_000)
    expected = guard.reason(intent, 10_000)
    assert expected  # 사유가 있어야 이 테스트가 의미 있다
    mr = om.buy(CODE, 1, 11_000, ref_price=10_000)
    assert mr.status is OrderStatus.BLOCKED
    assert mr.result.blocked_reason == expected
    assert guard.count_total == 0
    assert broker.open_orders() == []


def test_guard_lists_and_counts_do_not_block_exit():
    """블록리스트·화이트리스트·횟수 상한은 청산을 막지 않는다."""
    broker = PaperBroker(holdings={CODE: Holding(CODE, 3, 10_000.0)})
    om, _, guard, _, _ = _oms(
        broker=broker,
        guard_kw={
            "blocklist": frozenset({CODE}),
            "whitelist": frozenset({"000660"}),
            "max_orders_total": 1,
        },
    )
    guard.record_order("000660")  # 총량 상한 소진
    mr = om.sell(CODE, 3, 10_000)
    assert mr.status is OrderStatus.SUBMITTED
    assert guard.count_total == 1  # 청산은 카운트하지 않는다


class _DryBroker(PaperBroker):
    def submit(self, intent: OrderIntent) -> OrderResult:
        return OrderResult(intent=intent, dry_run=True, submitted=False)


class _RejectBroker(PaperBroker):
    def submit(self, intent: OrderIntent) -> OrderResult:
        return OrderResult(
            intent=intent, dry_run=False, submitted=True, return_code=1, return_msg="거부"
        )


def test_dry_run_pass_counts():
    om, _, guard, _, _ = _oms(broker=_DryBroker())
    mr = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.result.dry_run and mr.result.ok
    assert mr.status is OrderStatus.SUBMITTED
    assert guard.count_total == 1


def test_rejected_broker_response_does_not_count():
    om, _, guard, _, _ = _oms(broker=_RejectBroker())
    mr = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.REJECTED
    assert guard.count_total == 0


def test_broker_blocked_is_blocked_status():
    # PaperBroker 는 보유 부족 매도를 blocked 로 돌려준다. 장부는 보유가 있다고 믿는 상황.
    book = PositionBook()
    book.apply(Fill("X1", CODE, "buy", 5, 10_000, T0))
    om, _, _, _, _ = _oms(book=book)  # 브로커 보유는 비어 있음
    mr = om.sell(CODE, 5, 10_000)
    assert mr.status is OrderStatus.BLOCKED
    assert mr.result.blocked_reason == "paper: 보유 부족"


# ------------------------------------------------------------------ sell


def test_sell_over_holdings_blocked_uses_book_first():
    book = PositionBook()
    book.apply(Fill("X1", CODE, "buy", 3, 10_000, T0))
    broker = PaperBroker(holdings={CODE: Holding(CODE, 100, 10_000.0)})
    om, broker, _, _, _ = _oms(broker=broker, book=book)
    mr = om.sell(CODE, 4, 10_000)
    assert mr.status is OrderStatus.BLOCKED
    assert mr.result.blocked_reason == "청산 수량이 보유 초과: 4 > 3"
    assert broker.open_orders() == []


def test_sell_falls_back_to_broker_holdings_when_book_empty():
    broker = PaperBroker(holdings={CODE: Holding(CODE, 2, 10_000.0)})
    om, _, _, _, _ = _oms(broker=broker)
    assert om.sell(CODE, 3, 10_000).result.blocked_reason == "청산 수량이 보유 초과: 3 > 2"
    assert om.sell(CODE, 2, 10_000).status is OrderStatus.SUBMITTED


def test_sell_nothing_held_blocked():
    om, _, _, _, _ = _oms()
    mr = om.sell(CODE, 1, 10_000)
    assert mr.result.blocked_reason == "청산 수량이 보유 초과: 1 > 0"


def test_sell_non_positive_price_blocked():
    broker = PaperBroker(holdings={CODE: Holding(CODE, 2, 10_000.0)})
    om, _, _, _, _ = _oms(broker=broker)
    mr = om.sell(CODE, 1, 0)
    assert mr.status is OrderStatus.BLOCKED
    assert mr.result.blocked_reason == "지정가가 0 이하: 0"


# ------------------------------------------------------------------ cancel


def test_cancel_ok_and_missing():
    om, broker, _, _, _ = _oms()
    mr = om.buy(CODE, 1, 9_000, ref_price=9_000)
    intent = mr.result.intent
    c = om.cancel(mr.result.ord_no, intent)
    assert c.status is OrderStatus.CANCELED
    assert broker.open_orders() == []
    c2 = om.cancel("P999999", intent)
    assert c2.status is OrderStatus.REJECTED


# ------------------------------------------------------------------ sync


def test_sync_updates_book_and_triggers_consecutive_loss_kill():
    kill = KillSwitch(KillSwitchConfig(max_consecutive_losses=2))
    om, broker, _, book, _ = _oms(kill=kill)

    for i in range(2):
        t = T0.replace(minute=i * 2)
        assert om.buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
        broker.on_quote(CODE, t, bid=9_990, ask=10_000)
        fills = om.sync()
        assert [f.side for f in fills] == ["buy"]
        assert book.position(CODE).qty == 1
        assert om.sell(CODE, 1, 9_700).status is OrderStatus.SUBMITTED
        broker.on_quote(CODE, t.replace(second=30), bid=9_700, ask=9_710)
        fills = om.sync()
        assert [f.side for f in fills] == ["sell"]
        assert book.position(CODE) is None

    assert kill.consecutive_losses == 2
    assert kill.killed and kill.kill_reason == "consecutive_losses"
    blocked = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert blocked.result.blocked_reason == "kill:consecutive_losses"


def test_sync_without_kill():
    om, broker, _, book, _ = _oms()
    om.buy(CODE, 2, 10_000, ref_price=10_000)
    broker.on_quote(CODE, T0, bid=9_990, ask=10_000)
    assert len(om.sync()) == 1
    assert book.position(CODE).qty == 2
    assert om.sync() == []


# ------------------------------------------------------------------ reconcile


def test_reconcile_reports_three_differences_without_fixing():
    book = PositionBook()
    book.apply(Fill("a", "000001", "buy", 5, 1_000, T0))  # 장부에만
    book.apply(Fill("b", "000002", "buy", 3, 1_000, T0))  # 수량 불일치
    book.apply(Fill("c", "000003", "buy", 7, 1_000, T0))  # 일치
    broker = PaperBroker(
        holdings={
            "000002": Holding("000002", 4, 1_000.0),
            "000003": Holding("000003", 7, 1_000.0),
            "000004": Holding("000004", 9, 1_000.0),  # 브로커에만
        }
    )
    om, broker, _, book, _ = _oms(broker=broker, book=book)
    rep = om.reconcile()
    assert rep == ReconcileReport(
        only_book={"000001": 5},
        only_broker={"000004": 9},
        qty_mismatch={"000002": (3, 4)},
    )
    assert not rep.ok
    # 보고만 한다 — 장부·브로커 그대로
    assert book.position("000001").qty == 5
    assert "000004" not in book.positions()
    assert broker.holdings()["000002"].qty == 4


def test_reconcile_ok_when_equal():
    rep = _oms()[0].reconcile()
    assert rep.ok and rep == ReconcileReport({}, {}, {})


# ------------------------------------------------------------------ order_log


def test_order_log_jsonl(tmp_path):
    log = tmp_path / "sub" / "orders.jsonl"
    kill = KillSwitch()
    om, _, _, _, clock = _oms(order_log=log)
    om.buy(CODE, 1, 10_000, ref_price=10_000)
    om.sell(CODE, 1, 10_000)
    om2 = OrderManager(PaperBroker(), guard=_guard(clock), book=PositionBook(), kill=kill,
                       clock=clock, order_log=log)
    kill.force_stop()
    om2.buy(CODE, 1, 10_000, ref_price=10_000)

    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in rows] == ["submitted", "blocked", "blocked"]
    assert rows[0]["ts"] == "2026-09-16 09:00:00"
    assert rows[0]["ord_no"] == "P000001" and rows[0]["side"] == "buy"
    assert rows[1]["blocked_reason"] == "청산 수량이 보유 초과: 1 > 0"
    assert rows[2]["blocked_reason"] == "kill:manual_stop"


# ------------------------------------------------------------------ InstanceLock


def test_instance_lock_second_acquire_raises(tmp_path):
    path = tmp_path / "run" / "daemon.lock"
    first = InstanceLock(path)
    first.acquire()
    try:
        assert path.read_text(encoding="utf-8").strip() == str(os.getpid())
        with pytest.raises(AlreadyRunning, match="이미 실행 중"):
            InstanceLock(path).acquire()
    finally:
        first.release()
    # 풀리면 다시 잡힌다
    with InstanceLock(path) as again:
        assert again is not None
        with pytest.raises(AlreadyRunning):
            with InstanceLock(path):
                pass
    first.release()  # 두 번 풀어도 안전


# ------------------------------------------------------------------ review round 1


def test_sync_unmatched_fill_does_not_crash_and_rest_of_batch_applies(tmp_path):
    """브로커에만 있는 보유를 청산 → 장부가 적용 못 하는 fill. 배치 나머지는 반영돼야 한다."""
    log = tmp_path / "orders.jsonl"
    kill = KillSwitch(KillSwitchConfig(max_consecutive_losses=1))
    broker = PaperBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)})
    om, broker, _, book, _ = _oms(broker=broker, kill=kill, order_log=log)
    assert om.sell(CODE, 5, 9_000).status is OrderStatus.SUBMITTED
    assert om.buy("000660", 1, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    broker.on_quote(CODE, T0, bid=9_000, ask=9_010)
    broker.on_quote("000660", T0, bid=9_990, ask=10_000)

    fills = om.sync()

    assert [f.side for f in fills] == ["sell", "buy"]
    assert om.unmatched_fills == [fills[0]]
    assert book.position("000660").qty == 1
    assert kill.losses == 0 and kill.wins == 0 and not kill.killed
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    unmatched = [r for r in rows if r.get("event") == "unmatched_fill"]
    assert len(unmatched) == 1
    assert unmatched[0]["code"] == CODE and unmatched[0]["side"] == "sell"
    assert unmatched[0]["qty"] == 5


def test_pending_sell_reserves_holdings():
    broker = PaperBroker(holdings={CODE: Holding(CODE, 10, 10_000.0)})
    om, _, _, _, _ = _oms(broker=broker)
    assert om.sell(CODE, 10, 12_000).status is OrderStatus.SUBMITTED  # 시세 없음 → 대기
    mr = om.sell(CODE, 10, 12_000)
    assert mr.status is OrderStatus.BLOCKED
    assert mr.result.blocked_reason == "청산 수량이 보유 초과: 10 > 0"
    assert om.sell(CODE, 1, 12_000).result.blocked_reason == "청산 수량이 보유 초과: 1 > 0"


def _losing_split_position(om: OrderManager, broker: PaperBroker, minute: int) -> None:
    t = T0.replace(minute=minute)
    assert om.buy(CODE, 3, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    broker.on_quote(CODE, t, bid=9_990, ask=10_000)
    om.sync()
    # 3분할 손절. 마지막 조각은 소폭 이익이지만 포지션 합계는 손실.
    for i, px in enumerate((9_700, 9_750, 10_100)):
        assert om.sell(CODE, 1, px).status is OrderStatus.SUBMITTED
        broker.on_quote(CODE, t.replace(second=10 * (i + 1)), bid=px, ask=px + 10)
        assert [f.side for f in om.sync()] == ["sell"]


def test_split_exit_counts_as_one_trade_for_kill():
    kill = KillSwitch(KillSwitchConfig(max_consecutive_losses=2))
    om, broker, _, book, _ = _oms(kill=kill)

    _losing_split_position(om, broker, minute=0)
    assert book.position(CODE) is None
    assert kill.losses == 1 and kill.consecutive_losses == 1 and kill.wins == 0
    assert not kill.killed
    assert kill.realized_krw == pytest.approx(book.realized_krw)

    _losing_split_position(om, broker, minute=5)
    assert kill.consecutive_losses == 2
    assert kill.killed and kill.kill_reason == "consecutive_losses"
    assert kill.realized_krw == pytest.approx(book.realized_krw)


class _RaisingBroker(PaperBroker):
    dry_run = False

    def submit(self, intent: OrderIntent) -> OrderResult:
        raise RuntimeError("boom")

    def cancel(self, ord_no: str, intent: OrderIntent) -> OrderResult:
        raise TimeoutError("slow")


def test_broker_exceptions_become_unknown_and_logged(tmp_path):
    log = tmp_path / "orders.jsonl"
    broker = _RaisingBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)})
    om, _, guard, _, _ = _oms(broker=broker, order_log=log)

    b = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert b.status is OrderStatus.UNKNOWN  # 나갔는지 모른다 — 재시도 금지
    assert b.result.submitted and b.result.return_code is None
    assert b.result.return_msg == "RuntimeError: boom"
    assert guard.count_total == 1  # 나갔을 수도 있으니 보수적으로 센다

    s = om.sell(CODE, 1, 10_000)
    assert s.status is OrderStatus.UNKNOWN and s.result.return_msg == "RuntimeError: boom"
    assert guard.count_total == 1

    c = om.cancel("P000001", b.result.intent)
    assert c.status is OrderStatus.UNKNOWN and c.result.return_msg == "TimeoutError: slow"

    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in rows] == ["unknown", "unknown", "unknown"]


def test_sell_qty_below_one_blocked():
    broker = PaperBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)})
    om, broker, _, _, _ = _oms(broker=broker)
    for q in (0, -1):
        mr = om.sell(CODE, q, 10_000)
        assert mr.status is OrderStatus.BLOCKED
        assert mr.result.blocked_reason == f"청산 수량이 1주 미만: {q}"
    assert broker.open_orders() == []


class _DryAttrBroker(PaperBroker):
    dry_run = True


def test_oms_blocked_result_uses_broker_dry_run_attr():
    kill = KillSwitch()
    kill.force_stop()
    om, _, _, _, _ = _oms(broker=_DryAttrBroker(), kill=kill)
    assert om.buy(CODE, 1, 10_000, ref_price=10_000).result.dry_run is True
    assert om.sell(CODE, 1, 10_000).result.dry_run is True
    assert _oms(kill=kill)[0].buy(CODE, 1, 10_000, ref_price=10_000).result.dry_run is False


# ------------------------------------------------------------------ review round 2


class _OpenOrdersFailBroker(PaperBroker):
    def open_orders(self):
        raise ConnectionError("down")


def test_sell_survives_open_orders_failure(tmp_path):
    log = tmp_path / "orders.jsonl"
    broker = _OpenOrdersFailBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)})
    om, _, _, _, _ = _oms(broker=broker, order_log=log)
    mr = om.sell(CODE, 5, 10_000)
    assert mr.status is OrderStatus.SUBMITTED
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    failed = [r for r in rows if r.get("event") == "open_orders_failed"]
    assert len(failed) == 1
    assert failed[0]["code"] == CODE and failed[0]["error"] == "ConnectionError: down"
    assert rows[-1]["status"] == "submitted"


class _DryRaisingBroker(_RaisingBroker):
    dry_run = True


def test_exception_result_not_ok_even_for_dry_run_broker():
    broker = _DryRaisingBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)})
    om, _, _, _, _ = _oms(broker=broker)
    for mr in (
        om.buy(CODE, 1, 10_000, ref_price=10_000),
        om.sell(CODE, 1, 10_000),
        om.cancel("P1", OrderIntent(side="buy", code=CODE, qty=1, price=10_000)),
    ):
        assert mr.status is OrderStatus.UNKNOWN
        assert mr.result.dry_run is False and mr.result.ok is False


# ------------------------------------------------------------------ review round 3


class _HoldingsFailBroker(PaperBroker):
    def holdings(self):
        raise ConnectionError("down")


def test_sell_survives_holdings_failure(tmp_path):
    log = tmp_path / "orders.jsonl"
    broker = _HoldingsFailBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)})
    om, _, _, _, _ = _oms(broker=broker, order_log=log)
    mr = om.sell(CODE, 5, 10_000)
    assert mr.status is OrderStatus.SUBMITTED
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    failed = [r for r in rows if r.get("event") == "holdings_failed"]
    assert len(failed) == 1
    assert failed[0]["code"] == CODE and failed[0]["error"] == "ConnectionError: down"
    assert rows[-1]["status"] == "submitted"
    # 수량·가격 검사는 그대로 선다
    assert om.sell(CODE, 0, 10_000).result.blocked_reason == "청산 수량이 1주 미만: 0"
    assert om.sell(CODE, 1, 0).result.blocked_reason == "지정가가 0 이하: 0"


# ------------------------------------------------------------------ final review (v0.5.0)


class _TimeoutApi:
    """``KiwoomBroker`` 에 넣을 가짜 api — 주문 POST 가 ``TimeoutError`` 로 끝난다."""

    def __init__(self) -> None:
        from types import SimpleNamespace

        self.calls = 0

        def boom(**kw):
            self.calls += 1
            raise TimeoutError("read timed out")

        empty = lambda **kw: {}  # noqa: E731
        self.order = SimpleNamespace(buy_order=boom, sell_order=boom, cancel_order=boom)
        self.account = SimpleNamespace(
            evaluation_balance_detail=empty, unfilled_orders=empty, filled_orders=empty
        )


def test_kiwoom_timeout_buy_is_unknown_and_counted(tmp_path):
    from krx_quant_core.execution.kiwoom_broker import KiwoomBroker

    log = tmp_path / "orders.jsonl"
    api = _TimeoutApi()
    om, _, guard, _, _ = _oms(broker=KiwoomBroker(api, dry_run=False), order_log=log)
    mr = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert api.calls == 1  # 재시도 없음
    assert mr.status is OrderStatus.UNKNOWN
    assert mr.result.submitted and mr.result.return_code is None
    assert guard.count_total == 1  # 나갔을 수 있으니 센다
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["status"] == "unknown"


def test_rc_none_result_is_unknown_for_sell_and_rc0_still_submitted():
    class _NoRc(PaperBroker):
        def submit(self, intent):
            return OrderResult(intent=intent, dry_run=False, submitted=True, ord_no="9")

    broker = _NoRc(holdings={CODE: Holding(CODE, 5, 10_000.0)})
    om, _, guard, _, _ = _oms(broker=broker)
    assert om.sell(CODE, 1, 10_000).status is OrderStatus.UNKNOWN
    assert om.buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.UNKNOWN
    assert guard.count_total == 1
    assert om.own_orders == {"9"}
    assert _oms()[0].buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED


class _PollFailBroker(PaperBroker):
    def poll_fills(self):
        raise ConnectionError("down")


def test_sync_poll_fills_failure_is_logged_and_returns_empty(tmp_path):
    log = tmp_path / "orders.jsonl"
    om, _, _, _, _ = _oms(broker=_PollFailBroker(), order_log=log)
    assert om.sync() == []
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["event"] == "poll_fills_failed"
    assert rows[-1]["error"] == "ConnectionError: down"


class _ForeignBroker(PaperBroker):
    """같은 계좌의 다른 데몬 주문 체결을 섞어 내미는 브로커."""

    def __init__(self, extra: list[Fill], **kw) -> None:
        super().__init__(**kw)
        self.extra = extra

    def poll_fills(self):
        out = self.extra + super().poll_fills()
        self.extra = []
        return out


def test_sync_ignores_foreign_fill_and_applies_own(tmp_path):
    log = tmp_path / "orders.jsonl"
    foreign = Fill("0000777", "000660", "buy", 3, 50_000, T0)
    om, broker, _, book, _ = _oms(broker=_ForeignBroker([foreign]), order_log=log)
    mr = om.buy(CODE, 2, 10_000, ref_price=10_000)
    assert om.own_orders == {mr.result.ord_no}
    broker.on_quote(CODE, T0, bid=9_990, ask=10_000)

    fills = om.sync()

    assert [f.code for f in fills] == [CODE]
    assert book.position(CODE).qty == 2
    assert book.position("000660") is None
    assert om.foreign_fills == [foreign]
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    ff = [r for r in rows if r.get("event") == "foreign_fill"]
    assert len(ff) == 1 and ff[0]["ord_no"] == "0000777" and ff[0]["code"] == "000660"


def test_sync_matches_own_order_by_normalized_ord_no():
    class _Padded(_ForeignBroker):
        def submit(self, intent):
            return OrderResult(
                intent=intent, dry_run=False, submitted=True, ord_no="0000042", return_code=0
            )

    fill = Fill("42", CODE, "buy", 1, 10_000, T0)
    om, _, _, book, _ = _oms(broker=_Padded([fill]))
    om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert om.own_orders == {"42"}
    assert om.sync() == [fill]
    assert book.position(CODE).qty == 1 and om.foreign_fills == []


def test_own_orders_only_false_applies_every_fill():
    foreign = Fill("0000777", "000660", "buy", 3, 50_000, T0)
    clock = _Clock()
    om = OrderManager(
        _ForeignBroker([foreign]),
        guard=_guard(clock),
        book=PositionBook(),
        clock=clock,
        own_orders_only=False,
    )
    assert om.sync() == [foreign]
    assert om.book.position("000660").qty == 3 and om.foreign_fills == []


# ------------------------------------------------------------------ 소비 레포 규약 스위치


def test_preorder_holdings_check_blocks_held_code_and_fails_closed():
    broker = PaperBroker(holdings={CODE: Holding(CODE, 1, 10_000.0)})
    om, _, guard, _, _ = _oms(broker=broker)
    om._preorder_holdings_check = True  # 생성자 인자와 같다 — 아래에서 생성자로도 확인
    mr = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.BLOCKED
    assert CODE in guard.dynamic_buy_block
    assert guard.count_total == 0  # 막힌 주문은 세지 않는다

    clock = _Clock()
    om2 = OrderManager(
        _HoldingsFailBroker(), guard=_guard(clock), book=PositionBook(), clock=clock,
        preorder_holdings_check=True,
    )
    mr = om2.buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.BLOCKED
    assert (mr.result.blocked_reason or "").startswith("주문 직전 잔고조회 실패 → fail-closed")

    om3 = OrderManager(_HoldingsFailBroker(), guard=_guard(clock), book=PositionBook(), clock=clock)
    assert om3.buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED  # 기본값 불변


def test_guard_sells_applies_static_guard_and_counts():
    clock = _Clock()
    broker = PaperBroker(holdings={CODE: Holding(CODE, 10, 10_000.0)})
    guard = _guard(clock, blocklist=frozenset({CODE}))
    om = OrderManager(broker, guard=guard, book=PositionBook(), clock=clock, guard_sells=True)
    mr = om.sell(CODE, 1, 10_000)
    assert mr.status is OrderStatus.BLOCKED and "차단" in (mr.result.blocked_reason or "")

    guard2 = _guard(clock, max_orders_total=1)
    om2 = OrderManager(broker, guard=guard2, book=PositionBook(), clock=clock, guard_sells=True)
    assert om2.sell(CODE, 1, 10_000).status is OrderStatus.SUBMITTED
    assert guard2.count_total == 1
    assert om2.sell(CODE, 1, 10_000).status is OrderStatus.BLOCKED  # 횟수 상한이 청산에도 적용

    om3 = OrderManager(broker, guard=_guard(clock, blocklist=frozenset({CODE})),
                       book=PositionBook(), clock=clock)
    assert om3.sell(CODE, 1, 10_000).status is OrderStatus.SUBMITTED  # 기본값: 청산은 막지 않는다


def test_count_rejected_counts_before_post():
    clock = _Clock()
    guard = _guard(clock)
    om = OrderManager(_RejectBroker(), guard=guard, book=PositionBook(), clock=clock,
                      count_rejected=True)
    mr = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.REJECTED
    assert guard.count_total == 1  # scalp-it: POST 전에 센다
    om_r = OrderManager(_RaisingBroker(), guard=guard, book=PositionBook(), clock=clock,
                        count_rejected=True)
    assert om_r.buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.UNKNOWN
    assert guard.count_total == 2  # 이중 계수 없음


class _ZeroCostBook(PositionBook):
    """실현손익을 호출부가 정한 값으로 돌려주는 장부 — 승패 eps 경계만 보려고."""

    def __init__(self, realized: float) -> None:
        super().__init__()
        self._fixed = realized

    def apply(self, fill: Fill) -> float:
        super().apply(fill)
        return self._fixed if fill.side == "sell" else 0.0


class _FillBroker(PaperBroker):
    def __init__(self, fills: list[Fill]) -> None:
        super().__init__()
        self._pending = list(fills)

    def poll_fills(self) -> list[Fill]:
        out, self._pending = self._pending, []
        return out


@pytest.mark.parametrize("eps, killed", [(0.0, True), (1e-9, False)])
def test_loss_eps_decides_breakeven_at_boundary(eps, killed):
    """본전 청산(실현 −1e-12 원)이 eps=0 이면 손실, scalp-it eps=1e-9 면 승."""
    kill = KillSwitch(KillSwitchConfig(max_consecutive_losses=1))
    clock = _Clock()
    fills = [
        Fill(ord_no="1", code=CODE, side="buy", qty=1, price=10_000, ts=clock()),
        Fill(ord_no="2", code=CODE, side="sell", qty=1, price=10_000, ts=clock()),
    ]
    om = OrderManager(_FillBroker(fills), guard=_guard(clock), book=_ZeroCostBook(-1e-12),
                      kill=kill, clock=clock, own_orders_only=False, loss_eps=eps)
    om.sync()
    assert kill.killed is killed
