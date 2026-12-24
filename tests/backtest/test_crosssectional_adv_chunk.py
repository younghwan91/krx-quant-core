"""``_trailing_adv`` 행 단위 분할이 통째 nanmean 과 비트 동일한지 (AUDIT_MASTER H3).

분할은 메모리(전 종목 패널에서 ≈1.5GB 일시 복사)만 줄여야 한다 — swing-it 발표 수치가 걸린 경로라
값이 한 비트라도 달라지면 안 된다.
"""

from __future__ import annotations

import warnings

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from krx_quant_core.backtest import crosssectional as cs


def _reference(V: np.ndarray, nD: int, w: int, like: np.ndarray) -> np.ndarray:
    """분할 전 구현 그대로."""
    adv = np.full_like(like, np.nan)
    if w > 0 and nD > w:
        adv[:, w:nD] = np.nanmean(sliding_window_view(V[:, : nD - 1], w, axis=1), axis=2)
    return adv


def _panel(n: int, nD: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    V = rng.lognormal(mean=20.0, sigma=1.5, size=(n, nD))
    V[rng.random(V.shape) < 0.15] = np.nan
    V[3, :] = np.nan  # 전부 결측인 종목 — 창마다 nan
    return V


def _both(V: np.ndarray, nD: int, w: int) -> tuple[np.ndarray, np.ndarray]:
    like = np.empty_like(V)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # 전부 nan 창의 "Mean of empty slice"
        return cs._trailing_adv(V, nD, w, like), _reference(V, nD, w, like)


def test_chunked_equals_unchunked_across_chunk_boundaries():
    n = cs._ADV_ROW_CHUNK * 2 + 37  # 마지막 조각이 덜 찬 경우까지
    V = _panel(n, 90, seed=11)
    got, ref = _both(V, 90, 20)
    assert got.shape == ref.shape
    assert np.array_equal(got, ref, equal_nan=True)
    assert np.isnan(got[:, :20]).all()


def test_chunked_equals_unchunked_small_and_degenerate_inputs():
    cases = [(1, 30, 5), (cs._ADV_ROW_CHUNK, 25, 24), (5, 10, 10), (5, 10, 0), (0, 10, 3)]
    for n, nD, w in cases:
        V = _panel(max(n, 4), nD, seed=n + nD + w)[:n]
        got, ref = _both(V, nD, w)
        assert np.array_equal(got, ref, equal_nan=True), (n, nD, w)


def test_single_column_equals_the_panel_column():
    for order in ("C", "F"):
        for w in (3, 20, 60):
            V = np.asarray(_panel(cs._ADV_ROW_CHUNK + 9, 70, seed=w), order=order)
            for like in (V, V.astype(np.float32)):
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    panel = cs._trailing_adv(V, 70, w, like)
                    for t in (0, w - 1, w, w + 1, 69):
                        got = cs._adv_column(V, t, w, like)
                        assert got.dtype == panel.dtype
                        np.testing.assert_array_equal(got, panel[:, t])
