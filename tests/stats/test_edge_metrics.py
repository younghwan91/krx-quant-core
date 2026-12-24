"""stats.metrics 경계 — 상수열·전손·비유한값·최소 표본·나머지 구간(숫자만 본다)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.stats.metrics import (
    ann_sharpe,
    cagr,
    max_drawdown,
    newey_west_t,
    paired_date_bootstrap,
    quantile_summary,
    regime_buckets,
    spearman,
    summarize_periods,
)


def test_ann_sharpe_drops_infinities():
    # [1, 2] 만 남는다: mean 1.5 / std(ddof=0) 0.5 · √12
    got = ann_sharpe(np.array([np.inf, 1.0, -np.inf, 2.0]))
    assert got == pytest.approx(3.0 * math.sqrt(12))


def test_cagr_total_loss_is_minus_one():
    assert cagr(np.array([-1.0, 0.1])) == -1.0


def test_cagr_zero_returns_is_zero():
    assert cagr(np.zeros(5), ppy=252) == 0.0


def test_max_drawdown_all_nan_and_nan_skipping():
    assert math.isnan(max_drawdown(np.array([np.nan, np.nan])))
    assert max_drawdown(np.array([np.nan, -0.5])) == -0.5


def test_max_drawdown_recovers_but_keeps_worst_trough():
    # 1 → 0.5 → 1.0 → 0.75: 최악은 첫 바닥 −50%
    assert max_drawdown(np.array([-0.5, 1.0, -0.25])) == -0.5


def test_newey_west_constant_series_has_nan_t():
    mu, t = newey_west_t(np.full(10, 0.5), lag=2)
    assert mu == 0.5
    assert math.isnan(t)


def test_newey_west_minimum_sample_boundary():
    # n == lag + 2 는 계산된다: d = [-1, 0, 1], var = 2/3, lag-1 공분산 0 → t = 2 / √(2/9)
    mu, t = newey_west_t(np.array([1.0, 2.0, 3.0]), lag=1)
    assert mu == 2.0
    assert t == pytest.approx(3.0 * math.sqrt(2.0))
    # n == lag + 1 은 NaN 쌍
    mu2, t2 = newey_west_t(np.array([1.0, 2.0]), lag=1)
    assert math.isnan(mu2) and math.isnan(t2)


def test_summarize_constant_net_has_nan_sharpe_and_t():
    periods = pd.DataFrame({"net": [0.25] * 4, "turnover": [0.5] * 4})
    s = summarize_periods(periods, horizon=21)
    assert s["n"] == 4
    assert math.isnan(s["sharpe"]) and math.isnan(s["t_stat"])
    assert s["hit_rate"] == 1.0
    assert s["cum_net"] == pytest.approx(1.25**4 - 1.0)
    assert s["avg_win"] == 0.25 and s["avg_loss"] == 0.0
    assert math.isnan(s["payoff_ratio"])
    assert s["best"] == s["worst"] == 0.25
    assert s["avg_turnover"] == 0.5


def test_summarize_all_losses_has_zero_payoff():
    periods = pd.DataFrame({"net": [-0.25, -0.5], "turnover": [1.0, 0.0]})
    s = summarize_periods(periods, horizon=5)
    assert s["hit_rate"] == 0.0
    assert s["avg_win"] == 0.0
    assert s["avg_loss"] == pytest.approx(0.375)
    assert s["payoff_ratio"] == 0.0
    assert s["best"] == -0.25 and s["worst"] == -0.5


def test_spearman_two_points_perfectly_reversed():
    assert spearman(pd.Series([1.0, 2.0]), pd.Series([5.0, 3.0])) == pytest.approx(-1.0)


def test_quantile_summary_one_row_per_bucket():
    merged = pd.DataFrame({"score": [3.0, 1.0, 2.0], "fwd_ret": [0.1, -0.2, 0.3]})
    out = quantile_summary(merged, 3)
    assert list(out.columns) == ["quantile", "n", "mean_fwd", "hit_rate"]
    assert out["quantile"].tolist() == [1, 2, 3]  # Q1 = 최고 점수
    assert out["n"].tolist() == [1, 1, 1]
    assert out["mean_fwd"].tolist() == pytest.approx([0.1, 0.3, -0.2])
    assert out["hit_rate"].tolist() == pytest.approx([1.0, 1.0, 0.0])


def test_regime_buckets_remainder_goes_to_last_bucket():
    r = pd.Series(np.arange(10, dtype=float), index=list("abcdefghij"))
    out = regime_buckets(r, n=4)
    assert [b["start"] for b in out] == ["a", "c", "e", "g"]
    assert [b["mean"] for b in out] == pytest.approx([0.5, 2.5, 4.5, 7.5])
    assert [b["positive"] for b in out] == [True, True, True, True]


def test_regime_buckets_zero_mean_is_not_positive():
    out = regime_buckets(pd.Series([0.0, 0.0]), n=2)
    assert [b["positive"] for b in out] == [False, False]


@pytest.mark.parametrize("value", [0.001, 0.1, -0.0023])
def test_constant_series_has_no_t_or_sharpe(value):
    """상수열의 반올림 잔차가 1e15 짜리 t 로 나오면 안 된다."""
    x = np.full(10, value)
    mean, t = newey_west_t(x, 2)
    assert mean == pytest.approx(value) and math.isnan(t)
    got = summarize_periods(pd.DataFrame({"net": x, "turnover": 0.0}), 5)
    assert math.isnan(got["sharpe"]) and math.isnan(got["t_stat"])


def test_paired_date_bootstrap_undefined_cases_are_nan():
    def frame(v):
        return pd.DataFrame({"date": range(len(v)), "mean_excess": v})

    one = paired_date_bootstrap(frame([0.02]), frame([0.01]))
    assert one["mean_diff"] == pytest.approx(0.01) and one["n_dates"] == 1
    assert all(math.isnan(one[k]) for k in ("ci_low", "ci_high", "p_greater"))
    nan = paired_date_bootstrap(frame([0.02, np.nan, 0.03]), frame([0.01] * 3))
    assert math.isnan(nan["p_greater"]) and math.isnan(nan["mean_diff"])
