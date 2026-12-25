"""주문 경로에서 변이 테스트로 드러난 빈틈 — 아래가 깨져도 기존 테스트는 통과했다."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from krx_quant_core.costs.model import CostModelConfig, KoreanCostModel
from krx_quant_core.execution.book import PositionBook
from krx_quant_core.execution.events import Fill, Holding, OpenOrder, OrderStatus
from krx_quant_core.execution.guards import OrderGuard, OrderGuardConfig
from krx_quant_core.execution.kiwoom_broker import KiwoomBroker
from krx_quant_core.execution.oms import OrderManager
from krx_quant_core.execution.orders import OrderIntent
from krx_quant_core.execution.paper import PaperBroker

T0 = datetime(2026, 9, 16, 9, 0)


def test_partially_filled_resting_sell_reserves_only_the_remainder():
    """이미 체결된 수량까지 예약하면 손절 매도가 "보유 초과"로 막힌다."""
    book = PositionBook()
    book.apply(Fill("1", "005930", "buy", 20, 10_000, T0))
    book.apply(Fill("7", "005930", "sell", 7, 11_000, T0))
    broker = PaperBroker(holdings={"005930": Holding("005930", 13, 10_000.0)})
    broker.open_orders = lambda: [OpenOrder("7", "005930", "sell", 10, 3, 11_000)]
    om = OrderManager(broker, guard=OrderGuard(clock=lambda: T0), book=book, clock=lambda: T0)
    assert om.sell("005930", 10, 10_000).status is OrderStatus.SUBMITTED


def test_poll_fills_does_not_reemit_after_cumulative_quantity_dips():
    """누적 체결량이 한 번 줄었다 돌아와도(10→4→10) 같은 체결을 두 번 내지 않는다."""

    def row(q):
        return {"cntr": [{"ord_no": "1", "stk_cd": "A005930", "io_tp_nm": "+매수",
                          "cntr_qty": q, "cntr_pric": "70000"}]}  # fmt: skip

    pages = iter([row("10"), row("4"), row("10")])
    api = SimpleNamespace(account=SimpleNamespace(filled_orders=lambda **_: next(pages)))
    broker = KiwoomBroker(api, fills_verified=True)
    assert [[f.qty for f in broker.poll_fills()] for _ in range(3)] == [[10], [], []]


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_price_band_rejects_below_reference(side):
    guard = OrderGuard(OrderGuardConfig(price_band_pct=0.03), clock=lambda: T0)
    assert "밖" in (guard.reason(OrderIntent(side, "294570", 1, 9_500), 10_000) or "")
    assert guard.reason(OrderIntent(side, "294570", 1, 9_700), 10_000) is None


def test_holdings_block_matches_lowercase_code():
    guard = OrderGuard(OrderGuardConfig(), clock=lambda: T0)
    guard.block_buys({"0155E0"})
    assert "보유종목" in (guard.reason(OrderIntent("buy", "0155e0", 1, 1_000), 1_000) or "")


def test_per_code_count_resets_on_new_day():
    now = [T0]
    guard = OrderGuard(OrderGuardConfig(max_orders_per_code=1), clock=lambda: now[0])
    guard.record_order("294570")
    assert guard.count_reason("294570") is not None
    now[0] += timedelta(days=1)
    assert guard.count_reason("294570") is None


def test_paper_average_price_is_quantity_weighted():
    broker = PaperBroker()
    for qty, ask in ((1, 10_000), (3, 10_400)):
        broker.submit(OrderIntent("buy", "005930", qty, 11_000))
        broker.on_quote("005930", T0, bid=ask - 10, ask=ask)
    assert broker.holdings()["005930"] == Holding("005930", 4, 10_300.0)


def test_overnight_exit_is_taxed_at_the_sell_date():
    model = KoreanCostModel(
        CostModelConfig(
            kospi_tax_rate=None, kospi_slippage_pct=Decimal(0), commission_rate=Decimal(0)
        )
    )
    book = PositionBook(cost_model=model)
    book.apply(Fill("1", "005930", "buy", 10, 10_000, datetime(2025, 12, 30, 15, 0)))
    pnl = book.apply(Fill("2", "005930", "sell", 10, 10_000, datetime(2026, 1, 2, 9, 0)))
    assert pnl == pytest.approx(-200.0)  # 매도일 세율 0.20%, 진입일 세율이면 −150
