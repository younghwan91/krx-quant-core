"""세대 프로토콜(:mod:`.protocol`)이 돌려주는 dict 의 모양 — 시드 요약·짝 차이·레이싱 로그 한 줄.

전부 :class:`~typing.TypedDict` 라 **런타임에는 평범한 dict** 다. 생산 함수는 예전과 같은 dict 를
같은 키 순서로 만들고, 이 모듈은 그 모양을 타입으로 적어 둘 뿐이다.

이 모듈은 ``from __future__ import annotations`` 를 쓰지 않는다(주석이 문자열로 미뤄지면
``__required_keys__`` 를 런타임에 바로 못 읽는다 — 다른 ``schemas`` 모듈과 같은 규칙).
"""

from typing import TypedDict

__all__ = ["PairedDiff", "RaceLogRow", "SeedSummary"]


class SeedSummary(TypedDict):
    """:func:`.protocol.summarize` — 평균·표준편차(ddof=1, n < 2 면 NaN)·n."""

    mean: float
    sd: float
    n: int


class PairedDiff(TypedDict):
    """:func:`.protocol.paired_diff` — 공통 시드 키 위 짝 차이의 평균·SE(ddof=1)·n."""

    mean: float
    se: float
    n: int


class RaceLogRow(TypedDict):
    """:attr:`.protocol.RaceResult.log` 한 줄 — 라운드(``sets``)마다 리더가 아닌 후보 하나.

    ``mean``·``se``·``n`` 은 그 후보 − 리더의 :class:`PairedDiff` 를 펼친 것, ``out`` 은 이번
    라운드에 탈락했는가.
    """

    sets: int
    cand: str
    leader: str
    mean: float
    se: float
    n: int
    out: bool
