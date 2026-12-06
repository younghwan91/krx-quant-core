"""백테스트 부품이 돌려주는 dict 의 모양 — 횡단면 순위 IC(:func:`.crosssectional.rank_ic`).

전부 :class:`~typing.TypedDict` 라 **런타임에는 평범한 dict** 다. 생산 함수는 예전과 같은 dict 를
같은 키 순서로 만들고, 이 모듈은 그 모양을 타입으로 적어 둘 뿐이다. 리밸런스 기간 요약은
:class:`krx_quant_core.stats.schemas.PeriodSummary` 다(``stats.metrics.summarize_periods``).

이 모듈은 ``from __future__ import annotations`` 를 쓰지 않는다. 주석이 문자열로 미뤄지면
``NotRequired`` 를 런타임에 못 읽어 ``__required_keys__``·``__optional_keys__`` 가 틀린다
(파이썬 문서의 TypedDict 주의사항). ``tests/test_schemas.py`` 가 그 두 속성으로 대조한다.
"""

from typing import Any, NotRequired, TypedDict

import numpy as np
from numpy.typing import NDArray

__all__ = ["RankICRegime", "RankICResult"]


class RankICRegime(TypedDict):
    """:func:`.crosssectional.rank_ic` 의 국면 하나 — 일별 IC 를 시간순 등분한 구간.

    ``start``·``end`` 는 그 구간 첫날·끝날 라벨의 앞 7자(``YYYY-MM``)다.
    """

    start: str
    end: str
    ic_mean: float
    nw_t: float


class RankICResult(TypedDict):
    """:func:`.crosssectional.rank_ic` — 일별 횡단면 순위 IC 의 평균·Newey-West t·국면 분해.

    ``ic``(일별 IC 배열)·``ic_dates``(그 날짜 라벨)는 ``return_series=True`` 일 때만 실린다.
    """

    ic_mean: float
    ic_nw_t: float
    n_days: int
    frac_positive: float
    regimes: list[RankICRegime]
    ic: NotRequired[NDArray[np.float64]]
    ic_dates: NotRequired[list[Any]]
