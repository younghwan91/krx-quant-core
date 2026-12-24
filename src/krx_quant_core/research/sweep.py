"""research.run_sweep — config 리스트를 병렬로 돌리고 모두 시행 원장에 적는다.

.. code-block:: python

    configs = grid(thr=[0.6, 0.7, 0.8], hold=[300, 600])
    result = run_sweep(objective, configs, label="scalp84-flow", repo_root=ROOT,
                        data=DataSpec("2026-08-24", "2026-09-07", "train"))
    result.best("score", returns_key="returns")

``objective`` 는 **모듈 최상위 함수**여야 한다 — ``ProcessPoolExecutor`` 로 자식 프로세스에
피클해서 보낸다(중첩 함수·람다는 피클 안 됨). 스윕 전체를 :func:`~.runtime.start_run`
한 번으로 감싸고, 그 안에서 **모든** config 를 원장에 적는다 — 몇 개를 실제로 돌렸든
DSR 의 N 은 "시도한 서로 다른 config 수"를 반영해야 하기 때문이다(사람이 세면 부탁이지
규율이 아니다).

캐시: 같은 git sha·같은 데이터 구간·같은 objective(``모듈.qualname`` + 그 소스 파일 내용)·
같은 config 면 이전 결과를 그대로 쓴다(재실행 방지). 코드나 데이터가 바뀌면 키가 바뀌어 다시
계산한다. 소스 파일을 키에 넣는 이유는 git 이 추적하지 않는 스크립트의 수정은 sha 에도 dirty
판정에도 안 잡히고, 스크립트마다 objective 이름이 ``__main__.objective`` 로 같기 때문이다. 소스를
못 읽으면 캐시를 끈다. objective 가 import 하는 **추적 안 된 다른 모듈**의 수정은 잡지 못한다.

- **dirty 트리면 캐시를 통째로 끈다**(읽기·쓰기 모두). 스윕 시작 때 ``git_dirty`` 를 본다.
  커밋 안 된 변경은 sha 에 안 잡혀, 읽으면 옛 코드 결과를 새 코드 결과로 믿고 쓰면 다음
  깨끗한 실행이 그 결과를 믿는다.
- 지표는 JSON 으로 저장한다. numpy 스칼라는 ``.item()``, 배열은 ``list`` 로 재귀 변환하고
  그 밖에 JSON 으로 못 쓰는 값은 ``TypeError`` — 예전 ``default=str`` 은 배열을 문자열로
  바꿔 캐시 적중 때 조용히 다른 타입을 돌려줬다. 캐시가 켜져 있으면 첫 실행도 변환된
  지표를 돌려준다(적중·미적중 결과 모양이 같게).
- 쓰기는 임시 파일 + ``os.replace`` 로 원자적이다. 읽을 수 없는(손상된) 캐시 파일은 miss 로
  보고 다시 계산해 덮어쓴다.
"""

from __future__ import annotations

import hashlib
import inspect
import itertools
import json
import multiprocessing
import os
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from multiprocessing.context import BaseContext
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from krx_quant_core.config import DEFAULT_MAX_JOBS, cache_root, max_jobs_cap
from krx_quant_core.runtime.gitstate import git_dirty, git_head, resolve_trials_dir
from krx_quant_core.runtime.runs import DataSpec, start_run
from krx_quant_core.stats.sharpe import deflated_sharpe_from_sample
from krx_quant_core.stats.trials import config_fingerprint, count_trials, record_trials

__all__ = ["SweepResult", "grid", "run_sweep"]

#: ``$KQC_MAX_JOBS`` 가 없을 때의 병렬 상한(14). 정의는 :mod:`krx_quant_core.config`.
_DEFAULT_MAX_JOBS = DEFAULT_MAX_JOBS


def grid(**axes: Sequence[Any]) -> list[dict[str, Any]]:
    """``axes`` 의 데카르트 곱을 config 리스트로. 키 순서는 넘긴 순서 그대로 고정.

    Args:
        **axes: 키 이름 → 그 키가 가질 값 목록.

    Returns:
        모든 조합의 config dict 리스트.
    """
    keys = list(axes.keys())
    values = [axes[k] for k in keys]
    return [dict(zip(keys, combo, strict=True)) for combo in itertools.product(*values)]


def _default_n_jobs() -> int:
    """기본 병렬 작업 수(CPU 수 - 2, ``KQC_MAX_JOBS`` 상한, 최소 1).

    Returns:
        병렬 작업 수.
    """
    # 모듈 전역 _DEFAULT_MAX_JOBS 를 부를 때 넘긴다 — 예전처럼 그 값을 바꾸면 따라간다.
    cap = max_jobs_cap(default=_DEFAULT_MAX_JOBS)
    return max(1, min((os.cpu_count() or 2) - 2, cap))


