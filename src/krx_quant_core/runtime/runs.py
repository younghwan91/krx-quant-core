"""백테스트 실행 기록 — 어디서·어떤 코드로·어떤 데이터로·몇 번째 시도로 나온 숫자인가.

.. code-block:: python

    with start_run("scalp84-flow", config, repo_root=ROOT,
                   data=DataSpec("2026-08-24", "2026-09-07", "train"), seed=84) as run:
        ...
        run.log_result({"mean_bp": -3.1, "n": 812})

진입 게이트(하나라도 걸리면 :class:`~.oos.RunRefused`, 파일은 안 쓴다):

1. simnode 가 아니다(:func:`~.host.require_backtest_host`).
2. ``repo_root`` 의 추적 파일에 커밋 안 된 변경이 있다
   (``allow_dirty=True`` 면 통과하되 기록에 남는다).
3. ``data`` 구간이 OOS 잠금에 걸린다(:func:`~.oos.check`, ``final`` 전달).

기록: ``<runs_root>/<label>/RUNS.jsonl`` 에 ``start``·``end`` 두 줄(append-only). 시행 수 원장
(:mod:`krx_quant_core.stats.trials`)도 같은 폴더의 ``TRIALS.jsonl`` 에 자동으로 적는다 — DSR 의 N 은
``run.n_trials``. 파일이 정본이고 Postgres 색인(:mod:`.runindex`)은 실패해도 실행을 막지 않는다.
"""

from __future__ import annotations

import json
import platform
import socket
import sys
import time
import traceback
import uuid
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Literal, cast

from krx_quant_core.market.session import now_kst
from krx_quant_core.stats.trials import append_text, config_fingerprint, count_trials, record_trial

from . import oos, runindex
from .gitstate import git_dirty, git_head, label_dir, resolve_trials_dir
from .host import require_backtest_host
from .oos import RunRefused
from .schemas import DataSpecRow, RunEndRow, RunRecord, RunStartRow

__all__ = ["DataSpec", "Run", "RunRefused", "read_runs", "start_run"]


@dataclass(frozen=True)
class DataSpec:
    """이 실행이 읽는 데이터 구간(ISO 날짜, 양끝 포함)과 용도 표시.

    Attributes:
        start: 구간 시작일(ISO).
        end: 구간 끝일(ISO).
        split: 용도 표시(``"train"`` 등).

    Args:
        start: 구간 시작일(ISO).
        end: 구간 끝일(ISO).
        split: 용도 표시.
    """

    start: str
    end: str
    split: str | None = None


@dataclass
class Run:
    """진행 중인 실행 하나(:func:`start_run` 이 준다).

    Attributes:
        label: 실행 label.
        run_id: 실행 id(uuid 앞 12자).
        dir: label 의 실행 기록 폴더.
        n_trials: 이 실행을 포함한 시행 원장의 distinct config 수.

    Args:
        label: 실행 label.
        run_id: 실행 id.
        dir: label 의 실행 기록 폴더.
        n_trials: 시행 원장의 distinct config 수.
        _result: 결과 지표 누적 dict(내부용).
    """

    label: str
    run_id: str
    dir: Path
    n_trials: int
    _result: dict[str, Any] = field(default_factory=dict)

    def log_result(self, result: dict[str, Any]) -> None:
        """결과 지표를 기록에 붙인다(여러 번 부르면 합쳐진다). 종료 행에 쓰인다.

        Args:
            result: 덧붙일 결과 지표.
        """
        self._result.update(result)


def _versions() -> dict[str, str]:
    """파이썬·주요 패키지 판(설치된 것만).

    Returns:
        이름 → 버전 문자열.
    """
    out = {"python": platform.python_version()}
    for dist in ("krx-quant-core", "numpy", "pandas", "numba"):
        try:
            out[dist.replace("-", "_")] = metadata.version(dist)
        except metadata.PackageNotFoundError:
            continue
    return out


def _jsonable(obj: Any) -> Any:
    """JSON 왕복으로 기록에 쓸 모양을 만든다(못 쓰는 값·키는 ``str``).

    ``default=str`` 은 dict 키에는 안 먹는다 — ``{np.int64(5): …}`` 결과 하나가 종료 행을 통째로
    잃게 하고 본문의 진짜 예외까지 가리므로, 그때만 키를 문자열로 바꾼다.

    Args:
        obj: 기록할 값.

    Returns:
        JSON 기본형으로만 된 값.
    """
    try:
        text = json.dumps(obj, default=str, ensure_ascii=False)
    except TypeError:
        text = json.dumps(_str_keys(obj), default=str, ensure_ascii=False)
    return json.loads(text)


