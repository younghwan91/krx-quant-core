"""matched_control 의 위치 기반 자기 제외(감사 M8)가 옛 경로와 같은 시드에서 같은 표본을 내는지."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.stats import matched_null as M


def _old_matched_control(trades, pool, *, strata, n_per=1, seed=0, exclude_self=True):
    """감사 M8 전 구현(거래마다 층 전체 ``cand != tidx`` 복사)."""
    strata = list(strata)
    rng = np.random.default_rng(seed)
    groups = {k: g.index.to_numpy() for k, g in pool.groupby(strata, sort=False, dropna=True)}
    rows: list[dict] = []
    unmatched: list = []
    for key, g in trades.groupby(strata, sort=False, dropna=True):
        cand_all = groups.get(key)
        for tidx in g.index:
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


def _frames(rng: np.random.Generator, n_pool: int, n_tr: int, index_kind: str):
    pool = pd.DataFrame(
        {
            "day": rng.integers(0, 4, n_pool),
            "q": rng.integers(0, 3, n_pool).astype(float),
        }
    )
    pool.loc[rng.random(n_pool) < 0.05, "q"] = np.nan  # 층 키 NaN
    # 트레이드는 풀의 일부(자기 자신이 층에 있다) + 풀 밖 행(자기 자신이 없다)
    take = rng.choice(n_pool, size=min(n_tr, n_pool), replace=False) if n_pool else []
    inside = pool.iloc[take]
    outside = pd.DataFrame(
        {"day": rng.integers(0, 5, n_tr), "q": rng.integers(0, 4, n_tr).astype(float)},
        index=np.arange(n_pool, n_pool + n_tr),
    )
    trades = pd.concat([inside, outside])
    trades.loc[trades.sample(frac=0.05, random_state=1).index, "day"] = np.nan

    def relabel(ix):
        if index_kind == "int":
            return ix
        if index_kind == "str":
            return pd.Index([f"r{i}" for i in ix], dtype=object)
        if index_kind == "datetime":
            return pd.DatetimeIndex(pd.Timestamp("2024-01-01") + pd.to_timedelta(ix, "min"))
        if index_kind == "float":
            return pd.Index(np.asarray(ix, dtype=float))
        raise AssertionError(index_kind)

    pool.index = relabel(pool.index)
    trades.index = relabel(trades.index)
    return trades, pool


def _assert_same(new: pd.DataFrame, old: pd.DataFrame) -> None:
    assert new.equals(old)
    assert list(new.dtypes) == list(old.dtypes)
    assert new.attrs["unmatched"] == old.attrs["unmatched"]


@pytest.mark.parametrize("index_kind", ["int", "str", "datetime", "float"])
@pytest.mark.parametrize("seed", range(10))
def test_matched_control_same_samples_as_old_path(index_kind, seed):
    rng = np.random.default_rng(seed)
    trades, pool = _frames(rng, int(rng.integers(0, 300)), int(rng.integers(0, 60)), index_kind)
    for exclude_self in (True, False):
        for n_per in (1, 3):
            kw = {"strata": ["day", "q"], "n_per": n_per, "seed": seed,
                  "exclude_self": exclude_self}  # fmt: skip
            new = M.matched_control(trades, pool, **kw)
            _assert_same(new, _old_matched_control(trades, pool, **kw))


def test_matched_control_empty_inputs_match_old():
    trades, pool = _frames(np.random.default_rng(0), 50, 10, "int")
    t0, p0 = trades.iloc[:0], pool.iloc[:0]
    for t, p in ((t0, pool), (trades, p0), (t0, p0)):
        kw = {"strata": ["day", "q"], "seed": 3}
        _assert_same(M.matched_control(t, p, **kw), _old_matched_control(t, p, **kw))


def test_matched_control_single_member_stratum_self_only_is_unmatched():
    # 층에 자기 자신뿐이면 빠른 길도 걸러서 짝 없음이 된다
    pool = pd.DataFrame({"s": [1, 2, 2]})
    trades = pool.iloc[[0, 1]]
    out = M.matched_control(trades, pool, strata=["s"], seed=0)
    assert out.attrs["unmatched"] == [0]
    assert out["control_idx"].tolist() == [2]
    _assert_same(out, _old_matched_control(trades, pool, strata=["s"], seed=0))


@pytest.mark.parametrize(
    "t_ix, p_ix",
    [
        # 자료형이 서로 다르거나 해시 동치가 numpy == 와 어긋날 수 있는 색인 — 옛 원소별 필터로 간다
        (pd.Index([0, 1], dtype=np.int64), pd.Index([0.0, 1.0, 2.0])),
        (pd.Index([dt.date(2024, 1, 1), dt.date(2024, 1, 2)], dtype=object),
         pd.DatetimeIndex(["2024-01-01", "2024-01-02", "2024-01-03"])),
        (pd.DatetimeIndex(["2024-01-01", "2024-01-02"], tz="Asia/Seoul"),
         pd.DatetimeIndex(["2024-01-01", "2024-01-02", "2024-01-03"], tz="Asia/Seoul")),
        (pd.Index(["a", 1], dtype=object), pd.Index(["a", 1, "b"], dtype=object)),
    ],
)
def test_matched_control_mixed_index_types_fall_back_and_match_old(t_ix, p_ix):
    assert not M._positional_exclude_ok(t_ix, p_ix)
    pool = pd.DataFrame({"s": [1, 1, 1]}, index=p_ix)
    trades = pd.DataFrame({"s": [1, 1]}, index=t_ix)
    kw = {"strata": ["s"], "n_per": 4, "seed": 7}
    _assert_same(M.matched_control(trades, pool, **kw), _old_matched_control(trades, pool, **kw))


def test_positional_exclude_ok_accepts_common_index_kinds():
    ok = M._positional_exclude_ok
    obj = {"dtype": object}
    assert ok(pd.RangeIndex(3), pd.Index([5, 6], dtype=np.int64))
    assert ok(pd.Index(["a"], **obj), pd.Index(["b", "c"], **obj))
    assert ok(pd.DatetimeIndex(["2024-01-01"]), pd.DatetimeIndex(["2024-01-02"]))
    assert not ok(pd.Index([], **obj), pd.Index(["a"], **obj))


@pytest.mark.parametrize(
    "p_ix, t_ix",
    [
        # 풀 색인에 같은 값이 여러 번(자기 자신이 층에 여러 번), NaN·NaT(자기 자신과도 다르다)
        (pd.Index([3, 1, 3, 2, 3, 0, 1]), pd.Index([3, 1, 9])),
        (pd.Index([1.0, np.nan, 0.0, -0.0, np.nan, 2.0, 1.0]), pd.Index([np.nan, 0.0, 1.0])),
        (pd.DatetimeIndex(["2024-01-02", "NaT", "2024-01-01", "2024-01-02", "NaT", "2024-01-03",
                           "2024-01-01"]),  # fmt: skip
         pd.DatetimeIndex(["NaT", "2024-01-02", "2024-01-05"])),
        (pd.Index(["b", "a", "b", "c", "b", "a", "d"], dtype=object),
         pd.Index(["b", "a", "z"], dtype=object)),
    ],
)
@pytest.mark.parametrize("seed", range(5))
def test_matched_control_duplicate_and_nan_labels_match_old(p_ix, t_ix, seed):
    assert M._positional_exclude_ok(t_ix, p_ix)
    pool = pd.DataFrame({"s": [1] * len(p_ix)}, index=p_ix)
    trades = pd.DataFrame({"s": [1] * len(t_ix)}, index=t_ix)
    kw = {"strata": ["s"], "n_per": 6, "seed": seed}
    _assert_same(M.matched_control(trades, pool, **kw), _old_matched_control(trades, pool, **kw))


def test_matched_control_stratum_of_only_self_duplicates_is_unmatched():
    pool = pd.DataFrame({"s": [1, 1, 2]}, index=[7, 7, 8])
    trades = pd.DataFrame({"s": [1]}, index=[7])
    out = M.matched_control(trades, pool, strata=["s"], seed=0)
    assert out.empty and out.attrs["unmatched"] == [7]
    _assert_same(out, _old_matched_control(trades, pool, strata=["s"], seed=0))
