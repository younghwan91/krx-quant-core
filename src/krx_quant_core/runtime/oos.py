"""OOS(표본 외) 구간 하드 잠금.

사전등록 규율을 부탁이 아니라 게이트로 만든다. label 마다 파일 셋이 git 에 남는다:

- ``OOS.json`` — 잠근 구간. 한 번 정하면 못 옮긴다(옮기려면 새 label).
- ``PREREG.lock`` — 사전등록 문서의 sha256. 잠근 뒤 문서를 고치면 최종 평가가 거부된다.
- ``FINAL.lock`` — 최종 평가를 **시작한** 기록. 평가가 중간에 죽어도 다시 못 돌린다(재시도가 곧
  OOS 를 두 번 보는 것이라서). 되돌리려면 사람이 git 에서 지우고, 그 커밋이 흔적으로 남는다.

규칙(:func:`check`): 정의 없음·안 겹침 → 통과. 겹침 + 비final → :class:`OOSLocked`.
겹침 + final → PREREG 잠금 있고 문서 해시 그대로이고 FINAL 없음일 때만 통과, 통과 즉시 FINAL 작성.
구간 경계일은 겹침으로 친다(양끝 포함).

정의 없음 + final 은 지금은 통과하되 :class:`OOSUndefinedWarning` 을 낸다(AUDIT D15).
label 오타 하나로 최종 평가가 사전등록 확인 없이 몇 번이든 도는 구멍이라,
**다음 minor 릴리스(v0.11.0)에서 거부**(:class:`RunRefused`)로 바꾼다. 경고를 한 릴리스
먼저 내는 건 지금 통과하는 소비 레포 실행을 바로 깨지 않기 위해서다.

잠금 파일(``OOS.json``·``PREREG.lock``·``FINAL.lock``)은 ``O_EXCL`` 로 만든다 — 동시에 두 실행이
만들려 해도 하나만 이기고 다른 하나는 :class:`RunRefused` 다(AUDIT L6).
"""

from __future__ import annotations

import hashlib
import json
import warnings
from datetime import date
from pathlib import Path

from krx_quant_core.market.session import now_kst

from .gitstate import git_head, label_dir
from .schemas import FinalLock, OOSDefinition, PreregLock

__all__ = [
    "OOSLocked",
    "OOSUndefinedWarning",
    "RunRefused",
    "check",
    "define_oos",
    "lock_prereg",
    "read_oos",
]


class RunRefused(RuntimeError):
    """실행 기반 게이트가 거부했다(호스트·git 상태·OOS 규칙)."""


class OOSLocked(RunRefused):
    """잠긴 OOS 구간을 최종 평가가 아닌 실행이 읽으려 했다."""


class OOSUndefinedWarning(FutureWarning):
    """OOS 정의가 없는 label 로 최종 평가(``final=True``)를 돌렸다.

    지금은 경고만 한다. v0.11.0 부터 같은 호출은 :class:`RunRefused` 로 거부된다.
    """


def _write_new(path: Path, payload: OOSDefinition | PreregLock | FinalLock, what: str) -> Path:
    """새 JSON 파일을 쓴다 — 이미 있으면 덮어쓰지 않고 거부한다.

    Args:
        path: 쓸 파일 경로.
        payload: 기록할 내용.
        what: 오류 메시지에 쓰는 파일 설명.

    Returns:
        쓴 파일 경로.

    Raises:
        RunRefused: 파일이 이미 있을 때.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    # 확인-후-쓰기(exists → write_text)는 동시 실행 둘이 모두 통과한다. "x" 는 O_CREAT|O_EXCL —
    # 커널이 하나만 이기게 한다. 이긴 쪽이 쓰는 바이트는 예전 write_text 와 같다.
    try:
        with path.open("x", encoding="utf-8") as fh:
            fh.write(text)
    except FileExistsError:
        raise RunRefused(f"{what} already exists: {path} — it cannot be redefined") from None
    return path


def _sha256(path: Path) -> str:
    """파일 내용의 sha256.

    Args:
        path: 파일 경로.

    Returns:
        sha256 hex 문자열.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _head_or_none(repo_root: Path | str) -> str | None:
    """HEAD sha, git 을 못 읽으면 ``None``.

    Args:
        repo_root: 레포 루트.

    Returns:
        HEAD 커밋 sha 또는 ``None``.
    """
    try:
        return git_head(repo_root)
    except Exception:
        return None


