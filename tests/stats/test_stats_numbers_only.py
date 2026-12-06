"""stats 공개 함수 전부 — "통계 함수는 숫자만 낸다" 가드(AUDIT M13, #56).

``tests/stats/test_stats_sharpe.py`` 의 판정 키 가드는 ``deflated_sharpe_from_sample`` 하나만
봤다. 여기서는 ``krx_quant_core.stats.__all__`` 의 **모든** 공개 함수를 한 번씩 불러 반환값을
재귀로 훑는다.

막는 것:

- 판정 키 이름(``pass``·``fail``·``ok``·``verdict`` …)
- bool 값(파이썬 ``bool``·``np.bool_``, bool 배열·bool 열 포함)
- 판정 단어 문자열 값(``"ok"``·``"pass"`` …)

새 공개 함수를 ``stats`` 에 내보내면 :data:`_CALLS` 에 호출 예를 넣어야 이 테스트가
통과한다 — 가드에서 빠지는 함수가 생기지 않게 한다. 계약 예외는 :data:`_ALLOWED` 에 이유와
함께 적는다. 예외가 더는
필요 없어지면 :func:`test_allowlist_entries_are_still_needed` 가 실패해 목록에서 지우게 한다.
"""

from __future__ import annotations

import dataclasses
import inspect
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd
import pytest

from krx_quant_core import stats

_VERDICT_WORDS = frozenset(
    {"pass", "fail", "passed", "failed", "ok", "verdict"}
    | {"go", "nogo", "deploy", "accept", "reject"}
)
_BOOL_ARRAY = "<bool-array>"

#: 계약 예외 — 함수 이름 → (허용하는 키 이름 또는 :data:`_BOOL_ARRAY`, 이유).
_ALLOWED: dict[str, tuple[frozenset[str], str]] = {
    "fold_consistency": (
        frozenset({"status", "bent"}),
        "폐기 예정(docstring). 폴드 행의 status('ok'·'sparse'·'train_short')·bent(bool)를 swing-it "
        "research/experiments/contrarian_selective.py 가 읽어 키를 못 지운다. 숫자만 내는 짝은 "
        "fold_selection_deltas.",
    ),
    "regime_buckets": (
        frozenset({"positive"}),
        "positive 는 구간 평균의 부호(mean > 0)라는 사실이지 합격선 판정이 아니다. swing-it "
        "prop_gate·prop_swing_common·test_engine_metrics 가 읽는다.",
    ),
    "selection_bias_report": (
        frozenset({"same_selection"}),
        "두 선택 규칙이 같은 행을 골랐는가(동일성 사실). 합격선 판정이 아니다.",
    ),
    "entry_mask": (frozenset({_BOOL_ARRAY}), "슬라이스용 bool 마스크 — 반환 자체가 선택 집합이다."),
    "purge_embargo": (frozenset({_BOOL_ARRAY}), "FoldMask(train·test) bool 마스크 — 선택 집합."),
}


def _scan(obj: Any, allowed: frozenset[str], path: str = "$") -> None:
    """판정 모양을 찾으면 ``AssertionError``."""
    if isinstance(obj, (bool, np.bool_)):
        raise AssertionError(f"bool 판정 값: {path}={obj!r}")
    if isinstance(obj, str):
        assert obj.lower() not in _VERDICT_WORDS, f"판정 문자열 값: {path}={obj!r}"
        return
    if isinstance(obj, np.ndarray):
        if obj.dtype == bool:
            assert _BOOL_ARRAY in allowed, f"bool 배열: {path}"
        elif obj.dtype == object:
            for i, v in enumerate(obj.ravel()[:50]):
                _scan(v, allowed, f"{path}[{i}]")
        return
    if isinstance(obj, pd.DataFrame):
        for c in obj.columns:
            name = str(c)
            assert name.lower() not in _VERDICT_WORDS, f"판정 열 이름: {path}.{name}"
            if name in allowed:
                continue
            assert obj[c].dtype != bool, f"bool 열: {path}.{name}"
            if obj[c].dtype == object:
                for i, v in enumerate(obj[c].head(50)):
                    _scan(v, allowed, f"{path}.{name}[{i}]")
        return
    if isinstance(obj, pd.Series):
        assert str(obj.name).lower() not in _VERDICT_WORDS, f"판정 Series 이름: {path}"
        assert obj.dtype != bool or _BOOL_ARRAY in allowed, f"bool Series: {path}"
        return
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        obj = {f.name: getattr(obj, f.name) for f in dataclasses.fields(obj)}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                assert k.lower() not in _VERDICT_WORDS, f"판정 키: {path}.{k}"
                if k in allowed:
                    continue
            _scan(v, allowed, f"{path}.{k}")
        return
    if isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _scan(v, allowed, f"{path}[{i}]")