def _str_keys(obj: Any) -> Any:
    """dict 키를 재귀로 ``str`` 로 바꾼다(값은 그대로)."""
    if isinstance(obj, dict):
        return {str(k): _str_keys(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [_str_keys(v) for v in obj]
    return obj


def _append(path: Path, row: RunStartRow | RunEndRow) -> None:
    """``RUNS.jsonl`` 에 한 줄 덧붙이고 색인에도 반영한다(색인 실패는 무시).

    Args:
        path: ``RUNS.jsonl`` 경로.
        row: 기록할 행.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    append_text(path, json.dumps(row, sort_keys=True, ensure_ascii=False, default=str) + "\n")
    runindex.upsert(cast("dict[str, Any]", row))  # TypedDict 행을 색인의 일반 dict 인자로


@contextmanager
def start_run(
    label: str,
    config: dict[str, Any],
    *,
    repo_root: Path | str,
    data: DataSpec | None = None,
    seed: int | None = None,
    final: bool = False,
    allow_dirty: bool = False,
    trials_dir: Path | str | None = None,
) -> Iterator[Run]:
    """게이트를 통과하면 기록을 시작하고 :class:`Run` 을 준다. 예외는 기록한 뒤 다시 던진다.

    ``trials_dir`` 는 시행 원장 폴더(기본 ``research/runs``). 이미 다른 곳(예 swing-it
    ``research/logs``)에 원장을 쌓아 온 레포는 그 경로를 넘겨야 DSR 의 N 이 이어진다.
    상대경로는 기록 루트(``KQC_RUNS_ROOT`` 또는 ``repo_root``) 기준
    (:func:`~.gitstate.resolve_trials_dir`).

    Args:
        label: 실행 label.
        config: 이 실행의 config(원장 지문에 쓴다).
        repo_root: 레포 루트.
        data: 읽을 데이터 구간(주면 OOS 잠금을 검사한다 — 없으면 검사할 구간을 몰라 건너뛴다).
        seed: 기록에 남길 시드.
        final: 사전등록된 최종 평가인지.
        allow_dirty: 작업 트리가 더러워도 실행을 허용할지.
        trials_dir: 시행 원장 폴더.

    Yields:
        진행 중인 :class:`Run`.

    Raises:
        RunRefused: simnode 가 아니거나, git 을 못 읽거나, 커밋 안 된 변경이 있을 때.
        TypeError: ``config`` 를 지문으로 만들 수 없을 때(OOS 를 소진하기 전에 멈춘다).

    Warns:
        OOSUndefinedWarning: ``final=True`` 인데 ``data`` 가 없어 OOS 잠금을 검사하지 못할 때.
    """
    repo_root = Path(repo_root)
    d = label_dir(repo_root, label)
    try:
        require_backtest_host()
    except RuntimeError as exc:
        raise RunRefused(str(exc)) from exc
    try:
        sha = git_head(repo_root)
        dirty = git_dirty(repo_root)
    except Exception as exc:
        raise RunRefused(f"{repo_root} is not a readable git repository: {exc}") from exc
    if dirty and not allow_dirty:
        raise RunRefused(
            f"{repo_root} has uncommitted changes to tracked files — commit first "
            "(results must map to a git sha), or pass allow_dirty=True for exploration"
        )
    run_id = uuid.uuid4().hex[:12]
    # FINAL.lock 을 쓰기 **전에** 지문을 낸다 — 못 쓰는 config(예: np.int64 키)가 잠금 뒤에
    # 터지면 본문은 돌지도 않았는데 OOS 만 소진된다.
    config_fingerprint(config)
    if data is None and final:
        warnings.warn(
            f"{label}: final=True without data — the OOS lock is not checked and nothing stops "
            "a second final run. Pass data=DataSpec(start, end).",
            oos.OOSUndefinedWarning,
            stacklevel=3,
        )
    if data is not None:
        oos.check(label, data.start, data.end, repo_root=repo_root, final=final, run_id=run_id)

    logs_dir = resolve_trials_dir(repo_root, trials_dir)
    record_trial(label, config, logs_dir=logs_dir)
    run = Run(label=label, run_id=run_id, dir=d, n_trials=count_trials(label, logs_dir=logs_dir))
    path = d / "RUNS.jsonl"
    start_row: RunStartRow = {
        "event": "start",
        "run_id": run_id,
        "label": label,
        "ts": now_kst().isoformat(),
        "host": socket.gethostname(),
        "repo": repo_root.resolve().name,
        "git_sha": sha,
        "dirty": dirty,
        "config": _jsonable(config),
        "fingerprint": config_fingerprint(config),
        "data": cast(DataSpecRow, asdict(data)) if data is not None else None,
        "seed": seed,
        "final": final,
        "n_trials": run.n_trials,
        "versions": _versions(),
        "argv": list(sys.argv),
    }
    _append(path, start_row)
    t0 = time.monotonic()
    status: Literal["ok", "failed"] = "ok"
    error: str | None = None
    try:
        yield run
    except BaseException as exc:
        status = "failed"
        error = "".join(traceback.format_exception_only(type(exc), exc)).strip()
        raise
    finally:
        _append(
            path,
            {
                "event": "end",
                "run_id": run_id,
                "label": label,
                "ts": now_kst().isoformat(),
                "status": status,
                "error": error,
                "duration_s": round(time.monotonic() - t0, 3),
                "result": _jsonable(run._result),
            },
        )


def read_runs(label: str, *, repo_root: Path | str) -> list[RunRecord]:
    """``start``·``end`` 행을 ``run_id`` 로 합친 실행 목록(시작 순, 끝 없으면 status None).

    Args:
        label: 실행 label.
        repo_root: 레포 루트.

    Returns:
        실행마다 합친 기록 dict 목록.
    """
    path = label_dir(repo_root, label) / "RUNS.jsonl"
    if not path.exists():
        return []
    merged: dict[str, RunRecord] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        rid = row.get("run_id")
        if not rid:
            continue
        m = merged.setdefault(rid, {"status": None})
        if row.get("event") == "start":
            m.update(cast(RunRecord, {k: v for k, v in row.items() if k != "event"}))
            m["started_at"] = row.get("ts")
        elif row.get("event") == "end":
            m.update(
                {
                    "status": row.get("status"),
                    "error": row.get("error"),
                    "duration_s": row.get("duration_s"),
                    "result": row.get("result"),
                    "ended_at": row.get("ts"),
                }
            )
    return list(merged.values())
