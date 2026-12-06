"""실행 기록·OOS 잠금 파일의 모양 — ``RUNS.jsonl`` 한 줄과 ``OOS.json``·``PREREG.lock``·
``FINAL.lock``.

전부 :class:`~typing.TypedDict` 라 **런타임에는 평범한 dict** 다. :mod:`.runs`·:mod:`.oos` 는 예전과
같은 dict 를 같은 키로 쓰고(파일은 ``sort_keys=True``), 이 모듈은 그 모양을 타입으로 적어 둘
뿐이다. 이 파일들은 git 에 남아 소비 레포·``kqc`` CLI·Postgres 색인이 다시 읽는 I/O 계약이다.

이 모듈은 ``from __future__ import annotations`` 를 쓰지 않는다. 주석이 문자열로 미뤄지면
``Required``·``NotRequired`` 를 런타임에 못 읽어 ``__required_keys__``·``__optional_keys__`` 가
틀린다(파이썬 문서의 TypedDict 주의사항). ``tests/test_schemas.py`` 가 그 두 속성으로 대조한다.
"""

from typing import Any, Literal, Required, TypedDict

__all__ = [
    "DataSpecRow",
    "FinalLock",
    "OOSDefinition",
    "PreregLock",
    "RunEndRow",
    "RunRecord",
    "RunStartRow",
]


# ── RUNS.jsonl ──────────────────────────────────────────────────────────────────


class DataSpecRow(TypedDict):
    """``dataclasses.asdict(DataSpec)`` — 시작 행의 ``data`` 값(데이터 구간 ISO 날짜·용도)."""

    start: str
    end: str
    split: str | None


class RunStartRow(TypedDict):
    """:func:`.runs.start_run` 이 게이트를 통과한 직후 쓰는 ``start`` 행.

    ``config`` 는 JSON 왕복한 호출자 config, ``versions`` 는 ``{"python": …, "numpy": …}``
    처럼 설치된 패키지만 실린다(패키지 이름의 ``-`` 는 ``_``).
    """

    event: Literal["start"]
    run_id: str
    label: str
    ts: str
    host: str
    repo: str
    git_sha: str
    dirty: bool
    config: dict[str, Any]
    fingerprint: str
    data: DataSpecRow | None
    seed: int | None
    final: bool
    n_trials: int
    versions: dict[str, str]
    argv: list[str]


class RunEndRow(TypedDict):
    """``start_run`` 블록이 끝날 때(예외 포함) 쓰는 ``end`` 행. ``error`` 는 실패 때만 문자열."""

    event: Literal["end"]
    run_id: str
    label: str
    ts: str
    status: Literal["ok", "failed"]
    error: str | None
    duration_s: float
    result: dict[str, Any]


class RunRecord(TypedDict, total=False):
    """:func:`.runs.read_runs` 의 한 항목 — 같은 ``run_id`` 의 ``start``·``end`` 행을 합친 것.

    ``status`` 만 항상 있다(``end`` 가 없으면 ``None``). 나머지는 그 행이 파일에 있을 때만 실린다:
    ``start`` 행의 키(``event`` 제외) + ``started_at``, ``end`` 행에서 ``status``·``error``·
    ``duration_s``·``result`` + ``ended_at``. ``ts`` 는 ``start`` 행 것이다.
    """

    status: Required[str | None]
    run_id: str
    label: str
    ts: str
    host: str
    repo: str
    git_sha: str
    dirty: bool
    config: dict[str, Any]
    fingerprint: str
    data: DataSpecRow | None
    seed: int | None
    final: bool
    n_trials: int
    versions: dict[str, str]
    argv: list[str]
    started_at: str
    error: str | None
    duration_s: float
    result: dict[str, Any]
    ended_at: str


# ── OOS 잠금 파일 ─────────────────────────────────────────────────────────────────


class OOSDefinition(TypedDict):
    """``OOS.json`` — :func:`.oos.define_oos` 가 쓰고 :func:`.oos.read_oos` 가 읽는다."""

    label: str
    start: str
    end: str
    defined_at: str


class PreregLock(TypedDict):
    """``PREREG.lock`` — 사전등록 문서 경로(``repo_root`` 기준)와 sha256.

    git 을 못 읽으면 ``git_sha`` 는 None.
    """

    doc: str
    sha256: str
    locked_at: str
    git_sha: str | None


class FinalLock(TypedDict):
    """``FINAL.lock`` — 최종 평가를 **시작한** 기록.

    ``run_id`` 는 :func:`.oos.check` 를 ``start_run`` 밖에서 부르면 None.
    """

    run_id: str | None
    ts: str
    git_sha: str | None