# ── 입력 ─────────────────────────────────────────────────────────────────────────

_RNG = np.random.default_rng(56)
_R = np.where(_RNG.random(400) < 0.4, -1.0, _RNG.exponential(0.8, 400) + 0.4)
_FOLDS = stats.rolling_folds()


def _trades(n: int = 3000) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(7)
    days = rng.integers(0, 365 * 9, n)
    entry = (np.datetime64("2017-01-01") + days.astype("timedelta64[D]")).astype(str).astype(object)
    feature = rng.normal(size=n)
    return entry, feature, 0.2 * feature + rng.normal(size=n)


_ENTRY, _FEATURE, _VALUE = _trades()


def _simulate(params: dict) -> tuple[np.ndarray, np.ndarray]:
    return _VALUE * params["k"], _ENTRY


def _panels(n_days: int = 200, n_codes: int = 30) -> tuple[np.ndarray, np.ndarray, list[str]]:
    rng = np.random.default_rng(3)
    dates = pd.bdate_range("2020-01-01", periods=n_days).strftime("%Y-%m-%d").tolist()
    rank = np.linspace(0.0, 1.0, n_codes)[:, None]
    rets = 0.002 * (rank - 0.5) + rng.normal(0, 0.01, (n_codes, n_days))
    close = 1000 * np.cumprod(1 + rets, axis=1)
    return np.repeat(rank, n_days, axis=1) + rng.normal(0, 0.3, (n_codes, n_days)), close, dates


_SIG, _CLOSE, _DATES = _panels()


def _matched() -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(1)
    rows = [
        {"date": d, "vol_bucket": int(rng.integers(0, 3)), "ret": float(rng.normal())}
        for d in range(20)
        for _ in range(30)
    ]
    pool = pd.DataFrame(rows)
    return pool[pool.vol_bucket == 2].sample(frac=0.3, random_state=0).copy(), pool


_TRADES, _POOL = _matched()
_CONTROLS = stats.matched_control(_TRADES, _POOL, strata=["date", "vol_bucket"], n_per=2, seed=1)

_SEL_ROWS = [
    {
        "id": i,
        "val_n": int(n),
        "val_daymean_bp": float(m),
        "val_mean_bp": float(m + g),
    }
    for i, (n, m, g) in enumerate(
        zip(
            _RNG.integers(10, 200, 60),
            _RNG.normal(0, 5, 60),
            _RNG.normal(0, 1, 60),
            strict=True,
        )
    )
]

_DATE_IDX = pd.date_range("2026-01-01", periods=60)
_SA = pd.Series(_RNG.normal(0.01, 0.05, 60), index=_DATE_IDX)
_SB = pd.Series(_RNG.normal(0.0, 0.05, 60), index=_DATE_IDX)
_PORT_A = pd.DataFrame({"date": _DATE_IDX.strftime("%Y-%m-%d"), "mean_excess": _SA.to_numpy()})
_PORT_B = pd.DataFrame({"date": _DATE_IDX.strftime("%Y-%m-%d"), "mean_excess": _SB.to_numpy()})


def _ledger(fn: Callable[..., Any]) -> Callable[[Any], Any]:
    return lambda tmp: fn("lbl", logs_dir=tmp)


