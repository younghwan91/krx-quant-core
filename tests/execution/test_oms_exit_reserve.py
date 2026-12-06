"""공유 계좌에서 다른 데몬의 매도 잔량이 내 청산을 막는 문제와 옵트인 (AUDIT_MASTER H5).

기본값은 계좌의 모든 매도 잔량을 예약으로 빼서(기존 동작) 다른 데몬의 매도가 걸려 있으면
장부 포지션 청산이 "보유 초과"로 막힌다. ``exit_reserve_own_only=True`` 면 보유를 장부로 셀 때
걸린 매도도 ``own_orders`` 의 것만 뺀다. 보유를 브로커로 셀 때는 계좌 전체 그대로다.
"""

from __future__ import annotations

from datetime import datetime

from krx_quant_core.execution.book import PositionBook
from krx_quant_core.execution.events import Holding, OpenOrder, OrderStatus
from krx_quant_core.execution.guards import OrderGuard, OrderGuardConfig
from krx_quant_core.execution.oms import ManagedResult, OrderManager
from krx_quant_core.execution.paper import PaperBroker

CODE = "005930"
T0 = datetime(2026, 9, 16, 9, 0, 0)


def _clock() -> datetime:
    return T0


class _SharedAccountBroker(PaperBroker):
    """같은 계좌의 다른 데몬 매도 10주가 미체결로 걸려 있는 브로커."""

    def open_orders(self) -> list[OpenOrder]:
        foreign = OpenOrder(
            ord_no="0000777", code=CODE, side="sell", qty=10, remaining=10, price=11_000
        )
        return [*super().open_orders(), foreign]


def _om(broker: PaperBroker, **kw: bool) -> OrderManager:
    guard = OrderGuard(OrderGuardConfig(max_qty=10, price_band_pct=0.03), clock=_clock)
    return OrderManager(broker, guard=guard, book=PositionBook(), clock=_clock, **kw)


def _hold_five(om: OrderManager, broker: PaperBroker) -> None:
    assert om.buy(CODE, 5, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    broker.on_quote(CODE, T0, bid=9_990, ask=10_000)
    om.sync()
    assert om.book.position(CODE).qty == 5


def _blocked(mr: ManagedResult) -> str:
    assert mr.status is OrderStatus.BLOCKED
    return mr.result.blocked_reason


def test_default_counts_every_resting_sell_on_the_account():
    broker = _SharedAccountBroker()
    om = _om(broker)
    _hold_five(om, broker)
    assert _blocked(om.sell(CODE, 5, 10_000)) == "청산 수량이 보유 초과: 5 > -5"


def test_opt_in_reserves_only_own_sells_when_held_comes_from_book():
    broker = _SharedAccountBroker()
    om = _om(broker, exit_reserve_own_only=True)
    _hold_five(om, broker)
    # 매수호가 9,990 위 지정가라 체결되지 않고 걸린다 — 내 매도 잔량 3 + 2.
    assert om.sell(CODE, 3, 10_100).status is OrderStatus.SUBMITTED
    assert om.sell(CODE, 2, 10_100).status is OrderStatus.SUBMITTED
    # 내 잔량 5 는 여전히 예약된다 — 같은 포지션을 두 번 청산하지 않는다.
    assert _blocked(om.sell(CODE, 1, 10_100)) == "청산 수량이 보유 초과: 1 > 0"


def test_opt_in_keeps_account_wide_reserve_when_held_comes_from_broker():
    broker = _SharedAccountBroker(holdings={CODE: Holding(CODE, 10, 10_000.0)})
    om = _om(broker, exit_reserve_own_only=True)  # 장부가 비어 보유는 브로커 10주
    assert _blocked(om.sell(CODE, 1, 10_000)) == "청산 수량이 보유 초과: 1 > 0"