def _objective_id(objective: Callable[[dict], dict]) -> str | None:
    """캐시 키에 쓰는 objective 식별자(``모듈.qualname`` + 소스 파일 해시).

    Args:
        objective: 스윕 목적 함수.

    Returns:
        ``"모듈.qualname@sha256"`` 문자열. 소스 파일을 못 읽으면 None(캐시를 쓰지 않는다).
    """
    try:
        source = inspect.getsourcefile(objective)
        digest = hashlib.sha256(Path(source).read_bytes()).hexdigest() if source else None
    except (OSError, TypeError):
        digest = None
    if digest is None:
        return None
    return f"{objective.__module__}.{objective.__qualname__}@{digest}"


def _cache_key(git_sha: str, data: DataSpec, cfg: dict[str, Any], objective_id: str) -> str:
    """git sha·데이터 구간·config·objective 로 캐시 키(sha256 hex)를 만든다.

    Args:
        git_sha: 스윕 시작 때의 HEAD sha.
        data: 데이터 구간 명세.
        cfg: config dict.
        objective_id: :func:`_objective_id` 결과.

    Returns:
        sha256 hex 문자열.
    """
    payload = json.dumps(
        [git_sha, asdict(data), config_fingerprint(cfg), objective_id],
        default=str,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _jsonable(value: Any, path: str = "metrics") -> Any:
    """지표를 JSON 기본형으로 재귀 변환한다. 못 바꾸는 타입은 ``TypeError``(경로 포함).

    Args:
        value: 변환할 값.
        path: 오류 메시지에 쓰는 현재 위치 경로.

    Returns:
        JSON 으로 쓸 수 있는 값(None·str·bool·int·float·dict·list).

    Raises:
        TypeError: dict 키가 str 이 아니거나 변환할 수 없는 타입일 때.
    """
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist(), path)
    if isinstance(value, np.generic):
        return _jsonable(value.item(), path)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(f"{path}: JSON 캐시 키는 str 이어야 한다: {k!r}")
            out[k] = _jsonable(v, f"{path}[{k!r}]")
        return out
    if isinstance(value, list | tuple):
        return [_jsonable(v, f"{path}[{i}]") for i, v in enumerate(value)]
    raise TypeError(f"{path}: JSON 캐시에 쓸 수 없는 타입 {type(value).__name__}")


def _read_cache(path: Path) -> dict[str, Any] | None:
    """캐시 파일을 읽는다. 없거나 손상됐으면 miss(``None``).

    Args:
        path: 캐시 JSON 파일 경로.

    Returns:
        저장된 지표 dict, 또는 miss 면 ``None``.
    """
    try:
        metrics = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None  # 없음·손상 → miss
    return metrics if isinstance(metrics, dict) else None