#: 공개 함수마다 대표 호출(``tmp`` 는 원장 폴더). 분기가 갈리는 함수는 여러 호출.
_CALLS: dict[str, list[Callable[[Any], Any]]] = {
    # sharpe
    "bootstrap_mean_ci": [lambda t: stats.bootstrap_mean_ci(_R, n_boot=200, seed=0, ci=0.95)],
    "deflated_sharpe": [lambda t: stats.deflated_sharpe(0.1, 20, 400, 0.5, 4.0)],
    "deflated_sharpe_from_sample": [
        lambda t: stats.deflated_sharpe_from_sample(_R, 20),
        lambda t: stats.deflated_sharpe_from_sample(np.ones(5), 20),
    ],
    "expected_max_sharpe_h0": [lambda t: stats.expected_max_sharpe_h0(20, 0.5)],
    "probabilistic_sharpe": [lambda t: stats.probabilistic_sharpe(0.1, 0.0, 400, 0.5, 4.0)],
    "t_haircut": [lambda t: stats.t_haircut(20)],
    # metrics
    "ann_sharpe": [lambda t: stats.ann_sharpe(_SA.to_numpy())],
    "cagr": [lambda t: stats.cagr(_SA.to_numpy())],
    "max_drawdown": [lambda t: stats.max_drawdown(_SA.to_numpy())],
    "newey_west_t": [lambda t: stats.newey_west_t(_SA.to_numpy(), 3)],
    "summarize_periods": [
        lambda t: stats.summarize_periods(
            pd.DataFrame({"net": _SA.to_numpy(), "turnover": np.full(60, 0.5)}), 20
        ),
        lambda t: stats.summarize_periods(pd.DataFrame(columns=["net", "turnover"]), 20),
    ],
    "spearman": [lambda t: stats.spearman(_SA, _SB)],
    "quantile_summary": [
        lambda t: stats.quantile_summary(
            pd.DataFrame({"score": _SA.to_numpy(), "fwd_ret": _SB.to_numpy()}), 3
        )
    ],
    "regime_buckets": [lambda t: stats.regime_buckets(_SA, n=4)],
    "paired_bootstrap": [lambda t: stats.paired_bootstrap(_SA, _SB, block=3, n_boot=50)],
    "paired_date_bootstrap": [lambda t: stats.paired_date_bootstrap(_PORT_A, _PORT_B, n_boot=50)],
    # fragility
    "monster_share": [lambda t: stats.monster_share(_R)],
    "max_loss_streak": [lambda t: stats.max_loss_streak(_R)],
    "tail_removal": [lambda t: stats.tail_removal(_R)],
    "median_trade": [lambda t: stats.median_trade(_R)],
    "win_conditional": [lambda t: stats.win_conditional(_R)],
    "fragility_report": [lambda t: stats.fragility_report(_R)],
    # cv
    "rolling_folds": [lambda t: stats.rolling_folds()],
    "entry_mask": [lambda t: stats.entry_mask(_ENTRY, "2020-01-01", "2021-01-01")],
    "slice_by_entry": [lambda t: stats.slice_by_entry(_VALUE, _ENTRY, "2020-01-01", "2021-01-01")],
    "resolve_exit_dates": [lambda t: stats.resolve_exit_dates(_ENTRY, max_hold=30)],
    "purge_embargo": [lambda t: stats.purge_embargo(_ENTRY, _FOLDS[0], max_hold=30)],
    "oos_fixed": [lambda t: stats.oos_fixed(_FOLDS, _simulate, {"k": 1.0})],
    "walk_forward": [lambda t: stats.walk_forward(_FOLDS, _simulate, lambda lo, hi: {"k": 1.0})],
    "rdist": [lambda t: stats.rdist(_R), lambda t: stats.rdist(np.array([]))],
    "fold_slices": [lambda t: stats.fold_slices(_ENTRY, _FEATURE, _VALUE, _FOLDS[0], 0.3)],
    "fold_consistency": [
        lambda t: stats.fold_consistency(_ENTRY, _FEATURE, _VALUE, _FOLDS, 0.3),
        lambda t: stats.fold_consistency(_ENTRY, _FEATURE, _VALUE, _FOLDS, 0.3, min_sel=10_000),
        lambda t: stats.fold_consistency(_ENTRY, _FEATURE, _VALUE, _FOLDS, 0.3, min_train=10_000),
    ],
    "fold_selection_deltas": [
        lambda t: stats.fold_selection_deltas(_ENTRY, _FEATURE, _VALUE, _FOLDS, 0.3),
        lambda t: stats.fold_selection_deltas(
            _ENTRY, _FEATURE, _VALUE, _FOLDS, 0.3, min_sel=10_000
        ),
        lambda t: stats.fold_selection_deltas(
            _ENTRY, _FEATURE, _VALUE, _FOLDS, 0.3, min_train=10_000
        ),
    ],
    # ic
    "ic_decay": [
        lambda t: stats.ic_decay(
            _SIG, _CLOSE, _DATES, horizons=(5, 20), adv_floor=0, start_index=40
        )
    ],
    "rolling_ic": [
        lambda t: stats.rolling_ic(_SIG, _CLOSE, _DATES, horizon=5, adv_floor=0, start_index=40)
    ],
    "signal_turnover": [lambda t: stats.signal_turnover(_SIG, top_q=0.2, dates=_DATES)],
    # matched_null
    "matched_control": [lambda t: _CONTROLS],
    "matched_alpha": [
        lambda t: stats.matched_alpha(_TRADES, _POOL, _CONTROLS, value="ret", n_boot=100)
    ],
    "cluster_bootstrap_ci": [
        lambda t: stats.cluster_bootstrap_ci(_R, np.arange(len(_R)) % 20, n_boot=100)
    ],
    "cluster_bootstrap_diff_ci": [
        lambda t: stats.cluster_bootstrap_diff_ci(
            _R[:200], np.arange(200) % 20, _R[200:], np.arange(200) % 20, n_boot=100
        )
    ],
    # selection
    "expected_max_of_m": [lambda t: stats.expected_max_of_m(_SA.to_numpy(), 10)],
    "eligible_rows": [
        lambda t: stats.eligible_rows(_SEL_ROWS, key="val_daymean_bp", n_key="val_n", min_n=30)
    ],
    "argmax_first": [lambda t: stats.argmax_first(_SEL_ROWS, "val_daymean_bp")],
    "selection_bias_report": [
        lambda t: stats.selection_bias_report(_SEL_ROWS),
        lambda t: stats.selection_bias_report(_SEL_ROWS[:1]),
    ],
    # trials (원장)
    "config_fingerprint": [lambda t: stats.config_fingerprint({"a": 1})],
    "record_trial": [lambda t: stats.record_trial("lbl", {"a": 1}, logs_dir=t)],
    "count_trials": [_ledger(stats.count_trials)],
    "ledger_path": [_ledger(stats.ledger_path)],
    "read_trials": [
        lambda t: (
            stats.record_trial("lbl", {"a": 2}, logs_dir=t),
            stats.read_trials("lbl", logs_dir=t),
        )
    ],
}


