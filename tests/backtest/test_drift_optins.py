"""backtest.drift ``intraday_overnight`` 옵트인(이슈 #58 D8) — 기본값은 이전 구현과 바이트 동일.

``_old_intraday_overnight`` 는 main ``c4a0dbd`` 본문을 얼린 대조본이다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.backtest.drift import intraday_overnight


def _old_intraday_overnight(
    frame: pd.DataFrame,
    *,
    open_col: str = "open",
    close_col: str = "close",
    prev_close_col: str = "prev_close",
    code_col: str = "code",
    date_col: str = "date",
) -> pd.DataFrame:
    """main ``c4a0dbd`` 그대로(docstring 만 뺐다)."""
    out = frame.copy()
    if prev_close_col not in out.columns:
        out = out.sort_values([code_col, date_col], kind="stable")
        out[prev_close_col] = out.groupby(code_col, sort=False)[close_col].shift(1)
    o = out[open_col].astype(float).to_numpy()
    c = out[close_col].astype(float).to_numpy()
    pc = out[prev_close_col].astype(float).to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        intra = (c / o - 1.0) * 1e4
        over = (o / pc - 1.0) * 1e4
        cc = (c / pc - 1.0) * 1e4
    bad_o = ~(o > 0)
    bad_pc = ~(pc > 0)
    intra[bad_o] = np.nan
    over[bad_o | bad_pc] = np.nan
    cc[bad_pc] = np.nan
    out["intraday_bp"] = intra
    out["overnight_bp"] = over
    out["close_to_close_bp"] = cc
    return out


def _frame(seed=0, n_codes=6, n_days=30):
    rng = np.random.default_rng(seed)
    rows = []
    for c in range(n_codes):
        px = 10_000.0
        for d in range(n_days):
            o = px * (1 + rng.normal(0, 0.01))
            px = o * (1 + rng.normal(0, 0.02))
            day = pd.Timestamp("2025-01-02") + pd.Timedelta(days=d)
            rows.append({"code": f"{c:06d}", "date": day, "open": round(o), "close": round(px)})
    df = pd.DataFrame(rows).sample(frac=1.0, random_state=seed)  # 입력 순서를 섞는다
    return df


def _signed(df, seed=1):
    """키움 원천처럼 하락일 가격에 음수 부호를 붙인다(전일 대비 하락)."""
    out = df.sort_values(["code", "date"]).copy()
    prev = out.groupby("code")["close"].shift(1)
    down = (out["close"] < prev).to_numpy()
    out.loc[down, "close"] = -out.loc[down, "close"]
    out.loc[down, "open"] = -out.loc[down, "open"]
    return out


@pytest.mark.parametrize("with_prev", [False, True])
@pytest.mark.parametrize("seed", [0, 1])
def test_default_matches_previous_implementation(seed, with_prev):
    df = _signed(_frame(seed))
    df.loc[df.index[::17], "close"] = 0.0
    df.loc[df.index[::23], "open"] = np.nan
    if with_prev:
        df = df.assign(prev_close=df.groupby("code")["close"].shift(1))
    old = _old_intraday_overnight(df)
    pd.testing.assert_frame_equal(intraday_overnight(df), old, check_exact=True)
    pd.testing.assert_frame_equal(
        intraday_overnight(df, abs_prices=False, mask_close=False), old, check_exact=True
    )


def test_abs_prices_recovers_unsigned_result():
    df = _frame(2)
    signed = _signed(df)
    assert (signed["close"] < 0).any()
    cols = ["intraday_bp", "overnight_bp", "close_to_close_bp"]
    ref = intraday_overnight(df).sort_values(["code", "date"])[cols].to_numpy()
    got = intraday_overnight(signed, abs_prices=True).sort_values(["code", "date"])
    np.testing.assert_array_equal(got[cols].to_numpy(), ref)
    # 가격 열 자체는 건드리지 않는다
    np.testing.assert_array_equal(got["close"].to_numpy(),
                                  signed.sort_values(["code", "date"])["close"].to_numpy())
    # 기본 경로는 하락일을 NaN 으로 빼 평균을 왜곡한다
    base = intraday_overnight(signed)
    assert base["intraday_bp"].isna().sum() > got["intraday_bp"].isna().sum()


def test_mask_close_nans_bad_close_rows_only():
    df = _frame(3).sort_values(["code", "date"]).reset_index(drop=True)
    bad = df.index[[5, 40, 77]]
    df.loc[bad[0], "close"] = 0.0
    df.loc[bad[1], "close"] = -5_000.0
    df.loc[bad[2], "close"] = np.nan
    pc = df.groupby("code")["close"].shift(1)
    df = df.assign(prev_close=pc.where(pc > 0, 10_000.0))  # 다음 행에 번지지 않게 전일 종가는 유효
    base = intraday_overnight(df)
    m = intraday_overnight(df, mask_close=True)
    assert np.isfinite(base.loc[bad[:2], "intraday_bp"]).all()  # 기본: −10,000bp 근처 값이 섞인다
    assert m.loc[bad, ["intraday_bp", "close_to_close_bp"]].isna().all().all()
    pd.testing.assert_series_equal(m["overnight_bp"], base["overnight_bp"], check_exact=True)
    rest = df.index.difference(bad)
    pd.testing.assert_frame_equal(m.loc[rest], base.loc[rest], check_exact=True)
