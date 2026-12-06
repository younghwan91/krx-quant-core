"""stats.ic 경계 — 입력 검증·빈 지평·회전율의 최소 구성·동점·빈 열 뒤 회복."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.stats import ic_decay, rolling_ic, signal_turnover

# ic_decay·rolling_ic 의 검증 예외 테스트는 rank_ic 에 닿기 전에 끝나 패널 내용이 상관없다.
_DUMMY = np.ones((3, 4))
_DATES = ["d0", "d1", "d2", "d3"]


@pytest.mark.parametrize("top_q", [0.0, -0.1, 1.5])
def test_turnover_rejects_top_q_outside_unit_interval(top_q):
    with pytest.raises(ValueError, match="top_q"):
        signal_turnover(_DUMMY, top_q=top_q)


@pytest.mark.parametrize("shape", [(5,), (2, 3, 4)])
def test_turnover_requires_2d_panel(shape):
    with pytest.raises(ValueError, match="2차원"):
        signal_turnover(np.ones(shape))


def test_turnover_dates_length_must_match_columns():
    with pytest.raises(ValueError, match="dates"):
        signal_turnover(_DUMMY, dates=["d0", "d1"])


def test_turnover_default_index_is_column_position():
    tov = signal_turnover(_DUMMY, top_q=1.0)
    assert tov.index.tolist() == [0, 1, 2, 3]
    assert math.isnan(tov.iloc[0])
    assert (tov.iloc[1:] == 0.0).all()  # 전 종목 = 같은 구성


def test_turnover_top_q_one_counts_dropouts_from_nan():
    S = np.array([[1.0, np.nan], [2.0, 2.0], [3.0, 3.0]])
    tov = signal_turnover(S, top_q=1.0)
    assert tov.iloc[1] == pytest.approx(1.0 - 2.0 / 3.0)


def test_turnover_tiny_top_q_keeps_at_least_one_and_breaks_ties_by_row():
    # floor(0.01 * 4) = 0 → 최소 1 종목. 동점(3,3)은 행 순서로 앞 행을 고른다.
    S = np.array([[3.0, 1.0], [3.0, 3.0], [1.0, 3.0], [1.0, 1.0]])
    tov = signal_turnover(S, top_q=0.01)
    # 열0 상위 = {행0}, 열1 상위 = {행1} → 완전 교체
    assert tov.iloc[1] == 1.0


def test_turnover_recovers_after_an_all_nan_column():
    S = np.array([[2.0, np.nan, 2.0], [1.0, np.nan, 1.0]])
    tov = signal_turnover(S, top_q=0.5, dates=["a", "b", "c"])
    assert tov.index.tolist() == ["a", "b", "c"]
    assert tov.isna().all()  # 첫 열·빈 열·빈 열 다음 열 모두 비교 대상이 없다


def test_ic_decay_empty_horizons_gives_empty_frame_with_columns():
    out = ic_decay(_DUMMY, _DUMMY, _DATES, horizons=())
    assert isinstance(out, pd.DataFrame)
    assert len(out) == 0
    assert list(out.columns) == ["h", "ic_mean", "ic_sd", "icir", "nw_t", "n"]


def test_ic_decay_rejects_reserved_return_series_kwarg():
    with pytest.raises(TypeError, match="return_series"):
        ic_decay(_DUMMY, _DUMMY, _DATES, horizons=(1,), return_series=False)


@pytest.mark.parametrize("window", [1, 0, -3])
def test_rolling_ic_window_must_be_at_least_two(window):
    with pytest.raises(ValueError, match="window"):
        rolling_ic(_DUMMY, _DUMMY, _DATES, horizon=1, window=window)


def test_rolling_ic_adv_floor_without_trade_value_raises():
    with pytest.raises(ValueError, match="trade_value"):
        rolling_ic(_DUMMY, _DUMMY, _DATES, horizon=1, adv_floor=1.0)
    with pytest.raises(TypeError, match="return_series"):
        rolling_ic(_DUMMY, _DUMMY, _DATES, horizon=1, return_series=True)