def _write_cache(path: Path, metrics: dict[str, Any]) -> None:
    """지표를 임시 파일 + ``os.replace`` 로 원자적으로 캐시에 쓴다.

    Args:
        path: 캐시 JSON 파일 경로.
        metrics: JSON 으로 쓸 수 있는 지표 dict.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(metrics, ensure_ascii=False))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _run_one(
    objective: Callable[[dict], dict],
    cfg: dict[str, Any],
    *,
    git_sha: str,
    data: DataSpec,
    cache_dir: Path | None,
    objective_id: str | None,
) -> dict[str, Any]:
    """한 config 를 돈다(캐시 조회 → 없으면 objective 실행 → 캐시 기록). 행 하나를 반환.

    ``ProcessPoolExecutor`` 자식 프로세스에서 그대로 실행되므로 예외를 여기서 잡아
    ``dict`` 로 바꿔 돌려준다 — 임의 예외 객체는 피클이 안 될 수 있어 부모로 못 넘긴다.

    Args:
        objective: config dict 를 받아 지표 dict 를 돌려주는 목적 함수.
        cfg: 이번에 돌릴 config.
        git_sha: 캐시 키에 쓰는 HEAD sha.
        data: 캐시 키에 쓰는 데이터 구간 명세.
        cache_dir: 캐시 디렉터리. ``None`` 이면 캐시를 쓰지 않는다.
        objective_id: 부모가 한 번 낸 :func:`_objective_id`. ``None`` 이면 캐시를 쓰지 않는다.

    Returns:
        config 열 + 지표 열(실패면 ``error`` 열)을 합친 행 dict.
    """
    cache_path = None
    if cache_dir is not None and objective_id is not None:
        key = _cache_key(git_sha, data, cfg, objective_id)
        cache_path = cache_dir / f"{key}.json"
        cached = _read_cache(cache_path)
        if cached is not None:
            return {**cfg, **cached}
    try:
        metrics = objective(cfg)
    except Exception as exc:  # 의도적 광범위 except — 행으로 격리하고 스윕은 계속
        return {**cfg, "error": repr(exc)}
    if cache_path is not None:
        # 변환 실패(TypeError)는 행으로 삼키지 않는다 — objective 반환 모양의 버그다.
        metrics = _jsonable(metrics)
        _write_cache(cache_path, metrics)
    return {**cfg, **metrics}


@dataclass
class SweepResult:
    """스윕 결과 — config 열 + 지표 열을 가진 ``frame``, 원장에 쌓인 distinct config 수.

    ``n_trials`` = 서로 다른 개별 config 수 **+ 1**. ``start_run`` 이 스윕을 감쌀 때 자기
    자신의 요약 config(``{"sweep_n":..., "configs_fp":..., "seed":...}``)를 같은 label 의
    원장에 한 행으로 적기 때문이다(``runs.py`` 는 항상 그렇게 동작 — 바꾸지 않았다). 같은
    스윕(같은 configs·seed)을 다시 돌리면 그 요약 행은 지문이 같아 중복 집계되지 않는다.
    DSR 관점에서는 "이 config 조합을 시도해보기로 한 결정" 자체도 한 번의 시행으로 세는
    셈이라 보수적이다(N 을 부풀리는 쪽) — 깎는 쪽보다 안전하다.

    Attributes:
        frame: config 열 + 지표 열을 가진 결과 프레임.
        n_trials: 원장에 쌓인 distinct config 수(요약 행 포함).
        label: 스윕 이름.
        config_keys: ``best()`` 가 ``"config"`` 를 재구성할 때 쓰는 키 목록.

    Args:
        frame: config 열 + 지표 열을 가진 결과 프레임.
        n_trials: 원장에 쌓인 distinct config 수(요약 행 포함).
        label: 스윕 이름.
        config_keys: ``best()`` 가 ``"config"`` 를 재구성할 때 쓰는 키 목록.
    """

    frame: pd.DataFrame
    n_trials: int
    label: str
    config_keys: tuple[str, ...] = ()
    """``best()`` 가 행에서 ``"config"`` 서브딕트를 재구성할 때 쓰는 키 목록. 스윕의 첫
    config(``configs[0]``)의 키를 그대로 쓴다 — 모든 config 가 같은 키 집합이라는 가정이다
    (:func:`grid` 나 통상적 ``optuna`` ``space()`` 는 이 가정을 지킨다). config 마다 키가
    다른 이형(heterogeneous) 스윕을 직접 만드는 소비자는 이 가정이 깨질 수 있다."""

    def best(
        self, metric: str, *, returns_key: str | None = None, maximize: bool = True
    ) -> dict[str, Any]:
        """``metric`` 이 가장 좋은(기본 최대) 행. 실패 행(``error``·지표 NaN)은 후보에서 뺀다.

        ``returns_key`` 를 주면 그 열(수익 배열)로 :func:`deflated_sharpe_from_sample` 을
        ``n_trials=self.n_trials`` 로 같이 돌려준다 — 판정은 안 한다, 숫자만 붙인다.

        Args:
            metric: 고를 기준 지표 열 이름.
            returns_key: 수익 배열이 든 열 이름. 주면 ``dsr`` 을 계산한다.
            maximize: ``True`` 면 최대, ``False`` 면 최소인 행을 고른다.

        Returns:
            ``{"config": ..., metric: 값, "dsr": DSR 결과 또는 None}``.

        Raises:
            KeyError: ``metric`` 열이 프레임에 없을 때.
            ValueError: ``metric`` 값이 있는 성공 행이 하나도 없을 때.
        """
        df = self.frame
        if metric not in df.columns:
            raise KeyError(f"'{metric}' not in sweep frame columns: {list(df.columns)}")
        candidates = df[df[metric].notna()]
        if candidates.empty:
            raise ValueError(f"no successful trial has a value for metric '{metric}'")
        idx = candidates[metric].idxmax() if maximize else candidates[metric].idxmin()
        row = candidates.loc[idx]
        cfg = {k: row[k] for k in self.config_keys if k in row}
        out: dict[str, Any] = {"config": cfg, metric: row[metric], "dsr": None}
        if returns_key is not None:
            out["dsr"] = deflated_sharpe_from_sample(np.asarray(row[returns_key]), self.n_trials)
        return out


def run_sweep(
    objective: Callable[[dict], dict],
    configs: Sequence[dict[str, Any]],
    *,
    label: str,
    repo_root: Path | str,
    data: DataSpec,
    n_jobs: int | None = None,
    cache: bool = True,
    seed: int = 0,
    allow_dirty: bool = False,
    trials_dir: Path | str | None = None,
    mp_context: str | BaseContext | None = None,
) -> SweepResult:
    """``configs`` 를 (병렬로) 돌리고 결과를 ``SweepResult`` 로 묶는다.

    ``trials_dir`` 는 :func:`~.runs.start_run` 이 쓰는 것과 **같은 경로 계산**을 쓴다
    (:func:`~.gitstate.resolve_trials_dir`) — 아니면 개별 config 원장 기록이 ``start_run``
    이 세는 폴더와 어긋나 ``count_trials`` 가 스윕 config 를 놓친다.

    반환된 ``SweepResult.n_trials`` = ``len(configs)`` 의 distinct 개수 **+ 1** —
    ``start_run`` 자신이 스윕 요약 config 를 같은 label 원장에 한 행 적기 때문이다
    (자세한 설명은 :class:`SweepResult` 참고). ``SweepResult.config_keys`` 는
    ``configs[0]`` 의 키를 그대로 쓰므로, ``best()`` 가 재구성하는 ``"config"`` 는
    모든 config 가 같은 키 집합이라는 가정 위에 있다.

    Args:
        objective: config dict 를 받아 지표 dict 를 돌려주는 모듈 최상위 함수.
        configs: 돌릴 config 목록.
        label: 시행 원장·run 기록에 쓰는 스윕 이름.
        repo_root: 실행 기록을 남길 레포 루트.
        data: 이 스윕이 쓴 데이터 구간 명세.
        n_jobs: 병렬 작업 수. ``None`` 이면 CPU 수에서 정한다.
        cache: 결과 캐시를 쓸지(dirty 트리면 무시하고 끈다).
        seed: run 기록에 쓰는 시드.
        allow_dirty: 작업 트리가 더러워도 실행을 허용할지.
        trials_dir: 시행 원장 디렉터리. ``None`` 이면 기본 위치.
        mp_context: 워커 시작 방식 — ``"spawn"``·``"forkserver"``·``"fork"`` 또는
            ``multiprocessing`` 컨텍스트. ``None``(기본)은 예전처럼 ``ProcessPoolExecutor`` 기본값
            (리눅스 3.13 이하는 ``fork``)이다. 부모가 numba 스레드·BLAS·DB 연결을 쥔 뒤라면
            ``"spawn"`` 을 권한다(``EvoPool`` 과 같다 — ``fork`` 는 교착할 수 있고 3.12+ 는
            경고한다, 감사 L8). ``spawn`` 은 objective 가 모듈 최상위 함수이고 그 모듈을 다시
            import 할 수 있어야 한다(스크립트면 ``if __name__ == "__main__":`` 가드).

    Returns:
        config 별 행 프레임·원장 시행 수·config 키를 담은 :class:`SweepResult`.
    """
    repo_root = Path(repo_root)
    configs = list(configs)
    if n_jobs is None:
        n_jobs = _default_n_jobs()
    ctx = multiprocessing.get_context(mp_context) if isinstance(mp_context, str) else mp_context
    logs_dir = resolve_trials_dir(repo_root, trials_dir)
    cache_dir = None
    # dirty 트리면 캐시를 읽지도 쓰지도 않는다 — 모듈 docstring 참고.
    if cache and not git_dirty(repo_root):
        cache_dir = cache_root() / label

    sweep_config = {
        "sweep_n": len(configs),
        "configs_fp": config_fingerprint({"c": configs}),
        "seed": seed,
    }
    with start_run(
        label,
        sweep_config,
        repo_root=repo_root,
        data=data,
        seed=seed,
        allow_dirty=allow_dirty,
        trials_dir=trials_dir,
    ) as run:
        record_trials(label, configs, logs_dir=logs_dir)

        git_sha = git_head(repo_root)
        # 부모에서 한 번만 낸다 — 도는 중에 파일을 고쳐도 한 스윕의 키는 하나다.
        shared: dict[str, Any] = {
            "git_sha": git_sha,
            "data": data,
            "cache_dir": cache_dir,
            "objective_id": _objective_id(objective) if cache_dir is not None else None,
        }
        if n_jobs == 1 or len(configs) <= 1:
            rows = [
                _run_one(objective, cfg, **shared) for cfg in configs
            ]
        else:
            with ProcessPoolExecutor(max_workers=n_jobs, mp_context=ctx) as pool:
                futures = [pool.submit(_run_one, objective, cfg, **shared) for cfg in configs]
                try:
                    rows = [fut.result() for fut in futures]
                except BaseException:
                    # 치명 오류·Ctrl-C — 남은 config 를 다 돌고 나서야 알리지 않는다.
                    pool.shutdown(wait=True, cancel_futures=True)
                    raise

        n_trials = count_trials(label, logs_dir=logs_dir)
        errors = sum(1 for row in rows if "error" in row)
        run.log_result({"n": len(rows), "errors": errors, "n_trials": n_trials})

    frame = pd.DataFrame(rows)
    config_keys = tuple(configs[0].keys()) if configs else ()
    return SweepResult(frame=frame, n_trials=n_trials, label=label, config_keys=config_keys)
