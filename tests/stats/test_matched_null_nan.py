"""stats.matched_null ``nan_policy`` 옵트인(이슈 #58 D12).

기본(``"propagate"``)은 이전 구현과 바이트 동일, ``"omit"`` 은 비유한 관측을 먼저 뺀 계산과 같다.
``_old_*`` 는 main ``c4a0dbd`` 함수 본문을 얼린 대조본이다.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.stats import matched_null as M

# ---- 이전 구현 대조본 ------------------------------------------------------------------------


def _old_cluster_bootstrap_ci(
    values: np.ndarray,
    clusters: np.ndarray,
    *,
    n_boot: int = 2000,
    seed: int = 0,
    ci: float = 0.95,
    weights: np.ndarray | None = None,
) -> tuple[float, float, np.ndarray]:
    """main ``c4a0dbd`` 그대로(docstring 만 뺐다)."""
    values = np.asarray(values, float)
    clusters = np.asarray(clusters)
    w = np.ones(len(values)) if weights is None else np.asarray(weights, float)
    uniq, inv = np.unique(clusters, return_inverse=True)
    k = len(uniq)
    if k < 2:
        return (np.nan, np.nan, np.empty(0))
    # 클러스터별 합과 가중치 합 → 재추출은 클러스터 단위로만 하면 된다.
    s = np.bincount(inv, weights=values * w, minlength=k)
    n = np.bincount(inv, weights=w, minlength=k)
    rng = np.random.default_rng(seed)
    draw = rng.integers(0, k, size=(n_boot, k))
    num = s[draw].sum(axis=1)
    den = n[draw].sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        means = num / den
    lo = (1.0 - ci) / 2.0 * 100.0
    hi = (1.0 + ci) / 2.0 * 100.0
    return (float(np.nanpercentile(means, lo)), float(np.nanpercentile(means, hi)), means)


def _old_cluster_bootstrap_diff_ci(
    a: np.ndarray,
    a_clusters: np.ndarray,
    b: np.ndarray,
    b_clusters: np.ndarray,
    *,
    n_boot: int = 2000,
    seed: int = 0,
    ci: float = 0.95,
) -> tuple[float, float, float, np.ndarray]:
    """main ``c4a0dbd`` 그대로(docstring 만 뺐다)."""
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    if a.size == 0 or b.size == 0:
        return (np.nan, np.nan, np.nan, np.empty(0))
    ca, cb = M._cluster_keys(a_clusters, b_clusters)
    uniq = np.unique(np.concatenate([ca, cb]))
    k = len(uniq)
    ia = np.searchsorted(uniq, ca)
    ib = np.searchsorted(uniq, cb)
    sa = np.bincount(ia, weights=a, minlength=k)
    na = np.bincount(ia, minlength=k).astype(float)
    sb = np.bincount(ib, weights=b, minlength=k)
    nb = np.bincount(ib, minlength=k).astype(float)
    rng = np.random.default_rng(seed)
    draw = rng.integers(0, k, size=(n_boot, k))
    with np.errstate(invalid="ignore", divide="ignore"):
        boot = sa[draw].sum(1) / na[draw].sum(1) - sb[draw].sum(1) / nb[draw].sum(1)
    # (1-0.95)/2*100 은 2.5000000000000022 — 손 루프들이 쓰는 2.5 와 같은 분위가 되게 반올림.
    lo = round((1.0 - ci) / 2.0 * 100.0, 9)
    hi = round((1.0 + ci) / 2.0 * 100.0, 9)
    point = float(a.mean() - b.mean())
    return (point, float(np.nanpercentile(boot, lo)), float(np.nanpercentile(boot, hi)), boot)


def _old_matched_alpha(
    trades: pd.DataFrame,
    pool: pd.DataFrame,
    controls: pd.DataFrame,
    *,
    value: str,
    cluster: str = "date",
    n_boot: int = 2000,
    seed: int = 0,
    ci: float = 0.95,
) -> M.MatchedAlpha:
    """main ``c4a0dbd`` 그대로(docstring 만 뺐다)."""
    if len(controls) == 0:
        return M.MatchedAlpha(np.nan, np.nan, np.nan, np.nan, np.nan, np.nan, 0, 0, 0,
                            len(controls.attrs.get("unmatched", [])))
    strata = [c for c in controls.columns if c not in ("trade_idx", "control_idx")]
    matched_trades = controls["trade_idx"].unique()
    tv = trades.loc[matched_trades, value].astype(float)
    tc = trades.loc[matched_trades, cluster]
    cv = pool.loc[controls["control_idx"].to_numpy(), value].astype(float).to_numpy()
    per = controls.groupby("trade_idx").size()
    cw = (1.0 / per.loc[controls["trade_idx"]].to_numpy())
    cc = tc.loc[controls["trade_idx"]].to_numpy()

    vals = np.concatenate([tv.to_numpy(), cv])
    wts = np.concatenate([np.ones(len(tv)), cw])
    sign = np.concatenate([np.ones(len(tv)), -np.ones(len(cv))])
    clus = np.concatenate([tc.to_numpy(), cc])
    # 가중 평균 = Σ(sign·w·v)/Σ(w)/… 를 한 번에: 트레이드 쪽 가중 합과 대조 쪽 가중 합이 같으므로
    # (sign·v) 의 가중 평균 ×2 가 alpha 다 (Σw_trade = Σw_control = n_trades).
    lo, hi, means = _old_cluster_bootstrap_ci(
        sign * vals, clus, n_boot=n_boot, seed=seed, ci=ci, weights=wts
    )
    scale = 2.0
    alpha = float(tv.mean() - np.average(cv, weights=cw))
    ok = np.isfinite(means)
    rows = []
    if strata:
        joined = controls.assign(
            tv=tv.loc[controls["trade_idx"]].to_numpy(), cv=cv, w=cw
        )
        for k, g in joined.groupby(strata, sort=True):
            t_mean = g.drop_duplicates("trade_idx")["tv"].mean()
            c_mean = np.average(g["cv"], weights=g["w"])
            rows.append(
                {**dict(zip(strata, k if isinstance(k, tuple) else (k,), strict=True)),
                 "alpha": float(t_mean - c_mean), "n_trades": int(g["trade_idx"].nunique()),
                 "n_controls": int(len(g))}
            )
    return M.MatchedAlpha(
        alpha=alpha,
        ci_low=lo * scale,
        ci_high=hi * scale,
        p_greater=float((means[ok] > 0).mean()) if ok.any() else np.nan,
        trade_mean=float(tv.mean()),
        control_mean=float(np.average(cv, weights=cw)),
        n_trades=int(len(tv)),
        n_controls=int(len(cv)),
        n_clusters=int(pd.unique(clus).size),
        n_unmatched=len(controls.attrs.get("unmatched", [])),
        by_stratum=pd.DataFrame(rows),
    )


# ---- 픽스처 ---------------------------------------------------------------------------------


def _data(seed=0, n_days=30, per_day=40, n_nan=0):
    rng = np.random.default_rng(seed)
    rows = []
    for d in range(n_days):
        shock = rng.normal(0, 5)
        for _ in range(per_day):
            vol = int(rng.integers(0, 3))
            rows.append({"date": d, "vol_bucket": vol, "ret": shock + vol * 3 + rng.normal(0, 10)})
    pool = pd.DataFrame(rows)
    sig = pool[pool.vol_bucket == 2].sample(frac=0.3, random_state=seed).copy()
    sig["ret"] = sig["ret"] + 2.0
    if n_nan:
        sig.loc[sig.index[rng.choice(len(sig), n_nan, replace=False)], "ret"] = np.nan
        pool.loc[pool.index[rng.choice(len(pool), n_nan, replace=False)], "ret"] = np.nan
    return sig, pool


def _fields(ma):
    d = dataclasses.asdict(ma)
    d.pop("n_boot_dropped", None)
    return d, d.pop("by_stratum")


# ---- 기본값 = 이전 구현 ---------------------------------------------------------------------


@pytest.mark.parametrize("n_nan", [0, 3])
@pytest.mark.parametrize("seed", [0, 1])
def test_cluster_bootstrap_ci_default_matches_previous(seed, n_nan):
    rng = np.random.default_rng(seed)
    v = rng.normal(size=600)
    v[rng.choice(600, n_nan, replace=False)] = np.nan
    c = rng.integers(0, 40, 600)
    w = rng.uniform(0.5, 2.0, 600)
    for kw in ({}, {"weights": w}):
        new = M.cluster_bootstrap_ci(v, c, n_boot=500, seed=seed, **kw)
        old = _old_cluster_bootstrap_ci(v, c, n_boot=500, seed=seed, **kw)
        assert repr(new[:2]) == repr(old[:2])
        assert np.array_equal(new[2], old[2], equal_nan=True)
        exp = M.cluster_bootstrap_ci(v, c, n_boot=500, seed=seed, nan_policy="propagate", **kw)
        assert np.array_equal(exp[2], old[2], equal_nan=True)


@pytest.mark.parametrize("n_nan", [0, 2])
def test_cluster_bootstrap_diff_ci_default_matches_previous(n_nan):
    rng = np.random.default_rng(3)
    a, b = rng.normal(1, 1, 300), rng.normal(0, 1, 280)
    a[:n_nan] = np.nan
    ca, cb = rng.integers(0, 25, 300), rng.integers(0, 25, 280)
    new = M.cluster_bootstrap_diff_ci(a, ca, b, cb, n_boot=400, seed=1)
    old = _old_cluster_bootstrap_diff_ci(a, ca, b, cb, n_boot=400, seed=1)
    assert repr(new[:3]) == repr(old[:3])
    assert np.array_equal(new[3], old[3], equal_nan=True)


@pytest.mark.parametrize("n_nan", [0, 2])
@pytest.mark.parametrize("seed", [0, 1])
def test_matched_alpha_default_matches_previous(seed, n_nan):
    sig, pool = _data(seed, n_nan=n_nan)
    ctrl = M.matched_control(sig, pool, strata=["date", "vol_bucket"], n_per=3, seed=seed)
    new = M.matched_alpha(sig, pool, ctrl, value="ret", n_boot=400, seed=seed)
    old = _old_matched_alpha(sig, pool, ctrl, value="ret", n_boot=400, seed=seed)
    assert repr(new) == repr(old)  # 새 필드는 repr 에 안 나온다
    (nf, nb), (of, ob) = _fields(new), _fields(old)
    assert repr(nf) == repr(of)
    pd.testing.assert_frame_equal(nb, ob, check_exact=True)


# ---- nan_policy="omit" ----------------------------------------------------------------------


def test_omit_equals_propagate_without_nan():
    rng = np.random.default_rng(0)
    v, c = rng.normal(size=400), rng.integers(0, 30, 400)
    a = M.cluster_bootstrap_ci(v, c, n_boot=300, seed=2)
    b = M.cluster_bootstrap_ci(v, c, n_boot=300, seed=2, nan_policy="omit")
    assert a[:2] == b[:2] and np.array_equal(a[2], b[2])
    sig, pool = _data(0)
    ctrl = M.matched_control(sig, pool, strata=["date", "vol_bucket"], n_per=2, seed=0)
    x = M.matched_alpha(sig, pool, ctrl, value="ret", n_boot=300)
    y = M.matched_alpha(sig, pool, ctrl, value="ret", n_boot=300, nan_policy="omit")
    assert repr(x) == repr(y) and x.n_boot_dropped == y.n_boot_dropped == 0


def test_cluster_bootstrap_ci_omit_drops_nan_observations_not_rounds():
    rng = np.random.default_rng(1)
    v, c = rng.normal(size=500), rng.integers(0, 50, 500)
    v[[3, 77]] = np.nan
    lo, hi, means = M.cluster_bootstrap_ci(v, c, n_boot=1000, seed=4)
    dropped = int((~np.isfinite(means)).sum())
    assert dropped > 300  # NaN 두 날 중 하나라도 뽑은 회차(≈1−(49/50)^50·…)
    olo, ohi, om = M.cluster_bootstrap_ci(v, c, n_boot=1000, seed=4, nan_policy="omit")
    assert np.isfinite(om).all()
    keep = np.isfinite(v)
    ref = M.cluster_bootstrap_ci(v[keep], c[keep], n_boot=1000, seed=4)
    assert (olo, ohi) == ref[:2] and np.array_equal(om, ref[2])


def test_cluster_bootstrap_diff_ci_omit_makes_point_and_ci_consistent():
    rng = np.random.default_rng(2)
    a, b = rng.normal(1, 1, 200), rng.normal(0, 1, 200)
    ca, cb = rng.integers(0, 20, 200), rng.integers(0, 20, 200)
    b[5] = np.nan
    point, lo, hi, _ = M.cluster_bootstrap_diff_ci(a, ca, b, cb, n_boot=300)
    assert np.isnan(point) and np.isfinite(lo)  # 기본: 점추정 NaN·CI 유한(엇갈림)
    p2, lo2, hi2, boot = M.cluster_bootstrap_diff_ci(a, ca, b, cb, n_boot=300, nan_policy="omit")
    keep = np.isfinite(b)
    ref = M.cluster_bootstrap_diff_ci(a, ca, b[keep], cb[keep], n_boot=300)
    assert (p2, lo2, hi2) == ref[:3] and np.isfinite(p2)
    assert lo2 <= p2 <= hi2


def test_matched_alpha_omit_drops_nan_pairs_and_counts_dropped_rounds():
    sig, pool = _data(2, n_nan=3)
    ctrl = M.matched_control(sig, pool, strata=["date", "vol_bucket"], n_per=3, seed=2)
    base = M.matched_alpha(sig, pool, ctrl, value="ret", n_boot=500, seed=2)
    assert base.n_boot_dropped > 0  # 기본 경로는 조용히 버리던 회차 수를 이제 숫자로 낸다
    om = M.matched_alpha(sig, pool, ctrl, value="ret", n_boot=500, seed=2, nan_policy="omit")
    assert om.n_boot_dropped == 0 and np.isfinite([om.alpha, om.ci_low, om.ci_high]).all()
    # 손으로 같은 일: 비유한 짝을 뺀 controls 로 기본 경로를 돌리면 같다.
    tv = sig.loc[ctrl.trade_idx, "ret"].to_numpy()
    cv = pool.loc[ctrl.control_idx, "ret"].to_numpy()
    manual = ctrl[np.isfinite(tv) & np.isfinite(cv)]
    manual.attrs["unmatched"] = ctrl.attrs["unmatched"]
    ref = M.matched_alpha(sig, pool, manual, value="ret", n_boot=500, seed=2)
    assert repr(om) == repr(ref)
    assert om.n_unmatched == base.n_unmatched
    assert om.n_trades < base.n_trades or om.n_controls < base.n_controls


def test_nan_policy_rejects_unknown_value():
    v, c = np.ones(10), np.arange(10)
    with pytest.raises(ValueError, match="nan_policy"):
        M.cluster_bootstrap_ci(v, c, nan_policy="drop")
    with pytest.raises(ValueError, match="nan_policy"):
        M.cluster_bootstrap_diff_ci(v, c, v, c, nan_policy="raise")
    sig, pool = _data(0)
    ctrl = M.matched_control(sig, pool, strata=["date"], seed=0)
    with pytest.raises(ValueError, match="nan_policy"):
        M.matched_alpha(sig, pool, ctrl, value="ret", nan_policy="skip")


def test_matched_alpha_result_has_no_verdict_key():
    sig, pool = _data(0)
    ctrl = M.matched_control(sig, pool, strata=["date"], seed=0)
    d = dataclasses.asdict(M.matched_alpha(sig, pool, ctrl, value="ret", n_boot=100))
    assert not {"pass", "fail", "verdict", "passed"} & set(d)


def test_diff_ci_with_one_cluster_is_undefined():
    from krx_quant_core.stats.matched_null import cluster_bootstrap_diff_ci

    diff, lo, hi, boot = cluster_bootstrap_diff_ci(
        np.array([0.03, 0.01]), np.array(["d1", "d1"]), np.array([0.01]), np.array(["d1"])
    )
    assert diff == pytest.approx(0.01) and np.isnan(lo) and np.isnan(hi) and boot.size == 0
