"""실행 기록이 쓰는 git 상태·기록 경로 헬퍼.

기록 루트는 ``KQC_RUNS_ROOT`` 환경변수가 있으면 그 경로, 없으면 ``repo_root`` 다. ``kqc run`` 은
코드를 simnode 의 일회용 worktree 에서 돌리면서 기록은 원래 체크아웃에 남기려고 이 변수를 넘긴다.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .. import config

__all__ = [
    "git_dirty",
    "git_head",
    "label_dir",
    "resolve_trials_dir",
    "runs_root",
    "validate_label",
]

_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def validate_label(label: str) -> str:
    """label 은 디렉터리 이름이 된다 — 경로 조작 문자를 막는다.

    Args:
        label: 실행 label.

    Returns:
        검사를 통과한 ``label`` 그대로.

    Raises:
        ValueError: 허용 문자 밖이거나 ``..`` 를 담을 때.
    """
    if not _LABEL.match(label) or ".." in label:
        raise ValueError(f"invalid run label: {label!r} (letters, digits, . _ - only)")
    return label


def _git(repo: Path, *args: str) -> str:
    """``git -C repo <args>`` 를 돌려 stdout 을 돌려준다(실패하면 예외).

    Args:
        repo: git 작업 트리.
        *args: git 하위 명령과 인자.

    Returns:
        git 의 표준 출력.
    """
    out = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    )
    return out.stdout


def git_head(repo: Path | str) -> str:
    """HEAD 커밋 sha(40자).

    Args:
        repo: git 작업 트리.

    Returns:
        HEAD 커밋 sha.
    """
    return _git(Path(repo), "rev-parse", "HEAD").strip()


def git_dirty(repo: Path | str) -> bool:
    """추적 중인 파일에 커밋 안 된 변경이 있나.

    추적 안 되는 새 파일과 ``research/runs``(실행 기록 자신 — 실행할 때마다 append 된다)는 무시한다.

    Args:
        repo: git 작업 트리.

    Returns:
        커밋 안 된 변경이 있으면 ``True``.
    """
    out = _git(
        Path(repo),
        "status",
        "--porcelain",
        "--untracked-files=no",
        "--",
        ".",
        ":(exclude)research/runs",
    )
    return bool(out.strip())


def runs_root(repo_root: Path | str) -> Path:
    """실행 기록 루트(``KQC_RUNS_ROOT`` 또는 ``repo_root``)의 ``research/runs``.

    Args:
        repo_root: 레포 루트.

    Returns:
        ``<기록 루트>/research/runs`` 경로.
    """
    return _records_base(repo_root) / "research" / "runs"


def _records_base(repo_root: Path | str) -> Path:
    """기록 루트 — ``KQC_RUNS_ROOT`` 가 있으면 그 경로, 없으면 ``repo_root``.

    Args:
        repo_root: 레포 루트.

    Returns:
        기록 루트 경로.
    """
    # 빈 문자열이면 repo_root 로 돌아간다. ``~`` 는 확장하지 않는다(예전 그대로).
    return Path(config.runs_root_override() or str(repo_root))


def label_dir(repo_root: Path | str, label: str) -> Path:
    """label 하나의 실행 기록 폴더.

    Args:
        repo_root: 레포 루트.
        label: 실행 label(검사한다).

    Returns:
        ``<runs_root>/<label>`` 경로.
    """
    return runs_root(repo_root) / validate_label(label)


def resolve_trials_dir(repo_root: Path | str, trials_dir: Path | str | None) -> Path:
    """시행 원장 폴더 경로 — :func:`~.runs.start_run` 이 쓰는 계산을 그대로 재사용한다.

    ``run_sweep``·``optuna_search`` 도 개별 config 를 같은 폴더의 ``TRIALS.jsonl`` 에
    적어야 ``count_trials`` 가 스윕 config 를 본다. 계산이 두 군데서 갈라지면 N 이
    조용히 틀어진다 — 그래서 한 곳에만 둔다.

    상대 경로는 :func:`runs_root` 와 같은 기록 루트(``KQC_RUNS_ROOT`` 또는 ``repo_root``) 기준으로
    푼다. ``kqc run`` 은 일회용 worktree 에서 돌면서 ``KQC_RUNS_ROOT`` 로 원래 체크아웃을 넘긴다 —
    상대 경로를 ``repo_root`` 기준으로 풀면 원장이 worktree 에 쌓였다가 사라져 DSR 의 N 이 준다
    (AUDIT D14). 변수가 없으면 기록 루트가 곧 ``repo_root`` 라 경로가 예전과 같다.

    Args:
        repo_root: 레포 루트.
        trials_dir: 원장 폴더. ``None`` 이면 :func:`runs_root`, 상대 경로면 기록 루트 기준.

    Returns:
        시행 원장 폴더 경로.
    """
    if trials_dir is None:
        return runs_root(repo_root)
    d = Path(trials_dir)
    if not d.is_absolute():
        d = _records_base(repo_root) / d
    return d
