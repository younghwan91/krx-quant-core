"""costs.model ``side`` 검증(이슈 #58 D13).

예전에는 ``side.upper() == "SELL"`` 이 아니면 전부 매수였다 — ``"S"`` 는 세금 0 의 매수가 됐다.
이제 앞뒤 공백·대소문자를 정규화한 뒤 BUY/SELL 이 아니면 ``ValueError`` 다. 유효 입력의 숫자는
이전 구현(``_old_*``, main ``c4a0dbd`` 식)과 같다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum

import pytest

from krx_quant_core.costs.model import KoreanCostModel, TradeCost
from krx_quant_core.market.ticks import round_to_tick

D = date(2026, 3, 2)


def _old_apply_slippage(model, price, side, market):
    slip = price * model._slippage_pct(market)
    raw = price - slip if side.upper() == "SELL" else price + slip
    return round_to_tick(raw)


def _old_tax(model, notional, side, market, trade_date):
    if side.upper() != "SELL":
        return Decimal("0")
    return notional * model._tax_rate(market, trade_date)


def _old_cost(model, price, qty, side, market, trade_date):
    fp = _old_apply_slippage(model, price, side, market)
    notional = fp * qty
    return TradeCost(fill_price=fp, commission=model.commission(notional),
                     tax=_old_tax(model, notional, side, market, trade_date))


class _Side(StrEnum):  # daytrade-it OrderSide 와 같은 꼴(값이 소문자)
    BUY = "buy"
    SELL = "sell"


@pytest.mark.parametrize("side", ["BUY", "SELL", "buy", "sell", "Sell", _Side.BUY, _Side.SELL])
@pytest.mark.parametrize("market", ["KOSPI", "KOSDAQ"])
@pytest.mark.parametrize("price", [Decimal("50000"), Decimal("1234"), Decimal("187300")])
def test_valid_sides_match_previous_implementation(side, market, price):
    m = KoreanCostModel()
    assert m.apply_slippage(price, side, market) == _old_apply_slippage(m, price, side, market)
    assert m.transaction_tax(price * 7, side, market, D) == _old_tax(m, price * 7, side, market, D)
    assert m.cost_of_trade(price, Decimal(7), side, market, D) == _old_cost(
        m, price, Decimal(7), side, market, D
    )


@pytest.mark.parametrize("side", [" SELL ", "sell\n", "\tSell"])
def test_whitespace_is_normalized_to_sell(side):
    m = KoreanCostModel()
    p, q = Decimal("50000"), Decimal(10)
    assert m.cost_of_trade(p, q, side, "KOSPI", D) == m.cost_of_trade(p, q, "SELL", "KOSPI", D)
    assert m.transaction_tax(p * q, side, "KOSPI", D) > 0


@pytest.mark.parametrize("side", ["S", "B", "2", "1", "", "SELLL", "매도", "short", None, 1])
def test_unknown_side_raises(side):
    m = KoreanCostModel()
    p = Decimal("50000")
    with pytest.raises(ValueError, match="side"):
        m.apply_slippage(p, side, "KOSPI")
    with pytest.raises(ValueError, match="side"):
        m.transaction_tax(p, side, "KOSPI", D)
    with pytest.raises(ValueError, match="side"):
        m.cost_of_trade(p, Decimal(1), side, "KOSPI", D)
