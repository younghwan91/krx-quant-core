"""``staggered_tranche_backtest`` 가 미래 신호를 읽지 않는다 (AUDIT_MASTER H4).

``start_index < (n_tranches−1)·step`` 이면 ``book(t − k·step)`` 의 시점이
음수가 되고, numpy 음수 인덱스가 패널 끝(미래) 열을 읽었다.
루프의 마지막 리밸런스일 뒤 신호를 바꿔도 결과가 같아야 한다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from krx_quant_core.backtest import crosssectional as cs


def _inputs(seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    n, nD = 60, 120
    close = 10_000.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, (n, nD)), axis=1))
    tv = rng.uniform(100.0, 200.0, (n, nD))
    sig = rng.normal(size=(n, nD))
    return close, tv, sig


def test_tranches_before_panel_start_do_not_read_future_signal():
    close, tv, sig = _inputs(3)
    nD = close.shape[1]
    # 루프 t = 10, 30, 50, 70, 90 (range(10, nD - step - 1, step)). 90 뒤 신호만 바꾼다.
    # 고치기 전에는 t=10 의 k=1 트랜치가 book(-10) = 신호 열 110 을 읽었다.
    sig_future = sig.copy()
    sig_future[:, 100:] = np.random.default_rng(99).normal(size=(sig.shape[0], nD - 100))
    kw = {
        "horizon": 60,
        "step": 20,
        "top_n": 5,
        "adv_floor": 0.0,
        "adv_window": 5,
        "start_index": 10,
        "min_names": 5,
    }
    a, _ = cs.staggered_tranche_backtest(close, tv, sig, list(range(nD)), **kw)
    b, _ = cs.staggered_tranche_backtest(close, tv, sig_future, list(range(nD)), **kw)
    assert a["date"].tolist() == [10, 30, 50, 70, 90]
    pd.testing.assert_frame_equal(a, b)


def test_default_like_start_index_is_unchanged_by_guard():
    """``start_index ≥ (n_tranches−1)·step`` 면 음수 시점이 없다 — 가드는 아무것도 안 바꾼다."""
    close, tv, sig = _inputs(5)
    nD = close.shape[1]
    kw = {"horizon": 60, "step": 20, "top_n": 5, "adv_floor": 0.0, "adv_window": 5, "min_names": 5}
    per, _ = cs.staggered_tranche_backtest(close, tv, sig, list(range(nD)), start_index=40, **kw)
    assert per["date"].tolist() == [40, 60, 80]
    # 첫 행(t=40)의 트랜치 시점은 40·20·0 — 음수가 없어 가드가 끼어들 자리가 없다.
    assert np.isfinite(per["gross"]).all()
