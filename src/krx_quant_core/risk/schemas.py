"""팩터 위험모델(:mod:`.factor_model`)이 돌려주는 dict 의 모양 — 분산 분해·바이어스 통계.

전부 :class:`~typing.TypedDict` 라 **런타임에는 평범한 dict** 다. 생산 함수는 예전과 같은 dict 를
같은 키 순서로 만들고, 이 모듈은 그 모양을 타입으로 적어 둘 뿐이다. 판정 키는 없다(숫자만).

이 모듈은 ``from __future__ import annotations`` 를 쓰지 않는다(주석이 문자열로 미뤄지면
``__required_keys__`` 를 런타임에 바로 못 읽는다 — 다른 ``schemas`` 모듈과 같은 규칙).
"""

from typing import TypedDict

__all__ = ["BiasStatistic", "VarianceDecomposition"]


class VarianceDecomposition(TypedDict):
    """:meth:`.factor_model.RiskModel.decompose` — ``factor_var + specific_var = var(w)``.

    ``by_factor`` 는 팩터 이름 → 기여(합이 ``factor_var``, 팩터 간 상관 때문에 음수 가능).
    """

    factor_var: float
    specific_var: float
    by_factor: dict[str, float]


class BiasStatistic(TypedDict):
    """:func:`.factor_model.bias_statistic` — (포트, 창) 바이어스 값의 평균·5%·95% 분위·개수."""

    mean: float
    q05: float
    q95: float
    n: int
