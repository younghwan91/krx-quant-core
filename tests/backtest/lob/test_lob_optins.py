"""backtest.lob 옵트인(이슈 #58 D1~D4) — 기본값은 이전 구현과 바이트 동일, 옵션을 켜면 고친 동작.

- D1 ``cross_section_ranks_v2(stable=)`` — 동점을 입력 순서로(정렬 구현 무관)
- D2 ``simulate_limit_orders(sweep_consumes=)`` — 도착 때 먹은 반대 잔량을 관통에서 다시 안 씀
- D3 ``SecondFeatureStream.update_array`` — 길이가 틀린 입력은 ``ValueError``(numba·폴백 둘 다)
- D4 ``ceiling_table(fill_detail=)`` — 창이 잘린 체결을 미체결과 갈라 센다

``_old_*`` 는 옵션을 넣기 전(main ``c4a0dbd``) 코드를 얼린 대조본이다.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from krx_quant_core.backtest import lob
from krx_quant_core.backtest.lob import (
    INPUT_COLUMNS,
    QUEUE_MODELS,
    STATUS_FILLED,
    STATUS_PARTIAL,
    SecondFeatureStream,
    cross_section_ranks_v2,
    simulate_limit_orders,
)
from krx_quant_core.backtest.lob import ceiling as CE
from krx_quant_core.backtest.lob.queue import (
    _M_LOG,
    _M_POW,
    _M_RA,
    _M_THROUGH,
    _M_TOUCH,
    STATUS_CANCELED,
    _qfunc,
    _qty_at,
    _trade_vol,
    _vec,
)

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from test_lob_ceiling_golden import synthetic_path  # noqa: E402
from test_lob_queue import _book, _random_market, _trades  # noqa: E402

# ---- D1 cross_section_ranks_v2(stable=) -----------------------------------------------------


def _old_ranks(cumval, last, prevclose):
    cum = np.asarray(cumval, dtype=np.float64)
    lst = np.asarray(last, dtype=np.float64)
    pc = np.asarray(prevclose, dtype=np.float64)
    rank = (-cum).argsort(axis=0).argsort(axis=0) + 1
    pc = pc.reshape((-1,) + (1,) * (cum.ndim - 1))
    with np.errstate(divide="ignore", invalid="ignore"):
        dayret = (lst / pc - 1) * 100
    dayret_rank = (-np.nan_to_num(dayret, nan=-1e9)).argsort(axis=0).argsort(axis=0) + 1
    return rank.astype(float), dayret_rank.astype(float)


def _tie_heavy(seed, n_codes=40, n_sec=50):
    rng = np.random.default_rng(seed)
    cum = rng.choice([0.0, 0.0, 0.0, 1e6, 2e6, 5e6], (n_codes, n_sec))
    last = rng.choice([np.nan, 1000.0, 1010.0, 990.0], (n_codes, n_sec))
    pc = rng.choice([np.nan, 1000.0], n_codes)
    return cum, last, pc


def _py_stable_rank(key_col):
    """파이썬 ``sorted`` (언제나 안정) 기준 순위 — 큰 값이 1위, 동점은 앞 인덱스가 위."""
    order = sorted(range(len(key_col)), key=lambda i: -key_col[i])
    r = np.empty(len(key_col))
    for pos, i in enumerate(order):
        r[i] = pos + 1
    return r


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_ranks_default_matches_previous_implementation(seed):
    cum, last, pc = _tie_heavy(seed)
    for args in ((cum, last, pc), (cum[:, 7], last[:, 7], pc)):
        new = cross_section_ranks_v2(*args)
        old = _old_ranks(*args)
        for a, b in zip(new, old, strict=True):
            assert a.dtype == b.dtype and np.array_equal(a, b)
        explicit = cross_section_ranks_v2(*args, stable=False)
        for a, b in zip(explicit, old, strict=True):
            assert np.array_equal(a, b)


def test_ranks_stable_breaks_ties_by_input_order_literal():
    cum = np.array([0.0, 5.0, 0.0, 5.0, 0.0, 7.0])
    last = np.array([1000.0, 1000.0, np.nan, 1100.0, 1000.0, np.nan])
    pc = np.array([1000.0, 1000.0, 1000.0, 1000.0, np.nan, 1000.0])
    cr, dr = cross_section_ranks_v2(cum, last, pc, stable=True)
    assert cr.tolist() == [4.0, 2.0, 5.0, 3.0, 6.0, 1.0]
    # dayret: 0, 0, nan, +10, nan, nan → +10 이 1위, 0 둘(0·1번), nan(−1e9) 셋(2·4·5번)
    assert dr.tolist() == [2.0, 3.0, 4.0, 1.0, 5.0, 6.0]


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
def test_ranks_stable_matches_python_sorted_on_ties(seed):
    """안정 정렬의 정의(동점은 입력 순서)를 파이썬 ``sorted`` 로 확인 — numpy 버전과 무관한 기준."""
    cum, last, pc = _tie_heavy(seed)
    cr, dr = cross_section_ranks_v2(cum, last, pc, stable=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        dayret = np.nan_to_num((last / pc[:, None] - 1) * 100, nan=-1e9)
    for j in range(cum.shape[1]):
        assert np.array_equal(cr[:, j], _py_stable_rank(cum[:, j].tolist()))
        assert np.array_equal(dr[:, j], _py_stable_rank(dayret[:, j].tolist()))


def test_ranks_stable_equals_default_without_ties():
    rng = np.random.default_rng(5)
    cum = rng.permutation(50).astype(float)[:, None] * np.ones((1, 3))
    last = 1000.0 + rng.permutation(50).astype(float)
    pc = np.full(50, 1000.0)
    a = cross_section_ranks_v2(cum, np.tile(last[:, None], (1, 3)), pc)
    b = cross_section_ranks_v2(cum, np.tile(last[:, None], (1, 3)), pc, stable=True)
    for x, y in zip(a, b, strict=True):
        assert np.array_equal(x, y)


# ---- D2 simulate_limit_orders(sweep_consumes=) ---------------------------------------------


def _old_simulate_limit(
    side: NDArray[np.int8],
    price: NDArray[np.float64],
    qty: NDArray[np.float64],
    place: NDArray[np.int64],
    latency: NDArray[np.int64],
    max_wait: int,
    model: int,
    power: float,
    bid_px: NDArray[np.float64],
    bid_qty: NDArray[np.float64],
    ask_px: NDArray[np.float64],
    ask_qty: NDArray[np.float64],
    ptr: NDArray[np.int64],
    tpx: NDArray[np.float64],
    buy_vol: NDArray[np.float64],
    sell_vol: NDArray[np.float64],
    lo: NDArray[np.float64],
    hi: NDArray[np.float64],
) -> tuple[
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.int64],
    NDArray[np.int64],
    NDArray[np.int8],
]:
    """main ``c4a0dbd`` ``_simulate_limit`` 그대로(``@njit`` 만 뺐다)."""
    m = side.shape[0]
    n = bid_px.shape[0]
    levels = bid_px.shape[1]
    filled_o = np.zeros(m)
    avg_o = np.full(m, np.nan)
    taker_o = np.zeros(m)
    first_o = np.full(m, -1, np.int64)
    done_o = np.full(m, -1, np.int64)
    status_o = np.zeros(m, np.int8)
    for i in range(m):
        e = place[i] + latency[i]
        if e < 0 or e >= n:
            continue
        buy = side[i] > 0
        P = price[i]
        Q = qty[i]
        if buy:
            opx, oqty, mpx, mqty = ask_px, ask_qty, bid_px, bid_qty
        else:
            opx, oqty, mpx, mqty = bid_px, bid_qty, ask_px, ask_qty
        if not (mpx[e, 0] == mpx[e, 0] and opx[e, 0] == opx[e, 0]):
            continue
        filled = 0.0
        notional = 0.0
        first = -1
        # 도착: 반대 호가 스윕(테이커)
        for k in range(levels):
            p = opx[e, k]
            if p != p:
                continue
            if (buy and p <= P) or ((not buy) and p >= P):
                take = min(Q - filled, oqty[e, k])
                if take > 0:
                    filled += take
                    notional += take * p
        taker = filled
        if filled > 0:
            first = e
        done = -1
        if filled >= Q:
            done = e
        else:
            prev = _qty_at(mpx[e], mqty[e], P)
            best = mpx[e, 0]
            improves = (buy and P > best) or ((not buy) and P < best)
            if taker > 0 or improves:
                prev = 0.0
            if model == _M_TOUCH:
                front = 0.0
                known = True
            elif model == _M_THROUGH:
                front = np.inf
                known = True
            elif prev == prev:
                front = prev
                known = True
            else:
                front = np.inf
                known = False
            end = min(e + max_wait, n - 1)
            for s in range(e + 1, end + 1):
                rem = Q - filled
                # 1) 관통
                if buy:
                    through = (lo[s] == lo[s] and lo[s] < P) or (
                        opx[s, 0] == opx[s, 0] and opx[s, 0] <= P
                    )
                else:
                    through = (hi[s] == hi[s] and hi[s] > P) or (
                        opx[s, 0] == opx[s, 0] and opx[s, 0] >= P
                    )
                if through:
                    filled += rem
                    notional += rem * P
                    if first < 0:
                        first = s
                    done = s
                    break
                # 2) 내 가격 체결(매수 주문은 매도 주도 체결이 대기열을 줄인다)
                tv = _trade_vol(ptr, tpx, sell_vol if buy else buy_vol, s, P)
                if tv > 0 and model != _M_THROUGH and known:
                    if model == _M_TOUCH:
                        ex = min(rem, tv)
                    else:
                        front -= tv
                        ex = 0.0
                        if front < 0:
                            ex = min(rem, -front)
                            front = 0.0
                    if ex > 0:
                        filled += ex
                        notional += ex * P
                        if first < 0:
                            first = s
                        if filled >= Q:
                            done = s
                            break
                # 3) 스냅샷 잔량 변화
                new = _qty_at(mpx[s], mqty[s], P)
                if new != new:
                    b = mpx[s, 0]
                    if b == b and ((buy and P > b) or ((not buy) and P < b)):
                        new = 0.0
                if model == _M_RA or model == _M_POW or model == _M_LOG:
                    if new == new:
                        if not known:
                            front = new
                            known = True
                        elif model == _M_RA or prev != prev:
                            front = min(front, new)
                        else:
                            chg = prev - new - tv
                            if chg < 0:
                                front = min(front, new)
                            else:
                                # 체결로 줄기 전 앞 잔량은 front + tv 였다 — 그만큼은 뒤가 아니다.
                                back = prev - tv - front
                                if back < 0:
                                    back = 0.0
                                fb = _qfunc(back, model, power)
                                ff = _qfunc(front, model, power)
                                pr = fb / (fb + ff) if fb + ff > 0 else 1.0
                                if not math.isfinite(pr):
                                    pr = 1.0
                                est = front - (1.0 - pr) * chg + min(back - pr * chg, 0.0)
                                if est < 0:
                                    est = 0.0
                                front = min(est, new)
                prev = new
            if done < 0:
                done = end
        filled_o[i] = filled
        taker_o[i] = taker
        first_o[i] = first
        done_o[i] = done
        if filled > 0:
            avg_o[i] = notional / filled
        if filled >= Q:
            status_o[i] = STATUS_FILLED
        elif filled > 0:
            status_o[i] = STATUS_PARTIAL
        else:
            status_o[i] = STATUS_CANCELED
    return filled_o, avg_o, taker_o, first_o, done_o, status_o


def _old_simulate(side, price, qty, place_sec, book, trades, *, max_wait, latency=1,
                  queue_model="risk_averse", power=2.0):
    sides = np.atleast_1d(np.asarray(side))
    prices = np.atleast_1d(np.asarray(price))
    places = np.atleast_1d(np.asarray(place_sec))
    m = max(sides.shape[0], prices.shape[0], places.shape[0], np.atleast_1d(qty).shape[0])
    return _old_simulate_limit(
        _vec(side, m, np.int8, "side"), _vec(price, m, np.float64, "price"),
        _vec(qty, m, np.float64, "qty"), _vec(place_sec, m, np.int64, "place_sec"),
        _vec(latency, m, np.int64, "latency"), int(max_wait), QUEUE_MODELS.index(queue_model),
        float(power), book.bid_px, book.bid_qty, book.ask_px, book.ask_qty, trades.ptr,
        trades.price, trades.buy_vol, trades.sell_vol, trades.lo, trades.hi,
    )


_FIELDS = ("filled_qty", "avg_price", "taker_qty", "first_fill_sec", "done_sec", "status")


def _orders(seed, book_bid1, rng, m=200):
    """수동·공격(반대 호가를 치는) 지정가가 섞인 주문 묶음."""
    place = rng.integers(0, 380, m)
    side = rng.choice([-1, 1], m)
    offs = rng.integers(-2, 4, m)  # 매수 bid1+1 이상·매도 bid1 이하면 도착 때 쓸 수 있다
    price = np.where(side > 0, book_bid1[place] + offs, book_bid1[place] + 1 - offs)
    qty = rng.integers(1, 900, m).astype(float)
    lat = rng.integers(0, 3, m)
    return side, price, qty, place, lat


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("model", QUEUE_MODELS)
def test_queue_default_matches_previous_kernel(seed, model):
    book, tr, bid1, rng = _random_market(seed)
    side, price, qty, place, lat = _orders(seed, bid1, rng)
    kw = {"max_wait": 30, "latency": lat, "queue_model": model, "power": 1.5}
    old = _old_simulate(side, price, qty, place, book, tr, **kw)
    default = simulate_limit_orders(side, price, qty, place, book, tr, **kw)
    off = simulate_limit_orders(side, price, qty, place, book, tr, sweep_consumes=False, **kw)
    for res in (default, off):
        for f, o in zip(_FIELDS, old, strict=True):
            got = getattr(res, f)
            assert got.dtype == o.dtype and np.array_equal(got, o, equal_nan=True), f
    assert (old[2] > 0).any()  # 도착 스윕이 실제로 있는 장면이다


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("model", QUEUE_MODELS)
def test_sweep_consumes_only_touches_orders_that_swept(seed, model):
    book, tr, bid1, rng = _random_market(seed)
    side, price, qty, place, lat = _orders(seed, bid1, rng)
    kw = {"max_wait": 30, "latency": lat, "queue_model": model, "power": 1.5}
    a = simulate_limit_orders(side, price, qty, place, book, tr, **kw)
    b = simulate_limit_orders(side, price, qty, place, book, tr, sweep_consumes=True, **kw)
    swept = a.taker_qty > 0
    assert np.array_equal(a.taker_qty, b.taker_qty)
    for f in _FIELDS:
        assert np.array_equal(getattr(a, f)[~swept], getattr(b, f)[~swept], equal_nan=True), f
    # 다시 쓰던 유동성을 빼면 체결은 늘지 않는다(무작위 장면은 잔량을 초마다 새로 뽑아 대개 '새
    # 유동성'이 보이므로 줄어드는 폭은 작다 — 엄격한 감소는 손으로 만든 장면 테스트가 본다).
    assert (b.filled_qty <= a.filled_qty + 1e-9).all()
    assert swept.any()


def test_sweep_consumes_does_not_refill_from_eaten_liquidity():
    # 매수 1,002 × 10: 도착(1초) 매도 1,001×3·1,002×4 를 쳐 7주. 스냅샷은 그대로(가정 7) — 기본은
    # 2초에 같은 잔량으로 남은 3주를 관통 체결, 옵션은 새 유동성이 없으니 대기.
    n = 10
    book = _book(n, ask=(1001.0, 1002.0), aq=(3.0, 4.0))
    kw = {"side": 1, "price": 1002.0, "qty": 10.0, "place_sec": 0, "max_wait": 8,
          "queue_model": "risk_averse"}
    base = simulate_limit_orders(book=book, trades=_trades(n, []), **kw)
    assert base.status[0] == STATUS_FILLED and base.done_sec[0] == 2
    r = simulate_limit_orders(book=book, trades=_trades(n, []), sweep_consumes=True, **kw)
    assert r.taker_qty[0] == 7.0 and r.filled_qty[0] == 7.0
    assert r.status[0] == STATUS_PARTIAL and r.done_sec[0] == 9
    assert r.avg_price[0] == pytest.approx((3 * 1001 + 4 * 1002) / 7)


def test_sweep_consumes_fills_on_new_liquidity_or_trade_through():
    n = 10
    # 4초에 1,002 잔량이 4 → 6 (먹은 4 보다 많다) → 관통, 남은 3주 내 가격에.
    book = _book(n, ask=(1001.0, 1002.0), aq=(3.0, 4.0))
    book.ask_qty[4:, 1] = 6.0
    kw = {"side": 1, "price": 1002.0, "qty": 10.0, "place_sec": 0, "max_wait": 8,
          "sweep_consumes": True}
    r = simulate_limit_orders(book=book, trades=_trades(n, []), **kw)
    assert r.status[0] == STATUS_FILLED and r.done_sec[0] == 4
    assert r.avg_price[0] == pytest.approx((3 * 1001 + 4 * 1002 + 3 * 1002) / 10)
    # 반대 호가에 내 가격보다 좋은 새 단계(1,000)가 생겨도 관통.
    book2 = _book(n, ask=(1001.0, 1002.0), aq=(3.0, 4.0))
    book2.ask_px[5:, :] = (1000.0, 1001.0)
    r = simulate_limit_orders(book=book2, trades=_trades(n, []), **kw)
    assert r.status[0] == STATUS_FILLED and r.done_sec[0] == 5
    # 체결가가 내 가격 아래(1,001 < 1,002)면 기본과 같이 관통.
    r = simulate_limit_orders(book=_book(n, ask=(1001.0, 1002.0), aq=(3.0, 4.0)),
                              trades=_trades(n, [(3, 1001.0, 0, 1)]), **kw)
    assert r.status[0] == STATUS_FILLED and r.done_sec[0] == 3


def test_sweep_consumes_sell_side_symmetric():
    # 매도 999 × 10: 도착 매수 1,000×3·999×4 를 쳐 7주 → 옵션이면 남은 3주는 새 유동성 전까지 대기.
    n = 10
    book = _book(n, bid=(1000.0, 999.0), bq=(3.0, 4.0), ask=(1001.0, 1002.0))
    kw = {"side": -1, "price": 999.0, "qty": 10.0, "place_sec": 0, "max_wait": 8}
    base = simulate_limit_orders(book=book, trades=_trades(n, []), **kw)
    assert base.status[0] == STATUS_FILLED and base.done_sec[0] == 2
    r = simulate_limit_orders(book=book, trades=_trades(n, []), sweep_consumes=True, **kw)
    assert r.filled_qty[0] == 7.0 and r.status[0] == STATUS_PARTIAL
    r = simulate_limit_orders(book=book, trades=_trades(n, [(6, 1000.0, 2, 0)]),
                              sweep_consumes=True, **kw)
    assert r.status[0] == STATUS_FILLED and r.done_sec[0] == 6


_PARITY = r"""
import sys
import numpy as np
sys.path.insert(0, sys.argv[2])
from krx_quant_core.backtest.lob import HAVE_NUMBA, QUEUE_MODELS, simulate_limit_orders
from test_lob_optins import _orders, _random_market
book, tr, bid1, rng = _random_market(4)
side, price, qty, place, lat = _orders(4, bid1, rng, m=300)
out = {}
for md in QUEUE_MODELS:
    for sc in (False, True):
        q = simulate_limit_orders(side, price, qty, place, book, tr, max_wait=30, latency=lat,
                                  queue_model=md, power=1.5, sweep_consumes=sc)
        for f in ("filled_qty", "avg_price", "taker_qty", "first_fill_sec", "done_sec", "status"):
            out[f"{md}_{sc}_{f}"] = getattr(q, f)