def _public_functions() -> set[str]:
    return {n for n in stats.__all__ if inspect.isfunction(getattr(stats, n))}


def test_every_public_stats_function_is_guarded():
    assert set(_CALLS) == _public_functions(), (
        "stats.__all__ 의 공개 함수마다 _CALLS 에 호출 예가 있어야 판정 키 가드가 본다"
    )
    assert set(_ALLOWED) <= set(_CALLS)


@pytest.mark.parametrize("name", sorted(_CALLS))
def test_public_stats_function_returns_numbers_only(name, tmp_path):
    allowed = _ALLOWED.get(name, (frozenset(), ""))[0]
    for call in _CALLS[name]:
        _scan(call(tmp_path), allowed)


@pytest.mark.parametrize("name", sorted(_ALLOWED))
def test_allowlist_entries_are_still_needed(name, tmp_path):
    """허용 목록은 최소여야 한다 — 예외 없이도 통과하면 목록에서 지운다."""
    with pytest.raises(AssertionError):
        for call in _CALLS[name]:
            _scan(call(tmp_path), frozenset())


@pytest.mark.parametrize(
    "bad",
    [
        {"verdict": 1.0},
        {"x": True},
        {"x": np.bool_(False)},
        {"status": "ok"},
        [{"rows": [{"PASS": 0}]}],
        pd.DataFrame({"x": [True, False]}),
        np.array([True]),
        (1.0, False),
    ],
)
def test_guard_catches_judgment_shapes(bad):
    with pytest.raises(AssertionError):
        _scan(bad, frozenset())
