"""risk_inputs 성능 패치(감사 M6·M7)가 옛 경로와 비트 단위로 같은지.

옛 구현을 그대로 옮겨 무작위·경계 입력에서 대조한다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.data import risk_inputs as ri
from krx_quant_core.data.daily import daily_panel


def _old_asof_shares(sh, codes, dates):
    """감사 M7 전 구현(행마다 꼬리 전체 쓰기)."""
    out = np.full((len(codes), len(dates)), np.nan)
    ref = np.full((len(codes), len(dates)), ri._NO_DAY, dtype=np.int64)
    if sh.empty:
        return out, ref
    sh = sh.assign(a=ri._avail_index(dates, sh["knowledge_date"]), d=pd.to_datetime(sh["date"]))
    sh = sh[sh["a"] < len(dates)].sort_values(["code", "a", "d", "knowledge_date"], kind="stable")
    cidx = pd.Index(codes)
    for code, g in sh.groupby("code", sort=False):
        i = cidx.get_indexer([code])[0]
        if i < 0:
            continue
        best_d = None
        for a, d, v in zip(
            g["a"].to_numpy(),
            g["d"].to_numpy(),
            g["shares_outstanding"].to_numpy(np.float64),
            strict=True,
        ):
            if best_d is None or d >= best_d:
                best_d = d
                out[i, a:] = v
                ref[i, a:] = ri._days(d)
    return out, ref


def _old_ttm_panel(earn, codes, dates):
    """감사 M7 전 구현."""
    out = np.full((len(codes), len(dates)), np.nan)
    if earn.empty:
        return out
    earn = earn.assign(a=ri._avail_index(dates, earn["known"]))
    earn = earn[earn["a"] < len(dates)].sort_values(["code", "a", "known"], kind="stable")
    cidx = pd.Index(codes)
    for code, g in earn.groupby("code", sort=False):
        i = cidx.get_indexer([code])[0]
        if i < 0:
            continue
        state: dict = {}
        for a, per, ni, nip in zip(
            g["a"].to_numpy(), g["period"].astype(str), g["netinc"].to_numpy(np.float64),
            g["netinc_prior"].to_numpy(np.float64), strict=True,
        ):  # fmt: skip
            try:
                y, q = int(per[:4]), int(per[-1])
            except ValueError:
                continue
            state[(y, q)] = (ni, nip)
            out[i, a:] = ri._ttm(state)
    return out


def _same(a: np.ndarray, b: np.ndarray) -> bool:
    """모양·자료형·바이트가 모두 같은가(NaN 비트 포함)."""
    return a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes()


DATES = pd.bdate_range("2020-01-02", periods=60)
CODES = np.array([f"{i:06d}" for i in range(12)])


def _random_shares(rng: np.random.Generator, n: int) -> pd.DataFrame:
    # 날짜를 좁게 뽑아 같은 a·같은 기준일·옛 기준일 늦은 정정이 자주 나오게 한다.
    # 범위 밖 코드·날짜도 섞는다.
    codes = rng.choice([*CODES, "999999"], size=n)
    d = pd.Timestamp("2019-06-28") + pd.to_timedelta(rng.integers(0, 400, n), "D")
    k = pd.Timestamp("2019-12-20") + pd.to_timedelta(rng.integers(0, 110, n), "D")
    v = rng.integers(1, 5, n).astype(float) * 100.0
    v[rng.random(n) < 0.1] = np.nan
    return pd.DataFrame(
        {"code": codes, "date": d, "shares_outstanding": v, "knowledge_date": k}
    )


@pytest.mark.parametrize("seed", range(40))
def test_asof_shares_segment_write_is_bit_identical(seed):
    rng = np.random.default_rng(seed)
    sh = _random_shares(rng, int(rng.integers(1, 200)))
    out, ref = ri._asof_shares(sh, CODES, DATES)
    o_out, o_ref = _old_asof_shares(sh, CODES, DATES)
    assert _same(out, o_out) and _same(ref, o_ref)


def test_asof_shares_edges_match_old():
    empty = _random_shares(np.random.default_rng(0), 0)
    for sh in (
        empty,
        _random_shares(np.random.default_rng(1), 5).assign(
            knowledge_date=pd.Timestamp("2030-01-01")  # 전부 범위 밖(덜 찬 조각 없음)
        ),
        _random_shares(np.random.default_rng(2), 30).assign(shares_outstanding=np.nan),
    ):
        out, ref = ri._asof_shares(sh, CODES, DATES)
        o_out, o_ref = _old_asof_shares(sh, CODES, DATES)
        assert _same(out, o_out) and _same(ref, o_ref)
    # 한 날짜짜리 패널(첫 구간이 곧 마지막 구간)
    sh = _random_shares(np.random.default_rng(3), 50)
    out, ref = ri._asof_shares(sh, CODES, DATES[:1])
    o_out, o_ref = _old_asof_shares(sh, CODES, DATES[:1])
    assert _same(out, o_out) and _same(ref, o_ref)


def _random_earn(rng: np.random.Generator, n: int) -> pd.DataFrame:
    codes = rng.choice([*CODES, "999999"], size=n)
    y = rng.integers(2018, 2021, n)
    q = rng.integers(1, 5, n)
    per = [f"{a}Q{b}" for a, b in zip(y, q, strict=True)]
    for j in np.flatnonzero(rng.random(n) < 0.05):
        per[j] = "bad"  # 파싱 안 되는 기간은 건너뛴다(같은 a 의 마지막 행이 이것일 때도)
    known = pd.Timestamp("2019-12-20") + pd.to_timedelta(rng.integers(0, 110, n), "D")
    ni = rng.normal(100, 30, n).round(1)
    nip = rng.normal(90, 30, n).round(1)
    ni[rng.random(n) < 0.1] = np.nan
    nip[rng.random(n) < 0.1] = np.nan
    return pd.DataFrame(
        {"code": codes, "period": per, "known": known, "netinc": ni, "netinc_prior": nip}
    )


@pytest.mark.parametrize("seed", range(40))
def test_ttm_panel_segment_write_is_bit_identical(seed):
    rng = np.random.default_rng(seed)
    earn = _random_earn(rng, int(rng.integers(1, 200)))
    assert _same(ri._ttm_panel(earn, CODES, DATES), _old_ttm_panel(earn, CODES, DATES))


def test_ttm_panel_edges_match_old():
    for earn in (
        _random_earn(np.random.default_rng(0), 0),
        _random_earn(np.random.default_rng(1), 20).assign(period="bad"),  # 전부 건너뜀
        _random_earn(np.random.default_rng(2), 20).assign(known=pd.Timestamp("2030-01-01")),
    ):
        assert _same(ri._ttm_panel(earn, CODES, DATES), _old_ttm_panel(earn, CODES, DATES))
    earn = _random_earn(np.random.default_rng(3), 80)
    assert _same(ri._ttm_panel(earn, CODES, DATES[:1]), _old_ttm_panel(earn, CODES, DATES[:1]))


def _cat_bars(rng: np.random.Generator, n: int, *, shuffle: bool) -> pd.DataFrame:
    """load_daily_bars 처럼 정렬된 범주형 code 를 가진 긴 프레임."""
    universe = np.array([f"{i:06d}" for i in range(30)] + ["0155E0", "A12345"])
    codes = rng.choice(universe, size=n)
    days = DATES[rng.integers(0, len(DATES), n)]
    df = pd.DataFrame({"code": codes, "date": days})
    df["close"] = rng.normal(1e4, 1e3, n).round()
    df["trade_value"] = rng.normal(500, 100, n).round()
    df.loc[rng.random(n) < 0.1, "close"] = np.nan
    if not shuffle:
        df = df.sort_values(["code", "date"]).drop_duplicates(["code", "date"])
    cats = pd.Index(np.unique(df["code"].to_numpy().astype(str)))
    df["code"] = pd.Categorical(df["code"], categories=cats)
    return df.reset_index(drop=True)


@pytest.mark.parametrize("seed", range(20))
@pytest.mark.parametrize("shuffle", [False, True])  # 정렬 안 됨·(code, date) 중복 포함
def test_load_keeps_categorical_and_panel_is_bit_identical(seed, shuffle):
    """M6: 범주형을 문자열로 풀던 옛 필터와 범주형 필터가 같은 패널을 만든다."""
    rng = np.random.default_rng(seed)
    bars = _cat_bars(rng, int(rng.integers(0, 400)), shuffle=shuffle)
    equities = {f"{i:06d}" for i in range(0, 30, 2)} | {"0155E0", "777777"}

    old = bars[bars["code"].astype(str).isin(equities)]
    old = old.assign(code=old["code"].astype(str))
    new = bars[bars["code"].isin(equities)]
    assert isinstance(new["code"].dtype, pd.CategoricalDtype)

    po = daily_panel(old, ("close", "trade_value"))
    pn = daily_panel(new, ("close", "trade_value"))
    assert _same(po.codes, pn.codes)
    assert po.dates.equals(pn.dates)
    for f in ("close", "trade_value"):
        assert _same(po.array(f), pn.array(f))
