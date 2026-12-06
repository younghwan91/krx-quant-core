"""backtest.crosssectional — swing-it ``tests/test_engine_sim_cross.py`` 이식.

Drives the engine functions directly on synthetic ``code × date`` numpy panels
: higher-signal codes drift up, so a
long-high/short-low book earns.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.backtest.crosssectional import (
    rank_ic,
    rank_tilt_backtest,
    staggered_tranche_backtest,
)


def _panels(n_days=400, n_codes=60, drift=0.002, seed=0, trade_value=100000.0):
    """Return (C, V, sig, dates): higher-rank codes get a positive drift."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2020-01-01", periods=n_days).strftime("%Y-%m-%d").tolist()
    C = np.empty((n_codes, n_days))
    sig = np.empty((n_codes, n_days))
    for i in range(n_codes):
        rank = i / (n_codes - 1)
        mu = drift * (rank - 0.5)
        rets = mu + rng.normal(0, 0.01, n_days)
        C[i] = 1000 * np.cumprod(1 + rets)
        sig[i] = rank
    V = np.full((n_codes, n_days), float(trade_value))
    return C, V, sig, dates


def test_rank_tilt_net_positive_when_signal_predicts_drift():
    C, V, sig, dates = _panels()
    periods, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                          cost_one_way=0.0, start_index=40)
    assert summary["n"] > 3
    assert summary["mean_net"] > 0
    assert summary["sharpe"] > 0
    assert 0.0 <= summary["hit_rate"] <= 1.0


def test_rank_tilt_summary_schema():
    C, V, sig, dates = _panels()
    _, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0, start_index=40)
    for key in ("n", "sharpe", "t_stat", "mean_net", "hit_rate", "cum_net",
                "avg_turnover", "avg_win", "avg_loss", "payoff_ratio", "best", "worst"):
        assert key in summary


def test_rank_tilt_cost_reduces_net_below_gross():
    C, V, sig, dates = _panels()
    periods, _ = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    cost_one_way=0.0023, start_index=40)
    assert (periods["net"] <= periods["gross"] + 1e-12).all()
    assert (periods["turnover"] >= 0).all()


def test_rank_tilt_dollar_neutral_periods_columns():
    C, V, sig, dates = _panels()
    periods, _ = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    cost_one_way=0.0, start_index=40)
    assert list(periods.columns) == ["date", "gross", "turnover", "net"]
    # dates come from the label list, not integer indices
    assert periods["date"].iloc[0] in dates


def test_rank_tilt_long_only_excess_no_borrow_at_zero_cost():
    C, V, sig, dates = _panels()
    periods, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                          cost_one_way=0.0, start_index=40,
                                          long_only=True, borrow_cost_annual=0.05)
    assert summary["n"] > 3
    assert summary["mean_net"] > 0
    # long-only has no short book -> borrow must not bite: net == gross at 0 cost.
    assert (abs(periods["net"] - periods["gross"]) < 1e-12).all()


def test_rank_tilt_borrow_cost_reduces_long_short_net():
    C, V, sig, dates = _panels()
    _, s0 = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                               cost_one_way=0.0, start_index=40, borrow_cost_annual=0.0)
    _, s1 = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                               cost_one_way=0.0, start_index=40, borrow_cost_annual=0.03)
    assert s1["mean_net"] < s0["mean_net"]


def test_rank_tilt_top_n_concentrates_and_reports_payoff():
    C, V, sig, dates = _panels()
    _, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    cost_one_way=0.0, start_index=40,
                                    long_only=True, top_n=5)
    assert summary["n"] > 3
    assert "payoff_ratio" in summary and "avg_win" in summary and "avg_loss" in summary
    assert summary["mean_net"] > 0


def test_rank_tilt_fresh_days_gate_empties_when_age_all_stale():
    C, V, sig, dates = _panels()
    age = np.full_like(sig, 999.0)  # every name is far too stale
    _, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    start_index=40, fresh_days=5, age=age)
    assert summary["n"] == 0


def test_rank_tilt_fresh_days_gate_keeps_fresh_names():
    C, V, sig, dates = _panels()
    age = np.zeros_like(sig)  # all names freshly filed
    _, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    start_index=40, fresh_days=5, age=age)
    assert summary["n"] > 3


def test_rank_tilt_age_none_defaults_to_no_gate():
    C, V, sig, dates = _panels()
    # age=None with fresh_days=0 must trade the full universe (no gate).
    _, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    start_index=40, age=None)
    assert summary["n"] > 3


def test_rank_tilt_adv_floor_excludes_illiquid_names():
    C, V, sig, dates = _panels(n_codes=40)
    V = V.copy()
    V[20:, :] = 10.0  # make half illiquid
    _, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=1000,
                                    start_index=40, min_names=5)
    assert summary["n"] > 0


def test_rank_tilt_min_names_skips_thin_universe():
    C, V, sig, dates = _panels(n_codes=40)
    # min_names above the whole universe -> nothing ever eligible.
    _, summary = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    start_index=40, min_names=100)
    assert summary["n"] == 0


def test_staggered_runs_and_reports_turnover():
    C, V, sig, dates = _panels()
    periods, summary = staggered_tranche_backtest(C, V, sig, dates, horizon=60, step=20,
                                                  top_n=5, adv_floor=0, start_index=40)
    assert summary["n"] > 3
    assert "payoff_ratio" in summary
    assert summary["mean_net"] > 0
    # 60/20 = 3 tranches -> turnover 1/3
    assert abs(periods["turnover"].iloc[0] - 1.0 / 3) < 1e-9


def test_staggered_cap_tier_restricts_universe():
    C, V, sig, dates = _panels(n_codes=60)
    cap = np.tile(np.arange(1, 61, dtype=float)[:, None] * 1e9, (1, len(dates)))
    _, summary = staggered_tranche_backtest(C, V, sig, dates, horizon=60, step=20, top_n=5,
                                            adv_floor=0, start_index=40,
                                            cap_array=cap, cap_rank=(20, 40), min_names=5)
    assert summary["n"] > 3


def test_rank_ic_confirms_positive_predictive_signal():
    C, V, sig, dates = _panels()
    res = rank_ic(C, V, sig, dates, horizon=20, adv_floor=0, start_index=40, n_regimes=4)
    assert res["n_days"] > 20
    assert res["ic_mean"] > 0
    assert res["frac_positive"] > 0.5
    assert len(res["regimes"]) == 4
    assert all(r["ic_mean"] > 0 for r in res["regimes"])


def test_rank_ic_empty_when_universe_too_thin():
    C, V, sig, dates = _panels(n_codes=10)  # fewer than the 20-name IC floor
    res = rank_ic(C, V, sig, dates, horizon=20, adv_floor=0, start_index=40, n_regimes=4)
    assert res["n_days"] == 0
    assert math.isnan(res["ic_mean"])
    assert res["regimes"] == []


def test_staggered_delisting_exit_realises_loss():
    """보유 중 폐지는 기본값에선 조용히 빠지고, delisting_exit 면 마지막 종가로 실현된다."""
    C, V, sig, dates = _panels()
    C = C.copy()
    top = int(np.argmax(sig[:, 0]))
    C[top, 61:70] = C[top, 60] * 0.5  # 61일부터 반토막(정리매매)
    C[top, 70:] = np.nan              # 70일에 폐지 — t=60 트랜치의 청산일(80)엔 가격 없음
    p0, _ = staggered_tranche_backtest(C, V, sig, dates, horizon=60, step=20, top_n=5,
                                       adv_floor=0, start_index=40)
    p1, _ = staggered_tranche_backtest(C, V, sig, dates, horizon=60, step=20, top_n=5,
                                       adv_floor=0, start_index=40, delisting_exit=True)
    assert {"book", "bench", "n_universe"} <= set(p1.columns)
    assert p1["book"].sum() < p0["book"].sum()


# --- rank_tilt_backtest / rank_ic 의 delisting_exit (swing-it 재검증 사전등록 A2) ---------------


def _delist_panel():
    """손으로 계산하는 3종목 × 6일 패널.

    0번(신호 1위)은 2일 종가 90 을 마지막으로 3일에 사라지고, 5일에 다시 값(200)이 있다 — 5일 값은
    t=0 리밸런스의 청산일(3일) **뒤** 가격이라 쓰면 안 되고, t=2 리밸런스에선 진입일(3일) 가격이
    없으니 진입하면 안 된다(앞으로 채운 90 으로 진입하는 것도 안 된다).
    """
    nan = np.nan
    C = np.array([
        [100.0, 100.0, 90.0, nan, nan, 200.0],
        [100.0, 100.0, 100.0, 110.0, 110.0, 110.0],
        [100.0, 100.0, 100.0, 100.0, 100.0, 100.0],
    ])
    sig = np.tile(np.array([[3.0], [2.0], [1.0]]), (1, C.shape[1]))
    V = np.full_like(C, 1e6)
    dates = pd.bdate_range("2020-01-01", periods=C.shape[1]).strftime("%Y-%m-%d").tolist()
    return C, V, sig, dates


# horizon=2, start_index=0 → 리밸런스 t=0(진입 1일·청산 3일), t=2(진입 3일·청산 5일) 두 번.
_DELIST_KW = dict(horizon=2, adv_floor=0, cost_one_way=0.0, min_names=2, start_index=0,
                  long_only=True, top_n=1)


def test_rank_tilt_delisting_exit_default_keeps_old_survivor_universe():
    """기본값(False)은 기존 동작 — 청산일 종가가 없는 0번을 t=0 에서 미리 뺀다."""
    C, V, sig, dates = _delist_panel()
    p0, _ = rank_tilt_backtest(C, V, sig, dates, **_DELIST_KW)
    p_false, _ = rank_tilt_backtest(C, V, sig, dates, **_DELIST_KW, delisting_exit=False)
    pd.testing.assert_frame_equal(p0, p_false)
    # t=0: 북 = 1번(+10%), 벤치 = (1번, 2번) 평균 +5% → 초과 +5%. t=2: 1번·2번 둘 다 0.
    assert p0["gross"].tolist() == [pytest.approx(0.05), pytest.approx(0.0)]
    assert p0["turnover"].tolist() == [1.0, 0.0]


def test_rank_tilt_delisting_exit_keeps_held_name_and_exits_at_last_close():
    """True 면 0번이 t=0 북에 남고 마지막 관측 종가(2일 90)로 −10% 청산된다."""
    C, V, sig, dates = _delist_panel()
    p1, _ = rank_tilt_backtest(C, V, sig, dates, **_DELIST_KW, delisting_exit=True)
    # t=0: 북 = 0번 −10%(청산일 뒤 5일 값 200 이 아니라 2일 90), 벤치 = (−10%, +10%, 0) 평균 0.
    assert p1["gross"].iloc[0] == pytest.approx(-0.1)
    # t=2: 0번은 진입일(3일) 가격이 없어 진입하지 않는다 — 채운 90 으로 들어가면 +122% 였다.
    assert p1["gross"].iloc[1] == pytest.approx(0.0)
    # 북이 0번 → 1번으로 통째로 바뀐다(회전율 2).
    assert p1["turnover"].tolist() == [1.0, 2.0]


def test_rank_tilt_delisting_exit_no_entry_without_t_plus_1_price():
    """t+1 가격이 없는 종목은 신호가 1위여도 적격이 아니다 — 적격 수로 확인."""
    C, V, sig, dates = _delist_panel()
    kw = {**_DELIST_KW, "min_names": 3}
    # t=0 은 0번 포함 3종목이라 통과, t=2 는 0번이 빠져 2종목 < 3 → 건너뛴다.
    p1, _ = rank_tilt_backtest(C, V, sig, dates, **kw, delisting_exit=True)
    assert p1["date"].tolist() == [dates[0]]
    # 기본값은 t=0 에서도 0번을 빼므로 두 리밸런스 모두 건너뛴다.
    p0, _ = rank_tilt_backtest(C, V, sig, dates, **kw)
    assert p0.empty