def define_oos(label: str, start: str, end: str, *, repo_root: Path | str) -> Path:
    """label 의 OOS 구간(양끝 포함)을 정한다.

    Args:
        label: 실행 label.
        start: 구간 시작일(ISO).
        end: 구간 끝일(ISO).
        repo_root: 레포 루트.

    Returns:
        쓴 ``OOS.json`` 경로.

    Raises:
        ValueError: ``start`` 가 ``end`` 보다 뒤일 때.
    """
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError(f"OOS start {start} is after end {end}")
    return _write_new(
        label_dir(repo_root, label) / "OOS.json",
        {"label": label, "start": start, "end": end, "defined_at": now_kst().isoformat()},
        "OOS definition",
    )


def read_oos(label: str, *, repo_root: Path | str) -> OOSDefinition | None:
    """label 의 OOS 정의를 읽는다.

    Args:
        label: 실행 label.
        repo_root: 레포 루트.

    Returns:
        ``OOS.json`` 내용, 정의가 없으면 ``None``.
    """
    p = label_dir(repo_root, label) / "OOS.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def lock_prereg(label: str, doc: Path | str, *, repo_root: Path | str) -> Path:
    """사전등록 문서 해시를 잠근다. ``doc`` 경로는 ``repo_root`` 기준 상대경로로 기록한다.

    Args:
        label: 실행 label.
        doc: 사전등록 문서 경로(상대면 ``repo_root`` 기준).
        repo_root: 레포 루트.

    Returns:
        쓴 ``PREREG.lock`` 경로.
    """
    doc = Path(doc)
    root = Path(repo_root)
    full = doc if doc.is_absolute() else root / doc
    try:
        rel = str(full.resolve().relative_to(root.resolve()))
    except ValueError:
        rel = str(full)
    return _write_new(
        label_dir(repo_root, label) / "PREREG.lock",
        {
            "doc": rel,
            "sha256": _sha256(full),
            "locked_at": now_kst().isoformat(),
            "git_sha": _head_or_none(repo_root),
        },
        "PREREG lock",
    )


def check(
    label: str,
    start: str,
    end: str,
    *,
    repo_root: Path | str,
    final: bool = False,
    run_id: str | None = None,
) -> None:
    """``[start, end]`` 데이터를 읽어도 되나. 안 되면 :class:`RunRefused`/:class:`OOSLocked`.

    Args:
        label: 실행 label.
        start: 읽을 구간 시작일(ISO).
        end: 읽을 구간 끝일(ISO).
        repo_root: 레포 루트.
        final: 사전등록된 최종 평가인지.
        run_id: ``FINAL.lock`` 에 적을 실행 id.

    Raises:
        OOSLocked: 잠긴 OOS 와 겹치는데 최종 평가가 아닐 때.
        RunRefused: 최종 평가인데 ``PREREG.lock`` 이 없거나 문서가 바뀌었거나 없을 때,
            또는 다른 실행이 먼저 ``FINAL.lock`` 을 만들었을 때.
        ValueError: ``start`` 가 ``end`` 보다 뒤일 때.

    Warns:
        OOSUndefinedWarning: ``final=True`` 인데 label 에 OOS 정의가 없을 때(v0.11.0 부터 거부).
    """
    spec = read_oos(label, repo_root=repo_root)
    if spec is None:
        if final:
            warnings.warn(
                f"{label}: final=True but no OOS definition (OOS.json) for this label — "
                "the preregistration lock is not checked and nothing stops a second final run. "
                "Define it with `kqc oos define` (typo in the label?). "
                "From krx-quant-core v0.11.0 this is refused with RunRefused.",
                OOSUndefinedWarning,
                stacklevel=2,
            )
        return
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if s > e:  # 뒤집힌 구간은 아래 겹침 판정을 그대로 빠져나간다
        raise ValueError(f"{label}: data start {start} is after end {end}")
    os_, oe = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
    if not (s <= oe and e >= os_):
        return
    if not final:
        raise OOSLocked(
            f"{label}: {start}~{end} overlaps locked OOS {spec['start']}~{spec['end']} — "
            "only the single preregistered final evaluation may read it (final=True)"
        )
    d = label_dir(repo_root, label)
    lock_p = d / "PREREG.lock"
    if not lock_p.exists():
        raise RunRefused(f"{label}: final evaluation needs PREREG.lock (kqc prereg lock)")
    lock = json.loads(lock_p.read_text(encoding="utf-8"))
    doc = Path(lock["doc"])
    doc_full = doc if doc.is_absolute() else Path(repo_root) / doc
    if not doc_full.exists() or _sha256(doc_full) != lock["sha256"]:
        raise RunRefused(
            f"{label}: preregistration doc {lock['doc']} changed or missing since lock"
        )
    _write_new(
        d / "FINAL.lock",
        {"run_id": run_id, "ts": now_kst().isoformat(), "git_sha": _head_or_none(repo_root)},
        "FINAL lock (OOS already evaluated once)",
    )
