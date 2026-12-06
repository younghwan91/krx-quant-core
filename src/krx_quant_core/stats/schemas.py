"""검증 통계가 돌려주는 dict 와 시행 원장 한 줄의 모양.

전부 :class:`~typing.TypedDict` 라 **런타임에는 평범한 dict** 다. 생산 함수는 예전과 같은 dict 를
같은 키 순서로 만들고, 이 모듈은 그 모양을 타입으로 적어 둘 뿐이다. 판정 키(``pass``·``fail``·
``verdict``)는 없다 — 통계 함수는 숫자만 낸다(``tests/stats/test_stats_sharpe.py``).

이 모듈은 ``from __future__ import annotations`` 를 쓰지 않는다. 주석이 문자열로 미뤄지면
``NotRequired`` 를 런타임에 못 읽어 ``__required_keys__``·``__optional_keys__`` 가 틀린다
(파이썬 문서의 TypedDict 주의사항). ``tests/test_schemas.py`` 가 그 두 속성으로 실제 출력과
대조한다.
"""

from typing import Any, NotRequired, TypedDict

__all__ = [
    "DeflatedSharpeReport",
    "FoldConsistency",
    "FoldDeltaRow",
    "FoldSelectionDeltas",
    "FragilityReport",
    "PairedBootstrapResult",
    "PairedDateBootstrapResult",
    "PeriodSummary",
    "RDist",
    "RegimeBucket",
    "THaircut",
    "TailRemoval",
    "TrialRow",
    "WinConditional",
]


# ── 시행 원장(TRIALS.jsonl) ──────────────────────────────────────────────────────


class TrialRow(TypedDict):
    """:func:`.trials.record_trials` 가 ``TRIALS.jsonl`` 에 쓰는 한 줄(``sort_keys=True``).

    ``note`` 는 빈 문자열이 아닌 메모를 줬을 때만 실린다. ``config`` 는 호출자가 준 dict
    그대로라 키를 정하지 않는다.
    """

    fingerprint: str
    config: dict[str, Any]
    note: NotRequired[str]


# ── sharpe ───────────────────────────────────────────────────────────────────────


class THaircut(TypedDict):
    """:func:`.sharpe.t_haircut` — Bonferroni 조정 t 문턱."""

    alpha: float
    method: str
    base_hurdle_t: float
    adjusted_hurdle_t: float
    haircut_multiple: float


class DeflatedSharpeReport(TypedDict):
    """:func:`.sharpe.deflated_sharpe`·:func:`.sharpe.deflated_sharpe_from_sample` 리포트."""

    n_trials: int
    observed_sharpe: float
    expected_max_sharpe_h0: float
    deflated_sharpe: float
    prob_sharpe_gt0: float
    prob_deflated_sharpe: float
    t_haircut: THaircut


# ── metrics ──────────────────────────────────────────────────────────────────────


class PeriodSummary(TypedDict):
    """:func:`.metrics.summarize_periods` — 리밸런스 기간표 요약.

    기간표가 비면 앞의 7개 키만 실린다(값은 ``n=0`` 과 NaN). 손익 프로파일 5개 키
    (``avg_win``·``avg_loss``·``payoff_ratio``·``best``·``worst``)는 기간이 있을 때만 있다.
    """

    n: int
    sharpe: float
    t_stat: float
    mean_net: float
    hit_rate: float
    cum_net: float
    avg_turnover: float
    avg_win: NotRequired[float]
    avg_loss: NotRequired[float]
    payoff_ratio: NotRequired[float]
    best: NotRequired[float]
    worst: NotRequired[float]


class RegimeBucket(TypedDict):
    """:func:`.metrics.regime_buckets` 의 구간 하나. ``start`` 는 입력 Series 의 인덱스 라벨."""

    start: Any
    mean: float
    positive: bool


class PairedBootstrapResult(TypedDict):
    """:func:`.metrics.paired_bootstrap` — ΔSharpe·ΔCAGR 블록 부트스트랩 CI(2.5/97.5 분위)."""

    d_sharpe_ci: tuple[float, ...]
    d_cagr_ci: tuple[float, ...]
    prob_a_better_sharpe: float
    n: int


class PairedDateBootstrapResult(TypedDict):
    """:func:`.metrics.paired_date_bootstrap` — 날짜 짝 평균 차이의 i.i.d. 부트스트랩."""

    mean_diff: float
    ci_low: float
    ci_high: float
    p_greater: float
    n_dates: int


# ── fragility ────────────────────────────────────────────────────────────────────


class TailRemoval(TypedDict):
    """:func:`.fragility.tail_removal` — 상위 ``k`` 승자를 뺀 기대값·누적."""

    k: int
    n: int
    expectancy_full: float
    expectancy_ex: float
    cum_full: float
    cum_ex: float


class WinConditional(TypedDict):
    """:func:`.fragility.win_conditional` — 이길 때·질 때의 분포."""

    win_rate: float
    median_win: float
    mean_win: float
    max_win: float
    median_loss: float


class FragilityReport(TypedDict):
    """:func:`.fragility.fragility_report` — 취약성 지표 묶음."""

    n: int
    monster_share: float
    max_loss_streak: int
    tail_removal: TailRemoval
    median_trade: float
    win_conditional: WinConditional


# ── cv ───────────────────────────────────────────────────────────────────────────


class RDist(TypedDict):
    """:func:`.cv.rdist` — 개별표본 R-분포 요약(키 이름은 swing-it 원본 그대로)."""

    n: int
    expR: float
    tail3: float
    payoff: float


class FoldConsistency(TypedDict):
    """:func:`.cv.fold_consistency` — 유효 폴드 수·선별이 R-분포를 굽힌 폴드 수·폴드별 상세.

    ``rows`` 는 폴드 상태(``train_short``·``sparse``·``ok``)마다 키가 달라 plain dict 로 둔다.
    """

    valid: int
    bent: int
    rows: list[dict[str, Any]]


class FoldDeltaRow(TypedDict):
    """:func:`.cv.fold_selection_deltas` 의 폴드 한 줄 — 숫자만(판정 문자열·bool 없음).

    TRAIN 부족이면 ``theta``·``delta_expR`` NaN, ``base``·``sel`` ``None``.
    선별 희소면 ``sel`` ``None``.
    ``fold`` 는 :class:`.cv.Fold` 다(순환 import 를 피해 ``Any`` 로 적는다).
    """

    fold: Any
    theta: float
    n_base: int
    n_sel: int
    base: RDist | None
    sel: RDist | None
    delta_expR: float


class FoldSelectionDeltas(TypedDict):
    """:func:`.cv.fold_selection_deltas` — 폴드 수·유효 폴드 수·선별 우위 폴드 수·폴드별 숫자."""

    n_folds: int
    valid: int
    bent: int
    rows: list[FoldDeltaRow]