np.savez(sys.argv[1], have=HAVE_NUMBA, **out)
"""


def _run_sub(script, out, disable):
    env = {k: v for k, v in os.environ.items() if k != "KRX_QUANT_CORE_DISABLE_NUMBA"}
    if disable:
        env["KRX_QUANT_CORE_DISABLE_NUMBA"] = "1"
    subprocess.run([sys.executable, "-c", script, str(out), str(HERE)], check=True, env=env)
    with np.load(out) as z:
        return {k: z[k] for k in z.files}


@pytest.mark.skipif(not lob.HAVE_NUMBA, reason="numba not installed ([fast] extra)")
def test_sweep_consumes_numba_and_fallback_identical(tmp_path):
    fast = _run_sub(_PARITY, tmp_path / "fast.npz", False)
    slow = _run_sub(_PARITY, tmp_path / "slow.npz", True)
    assert bool(fast["have"]) and not bool(slow["have"])
    for k in fast:
        if k != "have":
            np.testing.assert_array_equal(fast[k], slow[k], err_msg=k)


# ---- D3 SecondFeatureStream.update_array 길이 검사 ------------------------------------------


def _row(rng):
    bid = 10_000.0
    return np.array([rng.integers(0, 5e6), rng.integers(0, 5e6), rng.integers(0, 20), bid,
                     bid + 10, rng.uniform(50, 150), rng.integers(1, 1e4), rng.integers(1, 1e4),
                     rng.integers(1, 3e4), rng.integers(1, 3e4)], dtype=np.float64)


@pytest.mark.parametrize("bad", [9, 11, 0])
def test_update_array_rejects_wrong_length(bad):
    s = SecondFeatureStream()
    with pytest.raises(ValueError, match="shape"):
        s.update_array(np.ones(bad))
    with pytest.raises(ValueError, match="shape"):
        s.update_array(np.ones((1, len(INPUT_COLUMNS))))


def test_update_array_rejection_leaves_state_untouched():
    rng = np.random.default_rng(0)
    rows = [_row(rng) for _ in range(40)]
    a, b = SecondFeatureStream(), SecondFeatureStream()
    out_a, out_b = [], []
    for i, x in enumerate(rows):
        out_a.append(a.update_array(x).copy())
        if i == 20:
            with pytest.raises(ValueError):
                b.update_array(x[:9])
        out_b.append(b.update_array(x).copy())
    np.testing.assert_array_equal(np.array(out_a), np.array(out_b))
    # 배치 커널과도 같다(유효 입력 결과는 그대로)
    np.testing.assert_array_equal(np.array(out_a), lob.compute_features(np.array(rows)))


_D3 = r"""
import sys
import numpy as np
from krx_quant_core.backtest.lob import HAVE_NUMBA, SecondFeatureStream
ok = []
for n in (9, 11, 3):
    try:
        SecondFeatureStream().update_array(np.ones(n))
        ok.append(0)
    except ValueError:
        ok.append(1)
