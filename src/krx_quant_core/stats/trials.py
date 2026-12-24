"""다중검정 원장 — 한 알파에 **실제로 시도한 config 수**를 세는 장치.

swing-it ``diagnostics/trials.py`` 에서 옮겼다. 원본은 원장 위치를 레포 루트
기준 ``research/logs`` 로 추정했는데(``_repo_root()``), 설치된 패키지 안에서는 그
추정이 site-packages 를 가리키게 된다. 그래서 **``logs_dir`` 을 필수 인자로 바꿨다** —
원장이 어느 레포의 어느 폴더에 쌓이는지는 소비자가 정한다. 나머지 동작(지문·중복
제거·손상 줄 무시·JSONL 형식)은 한 글자도 바꾸지 않았다.

Deflated Sharpe / t-haircut 은 시행 수 ``N`` 을 입력으로 받는다. 그 N 을 사람이 손으로
적으면 규율이 아니라 부탁이 된다 — 첫 config 가 죽고 조용히 두 번째를 돌려도 아무도
못 잡는다. 그래서 게이트를 통과시킬 때마다 config 를 원장에 적고, N 은 원장에서 읽는다.

- **config 지문으로 중복 제거.** 같은 config 를 재실행해도 N 이 늘지 않는다 —
  시행은 "다르게 시도한 횟수"지 "실행 횟수"가 아니다.
- **append-only JSONL.** 사람이 읽을 수 있고, git 이력이 증인이 된다.

원장 파일: ``<logs_dir>/<label>/TRIALS.jsonl``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from .schemas import TrialRow

__all__ = [
    "LEDGER_NAME",
    "config_fingerprint",
    "count_trials",
    "ledger_path",
    "read_trials",
    "record_trial",
    "record_trials",
]

LEDGER_NAME = "TRIALS.jsonl"
# config 지문 길이(sha1 16진 앞자리 수) — 원장에 쌓인 지문과 맞물리므로 바꾸지 않는다
_FINGERPRINT_HEX = 16


def ledger_path(label: str, *, logs_dir: Path | str) -> Path:
    """``<logs_dir>/<label>/TRIALS.jsonl`` 경로 (파일이 없어도 경로만 반환).

    Args:
        label: 알파 라벨(하위 폴더 이름).
        logs_dir: 원장을 쌓을 루트 폴더.

    Returns:
        원장 파일 경로.
    """
    return Path(logs_dir) / label / LEDGER_NAME


def config_fingerprint(config: dict) -> str:
    """config 의 안정적 지문(sha1 앞 16자). 키 순서에 흔들리지 않게 정규화한다.

    Args:
        config: 지문을 낼 config dict.

    Returns:
        16자 16진 문자열 지문.
    """
    payload = json.dumps(config, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:_FINGERPRINT_HEX]


def record_trial(label: str, config: dict, *, logs_dir: Path | str,
                 note: str | None = None) -> str:
    """config 를 원장에 append 하고 지문을 반환. 같은 지문이 이미 있으면 다시 안 적는다.

    Args:
        label: 알파 라벨.
        config: 기록할 config dict.
        logs_dir: 원장 루트 폴더.
        note: 함께 적을 메모.

    Returns:
        config 지문.
    """
    return record_trials(label, [config], logs_dir=logs_dir, note=note)[0]


def record_trials(
    label: str,
    configs: Sequence[dict],
    *,
    logs_dir: Path | str,
    note: str | None = None,
) -> list[str]:
    """여러 config 를 원장에 한 번에 append 하고 각 지문 목록을 순서대로 반환한다.

    Args:
        label: 알파 라벨.
        configs: 기록할 config dict 들.
        logs_dir: 원장 루트 폴더.
        note: 새로 적는 행에 붙일 메모.

    Returns:
        ``configs`` 순서의 지문 목록(이미 있던 지문 포함).
    """
    if not configs:
        return []
    path = ledger_path(label, logs_dir=logs_dir)
    seen = _fingerprints(path)
    fps: list[str] = []
    lines: list[str] = []
    for cfg in configs:
        fp = config_fingerprint(cfg)
        fps.append(fp)
        if fp in seen:
            continue
        seen.add(fp)
        row: TrialRow = {"fingerprint": fp, "config": cfg}
        if note:
            row["note"] = note
        # default=str — 지문(config_fingerprint)과 같은 규칙. 없으면 np.int64·date 가
        # 든 config 가 TypeError 를 내고, start_run(final=True) 은 FINAL.lock 을
        # 쓴 뒤라 OOS 만 소진된다. 지금 직렬화되는 행은 바이트 그대로다.
        lines.append(json.dumps(row, sort_keys=True, ensure_ascii=False, default=str) + "\n")
    if lines:
        path.parent.mkdir(parents=True, exist_ok=True)
        append_text(path, "".join(lines))
    return fps


def append_text(path: Path, text: str) -> None:
    """JSONL 에 덧붙인다. 앞 쓰기가 개행 없이 끊겼으면 개행부터 넣는다.

    그대로 이어 쓰면 온전한 새 행까지 깨진 줄에 붙어 읽을 때 함께 버려진다 — 시행 원장이면
    DSR 의 N 이 줄어든다.

    Args:
        path: 덧붙일 파일.
        text: 개행으로 끝나는 내용.
    """
    with path.open("a+b") as fh:
        size = fh.seek(0, 2)
        if size:
            fh.seek(size - 1)
            if fh.read(1) != b"\n":
                text = "\n" + text
        fh.write(text.encode("utf-8"))


def _fingerprints(path: Path) -> set[str]:
    """원장에 적힌 지문 집합. 손상된 줄은 건너뛴다.

    JSON 이지만 객체(dict)가 아닌 줄(``[1, 2]``·``"x"``)도 손상된 줄로 본다 — 예전엔
    ``row["fingerprint"]`` 가 ``TypeError`` 를 내 원장 전체를 못 읽었다(AUDIT L2).

    Args:
        path: 원장 파일 경로.

    Returns:
        지문 집합. 원장이 없으면 빈 집합.
    """
    if not path.exists():
        return set()
    out: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # 손상된 줄은 세지 않는다(원장을 못 읽는 게 더 나쁘다)
        if not isinstance(row, dict) or "fingerprint" not in row:
            continue
        try:
            out.add(row["fingerprint"])
        except TypeError:
            continue  # 해시 못 하는 지문(list·dict)도 손상된 줄이다
    return out


def count_trials(label: str, *, logs_dir: Path | str) -> int:
    """이 알파에 기록된 **서로 다른** config 수. 원장이 없으면 0.

    Args:
        label: 알파 라벨.
        logs_dir: 원장 루트 폴더.

    Returns:
        서로 다른 지문 수.
    """
    return len(_fingerprints(ledger_path(label, logs_dir=logs_dir)))


def read_trials(label: str, *, logs_dir: Path | str) -> list[TrialRow]:
    """원장 전체를 순서대로 반환(사람이 읽거나 문서에 싣기 위한 것).

    줄 모양은 :func:`record_trials` 가 쓰는 :class:`~.schemas.TrialRow` 다. 읽을 때 모양을
    검사하지는 않는다 — JSON 으로 못 읽는 줄만 건너뛴다.

    Args:
        label: 알파 라벨.
        logs_dir: 원장 루트 폴더.

    Returns:
        원장 행(:class:`~.schemas.TrialRow`) 목록. 원장이 없으면 빈 목록.
    """
    path = ledger_path(label, logs_dir=logs_dir)
    if not path.exists():
        return []
    rows: list[TrialRow] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows
