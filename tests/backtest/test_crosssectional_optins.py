"""crosssectional 옵트인(이슈 #58 M3·M4) — 기본값은 이전 구현과 바이트 동일, 옵션을 켜면 고친 수치.

``_old_*`` 는 옵션을 넣기 전(main ``c4a0dbd``) 함수 본문을 그대로 얼린 대조본이다.
기본 호출이 이것과 ``check_exact`` 로 같아야 swing-it 발표 수치
(``start_index=grid[0]`` 대조 호출 포함)가 그대로다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.backtest import crosssectional as cs
from krx_quant_core.backtest.crosssectional import _ffill_axis1_nb, _trailing_adv
from krx_quant_core.stats.metrics import newey_west_t, summarize_periods

# ---- 이전 구현 대조본 ------------------------------------------------------------------------


def _old_rank_tilt(
    C,
    V,
    yoy,
    dates,
    *,
    horizon=40,
    adv_floor=5000.0,
    adv_window=20,
    cost_one_way=0.0023,
    min_names=30,
    start_index=130,
    fresh_days=0,
    long_only=False,
    borrow_cost_annual=0.0,
    top_n=0,
    age=None,
):
    if age is None:
        age = np.full_like(yoy, np.nan)
    nD = len(dates)
    adv = _trailing_adv(V, nD, adv_window, C)

    def fwd(t, h):
        return C[:, t + h] / C[:, t] - 1.0 if t + h < nD else np.full(C.shape[0], np.nan)

    rows = []
    prev_w = np.zeros(C.shape[0])
    t = start_index
    while t < nD - horizon - 1:
        sig = yoy[:, t].copy()
        if fresh_days > 0:
            sig = np.where(age[:, t] <= fresh_days, sig, np.nan)
        ok = np.isfinite(sig)
        ret = fwd(t + 1, horizon)
        ok &= np.isfinite(ret)
        if adv_floor > 0:
            ok &= adv[:, t] >= adv_floor
        if ok.sum() < min_names:
            t += horizon
            continue
        idx = np.where(ok)[0]
        pct = pd.Series(sig[ok]).rank(pct=True).to_numpy()
        w = np.zeros(C.shape[0])
        if long_only:
            if top_n > 0:
                sel = idx[np.argsort(-sig[ok])[:top_n]]
                w[sel] = 1.0 / len(sel)
            else:
                lw = np.clip(pct - 0.5, 0, None)
                w[idx] = lw / lw.sum() if lw.sum() > 0 else 0.0
            bench = float(np.nanmean(ret[idx]))
            gross = float(np.nansum(w * np.nan_to_num(ret))) - bench
            short_gross = 0.0
        else:
            w[idx] = (pct - 0.5) / np.abs(pct - 0.5).sum()
            gross = float(np.nansum(w * np.nan_to_num(ret)))
            short_gross = float(np.abs(w[w < 0]).sum())
        turnover = float(np.abs(w - prev_w).sum())
        borrow = borrow_cost_annual * (horizon / 252.0) * short_gross
        rows.append(
            {
                "date": dates[t],
                "gross": gross,
                "turnover": turnover,
                "net": gross - turnover * cost_one_way - borrow,
            }
        )
        prev_w = w
        t += horizon
    periods = pd.DataFrame(rows)
    return periods, summarize_periods(periods, horizon)


def _old_staggered(
    C,
    V,
    sig_m,
    dates,
    *,
    horizon=60,
    step=20,
    top_n=40,
    adv_floor=20000.0,
    adv_window=20,
    start_index=130,
    min_names=20,
    cap_array=None,
    cap_rank=None,
    delisting_exit=False,
):
    nD = len(dates)
    adv = _trailing_adv(V, nD, adv_window, C)
    n_tranches = max(1, horizon // step)
    capm = cap_array
    C_ff = _ffill_axis1_nb(np.asarray(C, dtype=np.float64)) if delisting_exit else None

    def eligible(t):
        ok = np.isfinite(sig_m[:, t]) & (adv[:, t] >= adv_floor)
        if capm is not None and cap_rank is not None:
            liq = np.where(ok & np.isfinite(capm[:, t]))[0]
            order = liq[np.argsort(-capm[liq, t])]
            tier = order[cap_rank[0] : cap_rank[1]]
            mask = np.zeros(C.shape[0], bool)
            mask[tier] = True
            ok = ok & mask
        return ok

    def book(t):
        if t < 0:
            return None
        ok = eligible(t)
        if ok.sum() < min_names:
            return None
        idx = np.where(ok)[0]
        return idx[np.argsort(-sig_m[idx, t])[:top_n]]

    rows = []
    for t in range(start_index, nD - step - 1, step):
        uni = np.where(eligible(t))[0]
        if uni.size < min_names:
            continue
        ret = C[:, t + step] / C[:, t] - 1.0
        if C_ff is not None:
            gone = np.isfinite(C[:, t]) & ~np.isfinite(C[:, t + step])
            ret[gone] = C_ff[gone, t + step] / C[gone, t] - 1.0
        bench = float(np.nanmean(ret[uni]))
        tranche_excess, tranche_book = [], []
        for k in range(n_tranches):
            b = book(t - k * step)
            if b is not None:
                book_ret = float(np.nanmean(ret[b]))
                tranche_book.append(book_ret)
                tranche_excess.append(book_ret - bench)
        if tranche_excess:
            rows.append(
                {
                    "date": dates[t],
                    "gross": float(np.mean(tranche_excess)),
                    "turnover": 1.0 / n_tranches,
                    "net": float(np.mean(tranche_excess)),
                    "book": float(np.mean(tranche_book)),
                    "bench": bench,
                    "n_universe": int(uni.size),
                }
            )
    periods = pd.DataFrame(rows)
    return periods, summarize_periods(periods, step)


def _old_rank_ic(
    C,
    V,
    yoy,
    dates,
    *,
    horizon=40,
    adv_floor=5000.0,
    adv_window=20,
    start_index=130,
    fresh_days=0,
    n_regimes=4,
    age=None,
):
    if age is None:
        age = np.full_like(yoy, np.nan)
    nD = len(dates)
    adv = _trailing_adv(V, nD, adv_window, C)
    ics, ic_dates = [], []
    for t in range(start_index, nD - horizon - 1):
        sig = yoy[:, t].copy()
        if fresh_days > 0:
            sig = np.where(age[:, t] <= fresh_days, sig, np.nan)
        ok = np.isfinite(sig)
        if adv_floor > 0:
            ok &= adv[:, t] >= adv_floor
        ret = C[:, t + 1 + horizon] / C[:, t + 1] - 1.0
        ok &= np.isfinite(ret)
        if ok.sum() < 20:
            continue
        a = pd.Series(sig[ok]).rank().to_numpy()
        b = pd.Series(ret[ok]).rank().to_numpy()
        if a.std() > 0 and b.std() > 0:
            ics.append(float(np.corrcoef(a, b)[0, 1]))
            ic_dates.append(dates[t])
    ic = np.array(ics)
    mean_ic, nw_t = newey_west_t(ic, horizon)
    regimes = []
    if len(ic) >= n_regimes:
        b = len(ic) // n_regimes
        for k in range(n_regimes):
            s0 = k * b
            s1 = (k + 1) * b if k < n_regimes - 1 else len(ic)
            m, tt = newey_west_t(ic[s0:s1], horizon)
            regimes.append(
                {"start": ic_dates[s0][:7], "end": ic_dates[s1 - 1][:7], "ic_mean": m, "nw_t": tt}
            )
    return {
        "ic_mean": mean_ic,
        "ic_nw_t": nw_t,
        "n_days": len(ic),
        "frac_positive": float((ic > 0).mean()) if len(ic) else float("nan"),
        "regimes": regimes,
    }


# ---- 픽스처 ---------------------------------------------------------------------------------


def _panels(seed: int, n: int = 80, nD: int = 360, n_delist: int = 12, n_halt: int = 6):
    """보유 중 폐지(이후 NaN)·거래정지(중간 NaN) 종목이 섞인 무작위 패널.

    폐지 종목은 신호 상위에 몰아(높은 신호가 폐지 직전 폭락) 생존 편향이 수익을 부풀리게 한다.
    """
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2021-01-04", periods=nD).strftime("%Y-%m-%d").tolist()
    C = 10_000.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, (n, nD)), axis=1))
    sig = rng.normal(size=(n, nD))
    V = rng.uniform(5_000.0, 50_000.0, (n, nD))
    for i in range(n_delist):
        d = int(rng.integers(150, nD - 5))
        C[i, d - 7 : d] *= np.linspace(0.9, 0.3, 7)  # 정리매매 급락
        C[i, d:] = np.nan
        sig[i, : d - 7] += 2.0
    for i in range(n_delist, n_delist + n_halt):
        d = int(rng.integers(140, nD - 30))
        C[i, d : d + 15] = np.nan
    return C, V, sig, dates


KW_TILT = [
    {"horizon": 20, "adv_floor": 0.0, "start_index": 130, "min_names": 20},
    {"horizon": 20, "adv_floor": 10_000.0, "start_index": 60, "min_names": 20, "long_only": True},
    {
        "horizon": 15,
        "adv_floor": 0.0,
        "start_index": 40,
        "min_names": 20,
        "long_only": True,
        "top_n": 8,
    },
    {
        "horizon": 30,
        "adv_floor": 0.0,
        "start_index": 100,
        "min_names": 20,
        "borrow_cost_annual": 0.05,
    },
]
KW_STAG = [
    {"horizon": 60, "step": 20, "top_n": 10, "adv_floor": 10_000.0, "start_index": 130},
    {
        "horizon": 60,
        "step": 20,
        "top_n": 10,
        "adv_floor": 10_000.0,
        "start_index": 130,
        "delisting_exit": True,
    },
    {"horizon": 40, "step": 10, "top_n": 15, "adv_floor": 0.0, "start_index": 30, "min_names": 10},
]


# ---- M3 rank_tilt_backtest / rank_ic delisting_exit ----------------------------------------


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("kw", KW_TILT)
def test_rank_tilt_default_matches_previous_implementation(seed, kw):
    C, V, sig, dates = _panels(seed)
    new, new_s = cs.rank_tilt_backtest(C, V, sig, dates, **kw)
    old, old_s = _old_rank_tilt(C, V, sig, dates, **kw)
    assert len(new) > 0
    pd.testing.assert_frame_equal(new, old, check_exact=True)
    assert repr(new_s) == repr(old_s)
    explicit, _ = cs.rank_tilt_backtest(C, V, sig, dates, delisting_exit=False, **kw)
    pd.testing.assert_frame_equal(explicit, old, check_exact=True)


def test_rank_tilt_delisting_exit_keeps_delisted_names_at_last_close():
    C, V, sig, dates = _panels(0)
    kw = {"horizon": 20, "adv_floor": 0.0, "start_index": 130, "min_names": 20, "long_only": True}
    base, _ = cs.rank_tilt_backtest(C, V, sig, dates, **kw)
    fixed, _ = cs.rank_tilt_backtest(C, V, sig, dates, delisting_exit=True, **kw)
    assert base["date"].tolist() == fixed["date"].tolist()
    assert not np.array_equal(base["gross"].to_numpy(), fixed["gross"].to_numpy())
    # 픽스처가 실제로 보유 중 폐지 구간을 만들고, 그 청산 수익이 유한한지(옵션이 쓸 값).
    nD = len(dates)
    C_ff = _ffill_axis1_nb(C)
    hit = 0
    for t in range(130, nD - 20 - 1, 20):
        e0, e1 = t + 1, t + 21
        gone = np.isfinite(C[:, e0]) & ~np.isfinite(C[:, e1])
        if gone.any():
            hit += 1
            r = C_ff[gone, e1] / C[gone, e0] - 1.0
            assert np.isfinite(r).all()
    assert hit > 0


def test_rank_tilt_delisting_exit_identical_without_delistings():
    C, V, sig, dates = _panels(4, n_delist=0, n_halt=0)
    kw = {"horizon": 20, "adv_floor": 0.0, "start_index": 130, "min_names": 20}
    a, _ = cs.rank_tilt_backtest(C, V, sig, dates, **kw)
    b, _ = cs.rank_tilt_backtest(C, V, sig, dates, delisting_exit=True, **kw)
    pd.testing.assert_frame_equal(a, b, check_exact=True)


def test_rank_tilt_delisting_exit_single_period_by_hand():
    """폐지 1·정상 3 종목, 롱온리 top_n=1 이 폐지 종목을 들면 수익 = 마지막종가/진입가−1−벤치."""
    nD = 10
    dates = [f"2024-01-{d:02d}" for d in range(1, nD + 1)]
    C = np.tile(np.linspace(100.0, 109.0, nD), (4, 1))
    C[0, :] = [100, 100, 100, 90, 80, 50, np.nan, np.nan, np.nan, np.nan]
    V = np.ones((4, nD))
    sig = np.tile(np.array([[3.0], [2.0], [1.0], [0.0]]), (1, nD))
    kw = {
        "horizon": 5,
        "adv_floor": 0.0,
        "adv_window": 1,
        "start_index": 1,
        "min_names": 3,
        "long_only": True,
        "top_n": 1,
        "cost_one_way": 0.0,
    }
    # t=1: 진입 C[:,2], 청산 C[:,7]. 기본은 0번이 NaN 이라 빠진다 → 1번이 top 1.
    base, _ = cs.rank_tilt_backtest(C, V, sig, dates, **kw)
    fixed, _ = cs.rank_tilt_backtest(C, V, sig, dates, delisting_exit=True, **kw)
    normal = C[1, 7] / C[1, 2] - 1.0
    assert base["gross"].iloc[0] == pytest.approx(0.0)  # 1번 = 벤치(정상 셋 동일 수익)
    dead = 50.0 / 100.0 - 1.0
    bench = (dead + 3 * normal) / 4
    assert fixed["gross"].iloc[0] == pytest.approx(dead - bench)


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize(
    "kw",
    [
        {"horizon": 20, "adv_floor": 0.0},
        {"horizon": 10, "adv_floor": 10_000.0, "start_index": 60, "n_regimes": 3},
    ],
)
def test_rank_ic_default_matches_previous_implementation(seed, kw):
    C, V, sig, dates = _panels(seed)
    new = cs.rank_ic(C, V, sig, dates, **kw)
    old = _old_rank_ic(C, V, sig, dates, **kw)
    assert new["n_days"] > 0
    assert repr(new) == repr(old)
    assert repr(cs.rank_ic(C, V, sig, dates, delisting_exit=False, **kw)) == repr(old)


def test_rank_ic_delisting_exit_changes_ic_only_when_delistings_exist():
    C, V, sig, dates = _panels(1)
    a = cs.rank_ic(C, V, sig, dates, horizon=20, adv_floor=0.0, return_series=True)
    b = cs.rank_ic(
        C, V, sig, dates, horizon=20, adv_floor=0.0, return_series=True, delisting_exit=True
    )
    assert a["ic_dates"] == b["ic_dates"]
    assert not np.array_equal(a["ic"], b["ic"])
    # 폐지 종목은 신호 상위·폐지 직전 폭락 — 남기면 IC 가 내려간다.
    assert b["ic_mean"] < a["ic_mean"]
    C0, V0, s0, d0 = _panels(1, n_delist=0, n_halt=0)
    assert repr(cs.rank_ic(C0, V0, s0, d0, horizon=20, adv_floor=0.0)) == repr(
        cs.rank_ic(C0, V0, s0, d0, horizon=20, adv_floor=0.0, delisting_exit=True)
    )


# ---- M4 staggered_tranche_backtest entry_lag -----------------------------------------------


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("kw", KW_STAG)
def test_staggered_default_matches_previous_implementation(seed, kw):
    C, V, sig, dates = _panels(seed)
    new, new_s = cs.staggered_tranche_backtest(C, V, sig, dates, **kw)
    old, old_s = _old_staggered(C, V, sig, dates, **kw)
    assert len(new) > 0
    pd.testing.assert_frame_equal(new, old, check_exact=True)
    assert repr(new_s) == repr(old_s)
    explicit, _ = cs.staggered_tranche_backtest(C, V, sig, dates, entry_lag=0, **kw)
    pd.testing.assert_frame_equal(explicit, old, check_exact=True)


def test_staggered_swing_it_parity_call_unchanged():
    """swing-it ``book/parity.core_parity`` 와 같은 꼴.

    정수 날짜 라벨·cap_rank·delisting_exit·``start_index=grid[0]``.
    """
    C, V, sig, _ = _panels(7)
    rng = np.random.default_rng(7)
    cap = rng.uniform(1e3, 1e6, C.shape)
    dates = list(range(C.shape[1]))
    kw = {
        "horizon": 60,
        "step": 20,
        "top_n": 10,
        "adv_floor": 10_000.0,
        "start_index": 137,
        "min_names": 20,
        "cap_array": cap,
        "cap_rank": (5, 60),
        "delisting_exit": True,
    }
    new, _ = cs.staggered_tranche_backtest(C, V, sig, dates, **kw)
    old, _ = _old_staggered(C, V, sig, dates, **kw)
    assert len(new) > 0
    pd.testing.assert_frame_equal(new, old, check_exact=True)


def test_staggered_entry_lag_removes_same_close_lookahead():
    """신호가 t 종가로 본 t→t+step 수익(같은 종가 look-ahead)이면 lag=0 은 부풀고
    lag=1 은 t+1 진입 수익이다.
    """
    C, V, sig, dates = _panels(3, n_delist=0, n_halt=0)
    step = 20
    leak = np.full_like(C, np.nan)
    leak[:, :-step] = C[:, step:] / C[:, :-step] - 1.0  # 신호 t = C[t+step]/C[t] − 1
    kw = {
        "horizon": 20,
        "step": step,
        "top_n": 10,
        "adv_floor": 0.0,
        "start_index": 130,
        "min_names": 20,
    }
    lag0, _ = cs.staggered_tranche_backtest(C, V, leak, dates, **kw)
    lag1, _ = cs.staggered_tranche_backtest(C, V, leak, dates, entry_lag=1, **kw)
    assert (lag0["gross"] > 0).all()  # 미래를 그대로 본 북
    assert lag1["gross"].mean() < lag0["gross"].mean()
    # 손으로: lag=1 첫 행 = t+1 → t+1+step 수익으로 같은 북·벤치.
    t = int(dates.index(lag1["date"].iloc[0]))
    ret = C[:, t + 1 + step] / C[:, t + 1] - 1.0
    uni = np.where(np.isfinite(leak[:, t]))[0]
    b = uni[np.argsort(-leak[uni, t])[:10]]
    assert lag1["book"].iloc[0] == pytest.approx(float(np.nanmean(ret[b])))
    assert lag1["bench"].iloc[0] == pytest.approx(float(np.nanmean(ret[uni])))


def test_staggered_entry_lag_stops_loop_before_panel_end():
    C, V, sig, dates = _panels(2, nD=200)
    kw = {
        "horizon": 20,
        "step": 20,
        "top_n": 10,
        "adv_floor": 0.0,
        "start_index": 37,
        "min_names": 20,
    }
    lag0, _ = cs.staggered_tranche_backtest(C, V, sig, dates, **kw)
    lag3, _ = cs.staggered_tranche_backtest(C, V, sig, dates, entry_lag=3, **kw)
    nD = len(dates)
    assert lag0["date"].tolist() == [dates[t] for t in range(37, nD - 20 - 1, 20)]
    assert lag3["date"].tolist() == [dates[t] for t in range(37, nD - 20 - 1 - 3, 20)]


def test_staggered_entry_lag_with_delisting_exit_uses_entry_column():
    """lag 와 폐지 청산이 함께면 '진입가 있고 청산가 없음' 판정이 진입 열(t+lag) 기준이다."""
    nD = 30
    C = np.tile(np.linspace(100.0, 129.0, nD), (4, 1))
    C[0, 12:] = np.nan  # t=10, lag=1 → 진입 11(가격 있음), 청산 21(없음)
    C[0, 11] = 60.0
    V = np.ones((4, nD))
    sig = np.tile(np.array([[3.0], [2.0], [1.0], [0.0]]), (1, nD))
    kw = {
        "horizon": 10,
        "step": 10,
        "top_n": 1,
        "adv_floor": 0.0,
        "adv_window": 1,
        "start_index": 10,
        "min_names": 3,
        "delisting_exit": True,
        "entry_lag": 1,
    }
    per, _ = cs.staggered_tranche_backtest(C, V, sig, list(range(nD)), **kw)
    assert per["book"].iloc[0] == pytest.approx(0.0)  # 마지막 종가 60 = 진입가 60


def test_staggered_entry_lag_negative_raises():
    C, V, sig, dates = _panels(0, nD=200)
    with pytest.raises(ValueError, match="entry_lag"):
        cs.staggered_tranche_backtest(C, V, sig, dates, entry_lag=-1)


def test_flat_on_skip_books_the_exit_cost():
    """적격 종목이 모자란 리밸런스 — 기본은 행 없이 지나가고, 옵션은 청산 비용을 물린다."""
    n, d = 40, 26
    close = np.full((n, d), 100.0)
    signal = np.tile(np.arange(n, dtype=float)[:, None], (1, d))
    signal[:15, 5] = np.nan
    args = (close, np.ones((n, d)), signal, list(range(d)))
    kw = {"horizon": 5, "adv_floor": 0.0, "start_index": 0, "cost_one_way": 0.001}
    base, _ = cs.rank_tilt_backtest(*args, **kw)
    flat, _ = cs.rank_tilt_backtest(*args, flat_on_skip=True, **kw)
    assert base["date"].tolist() == [0, 10, 15] and base["turnover"].iloc[1] == 0.0
    assert flat["date"].tolist() == [0, 5, 10, 15]
    assert flat["turnover"].tolist() == pytest.approx([1.0, 1.0, 1.0, 0.0])
    assert flat["net"].iloc[1] == pytest.approx(-0.001)
