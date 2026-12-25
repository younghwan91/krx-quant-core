"""매치드 널 대조 — "신호 뒤의 수익이 같은 자리의 무작위 수익보다 정말 큰가" (scalp-it 101번 A).

딥 체결·급등주·고변동 순간처럼 신호가 **정의상** 특정 국면에서만 켜지면, 무작위 대조군과
비교할 때 이기는 게 당연할 수 있다 — 창 안 최댓값은 σ√H 로 커지므로 변동성이 큰 순간을 골랐다는
것만으로 성과가 난다. 그래서 대조군을 신호와 **같은 층**(날짜 × 분 × 변동성 분위 × 거래대금 분위
등)에서 뽑고, 층 안에서만 비교한다. 층 안에서 차이가 사라지면 국면이었고, 남으면 신호가 정보다.

- :func:`matched_control` — 각 트레이드에 같은 strata 키 조합의 풀에서 대조 ``n_per`` 개를 뽑는다.
- :func:`matched_alpha` — alpha = 트레이드 평균 − 대조 평균, **날짜 클러스터 부트스트랩** CI.
  같은 날의 트레이드와 대조를 통째로 복원 추출한다(날 안의 관측은 독립이 아니다).

판정하지 않는다. "CI 하한 > 0" 같은 통과 기준은 사전등록 문서가 쓴다.

**NaN 값.** 기본(``nan_policy="propagate"``)은 이식 원본 그대로다: 값 하나가 NaN 이면 그
클러스터 합이 NaN 이 되고, 그 클러스터를 한 번이라도 뽑은 부트스트랩 회차가 통째로 NaN 이 되어
분위 계산(``nanpercentile``)에서 **조용히 빠진다** — CI 가 "그 날을 안 뽑은 회차"의 분포로
바뀐다(AUDIT D12). ``nan_policy="omit"`` 은 비유한 관측을 먼저 빼고 계산한다. NaN 이 없는 입력은
두 정책이 같은 숫자를 낸다. :class:`MatchedAlpha` 의 ``n_boot_dropped`` 가 버려진 회차 수를 싣는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

import numpy as np
import pandas as pd

_NAN_POLICIES = ("propagate", "omit")


def _check_nan_policy(nan_policy: str) -> None:
    """``nan_policy`` 가 :data:`_NAN_POLICIES` 안인지 확인한다.

    Args:
        nan_policy: 검사할 값.

    Raises:
        ValueError: 알 수 없는 값일 때.
    """
    if nan_policy not in _NAN_POLICIES:
        raise ValueError(f"nan_policy must be one of {_NAN_POLICIES}, got {nan_policy!r}")


__all__ = [
    "MatchedAlpha",
    "cluster_bootstrap_ci",
    "cluster_bootstrap_diff_ci",
    "matched_alpha",
    "matched_control",
]


_NO_POS = np.empty(0, dtype=np.intp)


def matched_control(
    trades: pd.DataFrame,
    pool: pd.DataFrame,
    *,
    strata: Sequence[str],
    n_per: int = 1,
    seed: int = 0,
    exclude_self: bool = True,
) -> pd.DataFrame:
    """트레이드마다 같은 strata 의 풀 행을 ``n_per`` 개 무작위(복원) 추출.

    반환: ``trade_idx``(trades 의 index 값)·``control_idx``(pool 의 index 값)·strata 열.
    짝이 없는 strata 의 트레이드는 결과에 없고, ``attrs["unmatched"]`` 에 그 index 목록이 남는다.
    ``exclude_self`` 면 pool 과 trades 가 같은 index 공간일 때 자기 자신은 뽑지 않는다.
    strata 열이 없으면 ``KeyError`` 에 열 이름을 담는다.

    Args:
        trades: 신호 트레이드 프레임(strata 열 포함).
        pool: 대조 후보 프레임(strata 열 포함).
        strata: 층을 정하는 열 이름들.
        n_per: 트레이드 하나당 뽑을 대조 수.
        seed: 난수 시드.
        exclude_self: True 면 트레이드 자신과 같은 index 의 풀 행은 뽑지 않는다.

    Returns:
        ``trade_idx``·``control_idx``·strata 열 프레임.
        ``attrs["unmatched"]`` 에 짝 없는 트레이드 index 목록.

    Raises:
        KeyError: ``trades`` 나 ``pool`` 에 strata 열이 없을 때.
    """
    strata = list(strata)
    for col in strata:
        if col not in trades.columns:
            raise KeyError(f"trades 에 strata 열이 없다: {col!r}")
        if col not in pool.columns:
            raise KeyError(f"pool 에 strata 열이 없다: {col!r}")
    rng = np.random.default_rng(seed)
    groups = {k: g.index.to_numpy() for k, g in pool.groupby(strata, sort=False, dropna=True)}
    # 감사 M8: 옛 길은 거래마다 ``cand[cand != tidx]`` 로 층 전체를 복사했다(1만 거래 × 100만 행 층
    # = 10¹⁰ 비교). 빠른 길은 층을 한 번 정렬해 두고 자기 자신의 위치 P 만 이분 탐색으로 찾은 뒤,
    # ``rng.choice(m)``(m = 거른 뒤 길이)으로 뽑은 위치를 P 를 건너뛰도록 원래 배열 위치로 옮긴다.
    # ``Generator.choice(m)`` 은 문서상 ``choice(np.arange(m))`` 과 같은 난수열을 쓰므로 같은
    # 시드에서 표본이 같다(tests/stats/test_matched_null_perf.py). 정렬 순서와 numpy ``==`` 가
    # 어긋나지 않는 색인에서만 이 길로 가고, 그 밖은 옛 원소별 필터 그대로다.
    fast = exclude_self and _positional_exclude_ok(trades.index, pool.index)
    sorted_cand: dict = {}
    rows: list[dict] = []
    unmatched: list = []
    for key, g in trades.groupby(strata, sort=False, dropna=True):
        cand_all = groups.get(key)
        cands = cand_all if fast else None  # 빠른 길의 층(없거나 옛 길이면 None)
        if cands is not None:
            if key not in sorted_cand:
                order = np.argsort(cands, kind="stable")
                sorted_cand[key] = (order, cands[order])
            order, sv = sorted_cand[key]
            tvals = g.index.to_numpy()
            los = np.searchsorted(sv, tvals, side="left")
            his = np.searchsorted(sv, tvals, side="right")
        for k_t, tidx in enumerate(g.index):
            if cands is not None:
                lo, hi = los[k_t], his[k_t]
                if lo == hi:
                    self_pos = _NO_POS
                else:
                    hit = order[lo:hi]
                    self_pos = np.sort(hit[~(cands[hit] != tidx)])  # 옛 필터와 같은 비교
                m = len(cands) - len(self_pos)
                if m == 0:
                    unmatched.append(tidx)
                    continue
                j = rng.choice(m, size=n_per, replace=True)
                if len(self_pos):
                    j = j + np.searchsorted(self_pos - np.arange(len(self_pos)), j, side="right")
                pick = cands[j]
            else:
                cand = cand_all
                if cand is not None and exclude_self:
                    cand = cand[cand != tidx]
                if cand is None or len(cand) == 0:
                    unmatched.append(tidx)
                    continue
                pick = rng.choice(cand, size=n_per, replace=True)
            key_t = key if isinstance(key, tuple) else (key,)
            for c in pick:
                rows.append(
                    {"trade_idx": tidx, "control_idx": c, **dict(zip(strata, key_t, strict=True))}
                )
    nan_mask = trades[strata].isna().any(axis=1)
    unmatched.extend(trades.index[nan_mask].tolist())
    out = pd.DataFrame(rows, columns=["trade_idx", "control_idx", *strata])
    out.attrs["unmatched"] = unmatched
    return out


def _positional_exclude_ok(a: pd.Index, b: pd.Index) -> bool:
    """정렬·이분 탐색으로 찾은 같은 값이 numpy 원소별 ``==`` 와 정확히 맞는 색인 쌍인가.

    같은 numpy 자료형의 불·정수·부동소수·naive datetime64 이거나 둘 다 문자열뿐인 object 면 그렇다
    — 같은 값은 정렬 뒤 붙어 있고, 구간 안에서 다시 ``!=`` 로 확인하므로 NaN·NaT(numpy 에서 자기
    자신과도 다르다)도 옛 필터와 같다. 그 밖(서로 다른 자료형, tz 시각, 섞인 object 등)은
    ``False`` — 호출부가 옛 원소별 필터로 간다.

    Args:
        a: 트레이드 색인.
        b: 풀 색인.

    Returns:
        빠른 길이 안전하면 ``True``.
    """
    da, db = a.to_numpy().dtype, b.to_numpy().dtype
    if da == db and da.kind in "biufM":
        return True
    if da.kind == "O" and db.kind == "O":
        return all(pd.api.types.infer_dtype(x, skipna=False) == "string" for x in (a, b))
    return False


def cluster_bootstrap_ci(
    values: np.ndarray,
    clusters: np.ndarray,
    *,
    n_boot: int = 2000,
    seed: int = 0,
    ci: float = 0.95,
    weights: np.ndarray | None = None,
    nan_policy: str = "propagate",
) -> tuple[float, float, np.ndarray]:
    """클러스터(날짜)를 복원 추출해 가중 평균의 분포를 만든다 → ``(lo, hi, boot_means)``.

    ``weights`` 는 관측별 가중치(대조군 평균을 트레이드 1 : 대조 −1 로 접을 때 쓴다). 클러스터가
    2 개 미만이면 NaN 쌍.

    Args:
        values: 관측값 배열.
        clusters: 관측별 클러스터(날짜) 라벨.
        n_boot: 부트스트랩 반복 수.
        seed: 난수 시드.
        ci: 신뢰수준.
        weights: 관측별 가중치. ``None`` 이면 모두 1.
        nan_policy: ``"propagate"``(기본, 원본 그대로 — NaN 클러스터를 뽑은 회차는 ``boot_means``
            에서 NaN 이고 분위 계산에서 빠진다) 또는 ``"omit"``(값·가중치가 비유한인 관측을 먼저
            뺀다). 모듈 설명 참고.

    Returns:
        ``(lo, hi, boot_means)``. 클러스터가 2 개 미만이면 ``(nan, nan, 빈 배열)``.
        버려진 회차 수는 ``(~np.isfinite(boot_means)).sum()``.

    Raises:
        ValueError: ``nan_policy`` 를 알 수 없을 때.
    """
    _check_nan_policy(nan_policy)
    values = np.asarray(values, float)
    clusters = np.asarray(clusters)
    w = np.ones(len(values)) if weights is None else np.asarray(weights, float)
    if nan_policy == "omit":
        keep = np.isfinite(values) & np.isfinite(w)
        values, clusters, w = values[keep], clusters[keep], w[keep]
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


def cluster_bootstrap_diff_ci(
    a: np.ndarray,
    a_clusters: np.ndarray,
    b: np.ndarray,
    b_clusters: np.ndarray,
    *,
    n_boot: int = 2000,
    seed: int = 0,
    ci: float = 0.95,
    nan_policy: str = "propagate",
) -> tuple[float, float, float, np.ndarray]:
    """두 표본 평균차 ``mean(a) − mean(b)`` — 클러스터(날짜)를 **같이** 재추출.

    반환 ``(차, lo, hi, boot)``.

    두 표본의 클러스터 합집합(문자열 정렬)에서 클러스터를 복원 추출하고, 뽑힌 클러스터들의 a 평균과
    b 평균의 차를 낸다. 같은 날의 a·b 가 함께 움직이는 공통 충격이 차이에서 상쇄된다. daytrade-it
    ``rr_entry_filter.diff_ci`` 를 대신한다(같은 시드에서 같은 숫자). scalp-it
    ``tick_sanity.bootstrap_diff_ci`` 는 관측 단위 i.i.d. 부트스트랩이라 숫자가 다르다 — 날짜 군집을
    무시하던 그쪽보다 이쪽이 보수적이다. 어느 쪽이든 비면 NaN.

    클러스터는 날짜형(``date``·``datetime64``·``Timestamp``)이면 날짜로 맞춰 비교한다 — 한쪽은
    ``date``, 다른 쪽은 ``datetime64`` 여도 같은 날이 짝지어진다. 날짜형이 아니면 문자열로 비교.

    Args:
        a: 첫 표본 값.
        a_clusters: ``a`` 의 관측별 클러스터(날짜) 라벨.
        b: 둘째 표본 값.
        b_clusters: ``b`` 의 관측별 클러스터(날짜) 라벨.
        n_boot: 부트스트랩 반복 수.
        seed: 난수 시드.
        ci: 신뢰수준.
        nan_policy: ``"propagate"``(기본, 원본 그대로 — NaN 이 있으면 점추정은 NaN 인데 CI 는
            NaN 클러스터를 안 뽑은 회차로만 유한하게 나온다) 또는 ``"omit"``(두 표본에서 비유한
            값을 먼저 뺀다).

    Returns:
        ``(차, lo, hi, boot)``. 어느 쪽이든 비면 NaN 과 빈 배열. 클러스터가 하나뿐이면 재추출할 것이
        없으므로 CI 는 NaN, ``boot`` 는 빈 배열(:func:`cluster_bootstrap_ci` 와 같다).

    Raises:
        ValueError: ``nan_policy`` 를 알 수 없을 때.
    """
    _check_nan_policy(nan_policy)
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    if nan_policy == "omit":
        ka, kb = np.isfinite(a), np.isfinite(b)
        a, a_clusters = a[ka], np.asarray(a_clusters)[ka]
        b, b_clusters = b[kb], np.asarray(b_clusters)[kb]
    if a.size == 0 or b.size == 0:
        return (np.nan, np.nan, np.nan, np.empty(0))
    ca, cb = _cluster_keys(a_clusters, b_clusters)
    uniq = np.unique(np.concatenate([ca, cb]))
    k = len(uniq)
    if k < 2:
        return (float(a.mean() - b.mean()), np.nan, np.nan, np.empty(0))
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


def _cluster_keys(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """두 클러스터 배열을 같은 문자열 키로. 둘 다 날짜형이면 ``YYYY-MM-DD`` 로 정규화한다.

    Args:
        a: 첫 클러스터 배열.
        b: 둘째 클러스터 배열.

    Returns:
        ``(a 키, b 키)`` 문자열 배열 쌍.
    """
    out = []
    for x in (a, b):
        arr = np.asarray(x)
        if arr.dtype.kind == "M" or (
            arr.dtype == object and len(arr) and isinstance(arr[0], date | datetime)
        ):
            out.append(np.asarray(pd.to_datetime(arr).strftime("%Y-%m-%d"), dtype=str))
        else:
            out.append(arr.astype(str))
    return out[0], out[1]


@dataclass
class MatchedAlpha:
    """:func:`matched_alpha` 결과.

    Attributes:
        alpha: 트레이드 평균 − 대조 가중 평균.
        ci_low: 클러스터 부트스트랩 CI 하한.
        ci_high: 클러스터 부트스트랩 CI 상한.
        p_greater: 부트스트랩 표본 중 alpha > 0 비율.
        trade_mean: 짝지은 트레이드의 ``value`` 평균.
        control_mean: 대조의 ``value`` 가중 평균.
        n_trades: 짝지은 트레이드 수.
        n_controls: 대조 행 수.
        n_clusters: 클러스터(날짜) 수.
        n_unmatched: 짝 없는 트레이드 수.
        by_stratum: strata 조합별 alpha·n 프레임.
        n_boot_dropped: 평균이 비유한이라 CI 계산에서 빠진 부트스트랩 회차 수(``repr`` 에는
            안 나온다 — 기존 출력 문자열을 바꾸지 않으려고).
    """

    alpha: float
    ci_low: float
    ci_high: float
    #: 부트스트랩 표본 중 alpha > 0 비율.
    p_greater: float
    trade_mean: float
    control_mean: float
    n_trades: int
    n_controls: int
    n_clusters: int
    n_unmatched: int
    #: strata 조합별 alpha·n (층 안 비교 — 어느 층에서 남는지 본다).
    by_stratum: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)
    #: CI 계산에서 빠진(평균이 NaN 인) 부트스트랩 회차 수.
    n_boot_dropped: int = field(default=0, repr=False)


def matched_alpha(
    trades: pd.DataFrame,
    pool: pd.DataFrame,
    controls: pd.DataFrame,
    *,
    value: str,
    cluster: str = "date",
    n_boot: int = 2000,
    seed: int = 0,
    ci: float = 0.95,
    nan_policy: str = "propagate",
) -> MatchedAlpha:
    """alpha = 트레이드 ``value`` 평균 − 매치드 대조 ``value`` 평균, 클러스터 부트스트랩 CI.

    ``controls`` 는 :func:`matched_control` 의 결과. 대조는 트레이드 하나당 ``n_per`` 개이므로
    각 대조에 ``1/n_per`` 가중치를 줘 트레이드 1 건 : 대조 1 건으로 맞춘다. 클러스터 열은 트레이드
    쪽에서 읽고 대조는 짝지은 트레이드의 클러스터를 따른다(같은 날 묶음).

    Args:
        trades: 신호 트레이드 프레임.
        pool: 대조 후보 프레임.
        controls: :func:`matched_control` 결과.
        value: 비교할 값 열 이름.
        cluster: 트레이드 쪽 클러스터 열 이름.
        n_boot: 부트스트랩 반복 수.
        seed: 난수 시드.
        ci: 신뢰수준.
        nan_policy: ``"propagate"``(기본, 원본 그대로) 또는 ``"omit"`` — 트레이드나 대조의
            ``value`` 가 비유한인 짝(``controls`` 행)을 먼저 뺀다. 대조가 모두 빠진 트레이드는
            ``n_trades`` 에서 빠지고, 대조 가중치는 남은 짝 수로 다시 맞춘다. 그래서 점추정과 CI 가
            같은 표본을 본다(기본은 점추정이 pandas ``mean`` 의 NaN 건너뛰기로, CI 는 NaN 회차
            버리기로 서로 다른 표본을 본다).

    Returns:
        alpha·CI·표본 수·층별 결과를 담은 :class:`MatchedAlpha`.

    Raises:
        ValueError: ``nan_policy`` 를 알 수 없을 때.
    """
    _check_nan_policy(nan_policy)
    if nan_policy == "omit" and len(controls):
        unmatched = controls.attrs.get("unmatched", [])
        tvals = trades.loc[controls["trade_idx"].to_numpy(), value].astype(float).to_numpy()
        cvals = pool.loc[controls["control_idx"].to_numpy(), value].astype(float).to_numpy()
        controls = controls[np.isfinite(tvals) & np.isfinite(cvals)]
        controls.attrs["unmatched"] = unmatched
    if len(controls) == 0:
        return MatchedAlpha(np.nan, np.nan, np.nan, np.nan, np.nan, np.nan, 0, 0, 0,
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
    lo, hi, means = cluster_bootstrap_ci(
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
    return MatchedAlpha(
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
        n_boot_dropped=int((~ok).sum()),
    )