def test_rank_tilt_delisting_exit_noop_without_missing_prices():
    """가격 결측이 없으면 True 와 기본값이 비트 단위로 같다(달러중립·롱온리 둘 다)."""
    C, V, sig, dates = _panels()
    for extra in ({}, {"long_only": True}, {"long_only": True, "top_n": 5}):
        p0, s0 = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    start_index=40, **extra)
        p1, s1 = rank_tilt_backtest(C, V, sig, dates, horizon=20, adv_floor=0,
                                    start_index=40, delisting_exit=True, **extra)
        pd.testing.assert_frame_equal(p0, p1, check_exact=True)
        assert s0.keys() == s1.keys()
        for key in s0:  # NaN(손실 구간 없음 → payoff_ratio)끼리도 같다고 본다
            assert s0[key] == s1[key] or (math.isnan(s0[key]) and math.isnan(s1[key]))


def test_rank_ic_delisting_exit_noop_without_missing_prices():
    C, V, sig, dates = _panels()
    kw = dict(horizon=20, adv_floor=0, start_index=40, return_series=True)
    r0 = rank_ic(C, V, sig, dates, **kw)
    r1 = rank_ic(C, V, sig, dates, **kw, delisting_exit=True)
    assert r0["ic_dates"] == r1["ic_dates"]
    assert np.array_equal(r0["ic"], r1["ic"])
    assert r0["ic_mean"] == r1["ic_mean"] and r0["ic_nw_t"] == r1["ic_nw_t"]


def _ic_on(sig_col: np.ndarray, ret: np.ndarray, keep: np.ndarray) -> float:
    a = pd.Series(sig_col[keep]).rank().to_numpy()
    b = pd.Series(ret[keep]).rank().to_numpy()
    return float(np.corrcoef(a, b)[0, 1])


def test_rank_ic_delisting_exit_uses_last_close_and_skips_missing_entry():
    """보유 중 폐지 종목은 마지막 종가 수익으로 IC 에 들어가고, t+1 가격이 없으면 빠진다."""
    C, V, sig, dates = _panels(n_days=200)
    C = C.copy()
    k, h = int(np.argmax(sig[:, 0])), 20
    C[k, 90:100] = C[k, 89] * 0.5   # 정리매매 반토막
    C[k, 100:] = np.nan             # 100일 폐지
    kw = dict(horizon=h, adv_floor=0, start_index=40, return_series=True)
    r0 = rank_ic(C, V, sig, dates, **kw)
    r1 = rank_ic(C, V, sig, dates, **kw, delisting_exit=True)
    ic0 = dict(zip(r0["ic_dates"], r0["ic"], strict=True))
    ic1 = dict(zip(r1["ic_dates"], r1["ic"], strict=True))
    assert ic0.keys() == ic1.keys()

    # t=85: 진입 86일엔 가격이 있고 청산 106일엔 없다 → 99일 종가로 청산한 수익으로 들어간다.
    t = 85
    ret = C[:, t + 1 + h] / C[:, t + 1] - 1.0
    ret[k] = C[k, 99] / C[k, t + 1] - 1.0
    everyone = np.ones(C.shape[0], bool)
    assert ic1[dates[t]] == pytest.approx(_ic_on(sig[:, t], ret, everyone))
    survivors = everyone.copy()
    survivors[k] = False
    assert ic0[dates[t]] == pytest.approx(_ic_on(sig[:, t], ret, survivors))
    assert ic1[dates[t]] != pytest.approx(ic0[dates[t]])

    # t=99: 진입 100일 가격이 없다 → 두 경로 모두 k 를 뺀다(앞으로 채운 진입가를 쓰지 않는다).
    assert ic1[dates[99]] == ic0[dates[99]]
    # 폐지와 무관한 날(청산일 < 100)은 그대로다.
    assert ic1[dates[60]] == ic0[dates[60]]
