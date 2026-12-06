"""research.optuna_search — optuna TPE 로 config 공간을 탐색하고 모두 시행 원장에 적는다.

``optuna`` 는 선택 의존성이다(``pip install "krx-quant-core[opt]"``) — 설치 안 해도
나머지 패키지는 그대로 쓸 수 있어야 해서 이 모듈 최상위에서 import 하지 않는다.

.. code-block:: python

    def space(trial):
        return {"thr": trial.suggest_float("thr", 0.5, 0.9)}

    result = optuna_search(objective, space, label="scalp84-flow", repo_root=ROOT,
                            data=DataSpec("2026-08-24", "2026-09-07", "train"), n_trials=50)
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd

from krx_quant_core.research.sweep import SweepResult
from krx_quant_core.runtime.gitstate import resolve_trials_dir
from krx_quant_core.runtime.runs import DataSpec, start_run
from krx_quant_core.stats.trials import count_trials, record_trial

__all__ = ["optuna_search"]


def optuna_search(
    objective: Callable[[dict], dict],
    space: Callable[[Any], dict],
    *,
    label: str,
    repo_root: Path | str,
    data: DataSpec,
    n_trials: int,
    n_jobs: int = 1,
    direction: str = "maximize",
    metric: str = "score",
    seed: int = 0,
    allow_dirty: bool = False,
    trials_dir: Path | str | None = None,
) -> SweepResult:
    """``space(trial) -> config`` 로 TPE 탐색. 매 trial 을 시행 원장에 적는다(중복 제거는 원장 몫).

    ``space`` 가 뽑은 config 로 ``objective(cfg)`` 를 돌리고 ``objective(cfg)[metric]`` 을
    optuna 가 최적화할 값으로 준다. ``TPESampler(seed=seed)`` 로 재현성을 고정한다.

    objective 가 ``metric`` 키 없는 dict 를 돌려주면 그 trial 은 ``error`` 행(값 NaN)이다 —
    ``KeyError`` 로 study 전체가 죽지 않게. ``trials_dir`` 는 :func:`~.sweep.run_sweep` 과
    같다(swing-it 처럼 원장이 ``research/logs`` 에 있는 레포).

    Args:
        objective: config dict 를 받아 지표 dict 를 돌려주는 목적 함수.
        space: optuna ``trial`` 을 받아 config dict 를 뽑는 함수.
        label: 시행 원장·run 기록에 쓰는 스윕 이름.
        repo_root: 실행 기록을 남길 레포 루트.
        data: 이 스윕이 쓴 데이터 구간 명세.
        n_trials: optuna 가 돌릴 trial 수.
        n_jobs: optuna ``study.optimize`` 병렬 작업 수.
        direction: ``"maximize"`` 또는 ``"minimize"``.
        metric: objective 결과에서 최적화할 키.
        seed: ``TPESampler`` 와 run 기록에 쓰는 시드.
        allow_dirty: 작업 트리가 더러워도 실행을 허용할지.
        trials_dir: 시행 원장 디렉터리. ``None`` 이면 기본 위치.

    Returns:
        trial 별 행 프레임·원장 시행 수·config 키를 담은 :class:`SweepResult`.

    Raises:
        ImportError: optuna 가 설치돼 있지 않을 때.
    """
    try:
        import optuna
    except ImportError as exc:
        raise ImportError('pip install "krx-quant-core[opt]"') from exc

    repo_root = Path(repo_root)
    logs_dir = resolve_trials_dir(repo_root, trials_dir)
    rows: list[dict[str, Any]] = []
    config_keys: list[str] = []

    def _objective(trial: Any) -> float:
        """trial 하나를 원장에 적고 objective 를 돌려 최적화 값을 돌려준다.

        Args:
            trial: optuna ``Trial`` 객체.

        Returns:
            ``metrics[metric]`` 값. 실패하거나 키가 없으면 NaN.
        """
        cfg = space(trial)
        if not config_keys:
            config_keys.extend(cfg.keys())
        record_trial(label, cfg, logs_dir=logs_dir)
        try:
            metrics = objective(cfg)
        except Exception as exc:  # 의도적 광범위 except — 한 config 가 죽어도 study 는 계속 돈다
            rows.append({**cfg, "error": repr(exc)})
            return float("nan")  # optuna 가 이 trial 을 FAIL 로 표시하고 다음으로 넘어간다
        if metric not in metrics:
            rows.append({**cfg, **metrics, "error": f"objective 결과에 metric {metric!r} 없음"})
            return float("nan")
        rows.append({**cfg, **metrics})
        return metrics[metric]

    sweep_config = {
        "n_trials": n_trials,
        "direction": direction,
        "metric": metric,
        "seed": seed,
    }
    sampler = optuna.samplers.TPESampler(seed=seed)
    study = optuna.create_study(direction=direction, sampler=sampler)
    with start_run(
        label,
        sweep_config,
        repo_root=repo_root,
        data=data,
        seed=seed,
        allow_dirty=allow_dirty,
        trials_dir=trials_dir,
    ) as run:
        study.optimize(_objective, n_trials=n_trials, n_jobs=n_jobs)
        n_trials_recorded = count_trials(label, logs_dir=logs_dir)
        run.log_result({"n": len(rows), "n_trials": n_trials_recorded})

    frame = pd.DataFrame(rows)
    return SweepResult(
        frame=frame, n_trials=n_trials_recorded, label=label, config_keys=tuple(config_keys)
    )