np.savez(sys.argv[1], have=HAVE_NUMBA, ok=np.array(ok))
"""


@pytest.mark.parametrize("disable", [False, True])
def test_update_array_wrong_length_raises_on_numba_and_fallback(tmp_path, disable):
    if not disable and not lob.HAVE_NUMBA:
        pytest.skip("numba not installed ([fast] extra)")
    r = _run_sub(_D3, tmp_path / "d3.npz", disable)
    assert bool(r["have"]) is (not disable)
    assert r["ok"].tolist() == [1, 1, 1]


# ---- D4 ceiling_table(fill_detail=) ---------------------------------------------------------


@pytest.mark.parametrize("hs", [(10, 60), (300, 1800)])
def test_ceiling_table_default_unchanged_by_fill_detail(hs):
    paths = [synthetic_path(s) for s in (1, 2, 3)]
    kw = {"cost": 0.0023, "horizons": hs, "lo": 100, "hi": 2800}
    base = CE.ceiling_table(paths, **kw)
    assert list(base.columns) == ["horizon", "kind", "n", "median_bp", "mean_bp", "p90_bp",
                                  "frac_pos", "fill_rate"]
    pd.testing.assert_frame_equal(base, CE.ceiling_table(paths, fill_detail=False, **kw),
                                  check_exact=True)
    det = CE.ceiling_table(paths, fill_detail=True, **kw)
    pd.testing.assert_frame_equal(det[base.columns], base, check_exact=True)
    assert det.loc[det.kind != "maker_pessimistic", "through_fill_rate"].isna().all()


def _expected_fill(paths, h, lo, hi, cost):
    fills, truncs, finite, tot = 0, 0, 0, 0
    for bid, ask in paths:
        n = len(bid)
        tk, mk = CE.oracle_long(bid, ask, h, cost=cost)
        ok = np.isfinite(tk[lo:hi]) & np.isfinite(mk[lo:hi])
        e = CE.through_fill_second(bid, 10)
        mp = CE.maker_pessimistic(bid, e, CE.window_max(ask, h), cost=cost)
        for t in np.arange(lo, hi)[ok]:
            tot += 1
            if e[t] >= 0:
                fills += 1
                if e[t] + 1 > n - h:
                    truncs += 1
            finite += bool(np.isfinite(mp[t]))
    return fills, truncs, finite, tot


def test_ceiling_fill_detail_separates_truncation_from_no_fill():
    paths = [synthetic_path(s) for s in (1, 2)]
    h, lo, hi, cost = 1800, 100, 2900, 0.0023
    t = CE.ceiling_table(paths, cost=cost, horizons=(h,), lo=lo, hi=hi, fill_detail=True)
    row = t[t.kind == "maker_pessimistic"].iloc[0]
    fills, truncs, finite, tot = _expected_fill(paths, h, lo, hi, cost)
    assert row.n_filled == fills and row.n_truncated == truncs
    assert row.through_fill_rate == fills / tot
    assert row.fill_rate == finite / tot
    # 긴 지평이라 창이 잘린 체결이 많다 — 기존 fill_rate 는 그만큼 낮다.
    assert truncs > 0 and row.through_fill_rate > row.fill_rate
    # 지평과 무관한 관통 체결률: 다른 지평에서도 같다.
    t2 = CE.ceiling_table(paths, cost=cost, horizons=(10, h), lo=lo, hi=hi, fill_detail=True)
    mp2 = t2[t2.kind == "maker_pessimistic"].set_index("horizon")
    assert mp2.loc[10, "through_fill_rate"] == mp2.loc[h, "through_fill_rate"]
    assert mp2.loc[10, "n_truncated"] < mp2.loc[h, "n_truncated"]


def test_ceiling_fill_detail_empty_paths():
    t = CE.ceiling_table([], cost=0.0023, horizons=(10,), fill_detail=True)
    row = t[t.kind == "maker_pessimistic"].iloc[0]
    assert row.through_fill_rate == 0.0 and row.n_filled == 0 and row.n_truncated == 0
