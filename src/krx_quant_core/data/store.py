"""열 단위 디스크 캐시 — ``.npy`` 파일 하나가 열 하나, 읽기는 ``mmap``.

scalp-it 은 날짜별 피클(``~/of80`` 17GB)을 통째로 언피클한 뒤 몇 열만 쓴다. 여기서는

- 열마다 ``{col}.npy`` 를 따로 둔다 → 필요한 열만 디스크에서 올라온다.
- ``np.load(mmap_mode="r")`` 로 연다 → 같은 날을 16 워커가 읽어도 OS 페이지 캐시 한 벌을 공유하고,
  프로세스 힙에 복사본이 생기지 않는다. 배열은 **읽기 전용**이다(공유 캐시를 실수로 고치지 못한다).
- 쓰기는 임시 파일 → ``os.replace`` 로 원자적이다. 같은 키에 열을 덧붙이는 동시 쓰기는 ``flock``
  으로 줄 세운다(``meta.json`` 갱신 경합 방지).

의존성은 numpy 뿐이다(소비 레포 둘에 pyarrow 가 없다). 위치는 ``$KQC_DATA`` 또는
``~/.kqc/data``.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from .. import config

__all__ = ["ColumnStore", "default_root"]

#: 열 캐시 루트 환경 변수. 정의는 :mod:`krx_quant_core.config`.
ROOT_ENV = config.DATA_ROOT_ENV


def default_root() -> Path:
    """``$KQC_DATA`` 또는 ``~/.kqc/data``.

    Returns:
        ``~`` 를 펼친 캐시 루트 경로.
    """
    return config.data_root()


def _safe(part: str) -> str:
    """경로 한 조각이 디렉터리를 벗어나지 않는지 검사한다.

    Args:
        part: 데이터셋·키·열 이름 같은 경로 조각.

    Returns:
        검사를 통과한 ``part`` 그대로.

    Raises:
        ValueError: 비었거나 ``/``·NUL 을 담았거나 ``.`` 으로 시작할 때.
    """
    if not part or "/" in part or part.startswith(".") or "\0" in part:
        raise ValueError(f"bad store path component: {part!r}")
    return part


class ColumnStore:
    """``{root}/{dataset}/v{version}/{key}/`` — ``meta.json`` + 세대 디렉터리 ``g{n}/`` 의 열 파일.

    ``version`` 은 스키마(열 정의·정렬·자료형)를 바꿀 때 올린다 — 옛 캐시를 지우지 않아도 새
    디렉터리를 쓴다. ``write(replace=True)`` 는 새 세대에 전부 쓴 뒤 ``meta.json`` 을 원자적으로
    바꿔 가리킨다 — 다른 프로세스가 읽는 중이어도 옛 열과 새 열이 섞이지 않는다(직전 세대 하나는
    남겨 둬 이미 메타를 읽은 독자가 파일을 연다).

    Attributes:
        dataset: 데이터셋 이름(경로 조각 검사를 거친 값).
        version: 스키마 버전(디렉터리 ``v{version}``).
        root: 캐시 루트 디렉터리.

    Args:
        dataset: 데이터셋 이름.
        version: 스키마 버전(기본 1).
        root: 캐시 루트(``None`` 이면 :func:`default_root`).
    """

    def __init__(self, dataset: str, *, version: int = 1, root: Path | str | None = None) -> None:
        """저장소를 연다(인자는 클래스 독스트링)."""
        self.dataset = _safe(dataset)
        self.version = int(version)
        self.root = Path(root).expanduser() if root is not None else default_root()

    def path(self, key: str) -> Path:
        """키의 디렉터리 ``{root}/{dataset}/v{version}/{key}``.

        Args:
            key: 캐시 키(경로 조각 검사를 거친다).

        Returns:
            키 디렉터리 경로(만들지는 않는다).
        """
        return self.root / self.dataset / f"v{self.version}" / _safe(key)

    def meta(self, key: str) -> dict[str, Any] | None:
        """키의 메타데이터(없으면 ``None``).

        Args:
            key: 캐시 키.

        Returns:
            ``meta.json`` 내용. 없거나 깨졌으면 ``None``.
        """
        try:
            return json.loads((self.path(key) / "meta.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]
        except (OSError, json.JSONDecodeError):
            return None

    def columns(self, key: str) -> set[str]:
        """키에 저장된 열 이름.

        Args:
            key: 캐시 키.

        Returns:
            행 열과 보조 배열 이름의 합집합(캐시가 없으면 빈 집합).
        """
        m = self.meta(key)
        return set(m.get("columns", {})) | set(m.get("aux", {})) if m else set()

    def has(self, key: str, columns: Iterable[str]) -> bool:
        """키에 ``columns`` 가 모두 저장돼 있는가.

        Args:
            key: 캐시 키.
            columns: 확인할 열 이름들.

        Returns:
            전부 있으면 ``True``.
        """
        return set(columns) <= self.columns(key)

    def read(
        self,
        key: str,
        columns: Iterable[str],
        *,
        mmap: bool = True,
        heap: Iterable[str] = (),
    ) -> dict[str, NDArray[Any]]:
        """열 배열들. ``mmap`` 이면 읽기 전용 메모리 맵(복사 없음), 아니면 힙에 읽는다.

        **한 호출의 열은 모두 한 세대에서 온다** — 메타를 한 번 읽어 세대 번호를 고정하고 그 세대
        디렉터리의 파일만 연다. 서로 맞물린 열(``codes`` 와 ``code_idx``, ``ptr`` 와 행 열)은 반드시
        한 호출로 읽는다. 호출을 둘로 나누면 그 사이 다른 프로세스의 ``replace`` 가 끼어 두 세대가
        섞이고, 종목 라벨이 조용히 틀린다(감사 D9). 힙으로 읽어야 하는 열은 ``heap`` 으로 같이 준다.

        파일을 여는 도중 세대가 두 번 바뀌어 고정한 세대가 지워졌으면(``FileNotFoundError``) 메타를
        다시 읽고 **새 세대에서 처음부터 한 번** 다시 읽는다 — 섞인 결과는 내지 않는다. 메타의
        세대가 그대로인데 파일이 없으면(저장된 적 없는 열) 그대로 예외를 낸다.

        Args:
            key: 캐시 키.
            columns: 읽을 열 이름들.
            mmap: 읽기 전용 메모리 맵으로 열지 여부.
            heap: ``mmap`` 과 상관없이 힙으로 읽을 열(``columns`` 뒤에 붙는다). 작은 색인
                배열(``codes``·``ptr``)처럼 복사본이 필요한 열.

        Returns:
            열 이름 → 배열(``columns`` 다음 ``heap`` 순서).

        Raises:
            KeyError: 키가 캐시돼 있지 않을 때.
            FileNotFoundError: 지금 세대에 없는 열을 달랄 때.
        """
        names = list(columns)
        heap_names = list(heap)
        meta = self.meta(key)
        for retry in (False, True):
            if meta is None:
                raise KeyError(f"{self.dataset}/{key} is not cached")
            gen = meta.get("gen", 0)
            try:
                return self._read_gen(key, gen, names, heap_names, mmap)
            except FileNotFoundError:
                meta = self.meta(key)
                if retry or meta is None or meta.get("gen", 0) == gen:
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    def _read_gen(
        self, key: str, gen: int, columns: list[str], heap: list[str], mmap: bool
    ) -> dict[str, NDArray[Any]]:
        """세대 ``gen`` 디렉터리에서만 열을 연다(:meth:`read` 의 본체).

        Args:
            key: 캐시 키.
            gen: 고정한 세대 번호.
            columns: ``mmap`` 규칙을 따르는 열.
            heap: 늘 힙으로 읽는 열.
            mmap: ``columns`` 를 읽기 전용 메모리 맵으로 열지 여부.

        Returns:
            열 이름 → 배열.
        """
        d = self.path(key) / f"g{gen}"
        mode: Literal["r"] | None = "r" if mmap else None
        out = {
            c: np.load(d / f"{_safe(c)}.npy", mmap_mode=mode, allow_pickle=False) for c in columns
        }
        for c in heap:
            out[c] = np.load(d / f"{_safe(c)}.npy", mmap_mode=None, allow_pickle=False)
        return out

    @contextlib.contextmanager
    def lock(self, key: str) -> Iterator[None]:
        """키 단위 배타 잠금(프로세스 간, ``flock``). 캐시 미스 때 "다시 확인 → 받기 → 쓰기" 를
        감싸면 16 워커가 같은 날을 동시에 DB 에서 받지 않는다. 안에서는 ``write(locked=True)``.

        Args:
            key: 잠글 캐시 키(디렉터리가 없으면 만든다).

        Yields:
            ``None`` — 잠금을 잡은 동안.
        """
        d = self.path(key)
        d.mkdir(parents=True, exist_ok=True)
        with open(d / ".lock", "a+b") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def forget(self, key: str) -> None:
        """키를 "캐시 없음"으로 되돌린다. :meth:`lock` 을 잡은 채 부른다.

        메타를 지우지 않고 열이 없는 다음 세대로 바꾼다 — 지우면 세대 번호가 0 부터 다시 시작해, 옛
        세대를 읽던 독자가 새로 쓴 파일과 섞어 읽는다(감사 D9). 옛 세대 파일은 다음 교체 때 지운다.

        Args:
            key: 캐시 키.
        """
        old = self.meta(key)
        if old is not None:
            self._save_meta(
                self.path(key),
                {"gen": old.get("gen", 0) + 1, "columns": {}, "aux": {}, "info": {}, "rows": None},
            )

    def write(
        self,
        key: str,
        arrays: Mapping[str, NDArray[Any]],
        *,
        aux: Mapping[str, NDArray[Any]] | None = None,
        info: Mapping[str, Any] | None = None,
        replace: bool = False,
        locked: bool = False,
    ) -> None:
        """열들을 저장.

        ``arrays`` 는 행 열 — 길이가 모두 같아야 한다. ``aux`` 는 길이가 다른 보조 배열(종목 색인
        등), ``info`` 는 ``meta.json`` 의 ``info`` 에 합쳐진다.

        - ``replace=False``: 지금 세대에 열을 **덧붙인다**. 이미 있는 행 수와 다르면 ``ValueError``
          (행 정렬이 같다는 최소 확인).
        - ``replace=True``: 새 세대에 전부 쓰고 메타를 바꿔 가리킨다(행 수가 달라도 된다 — 새 날짜가
          붙은 연도 캐시). 옛 열·info 는 따라오지 않는다.
        - ``locked=True``: 호출부가 이미 :meth:`lock` 을 잡고 있다(같은 프로세스에서 ``flock`` 을
          다시 잡으면 교착).

        Args:
            key: 캐시 키.
            arrays: 행 열 이름 → 배열(길이가 모두 같아야 한다).
            aux: 길이가 다른 보조 배열.
            info: ``meta.json`` 의 ``info`` 에 합칠 값.
            replace: 새 세대로 통째 교체할지 여부.
            locked: 호출부가 이미 :meth:`lock` 을 잡았는지 여부.

        Raises:
            ValueError: ``arrays`` 의 길이가 서로 다를 때.
        """
        lens = {len(a) for a in arrays.values()}
        if len(lens) > 1:
            raise ValueError(
                f"columns differ in length: { {k: len(v) for k, v in arrays.items()} }"
            )
        ctx = contextlib.nullcontext() if locked else self.lock(key)
        with ctx:
            self._write(key, arrays, aux or {}, info or {}, lens.pop() if lens else None, replace)

    def _write(
        self,
        key: str,
        arrays: Mapping[str, NDArray[Any]],
        aux: Mapping[str, NDArray[Any]],
        info: Mapping[str, Any],
        n_new: int | None,
        replace: bool,
    ) -> None:
        """:meth:`write` 의 본체 — 잠금을 잡은 채 열 파일과 ``meta.json`` 을 쓴다.

        Args:
            key: 캐시 키.
            arrays: 행 열 이름 → 배열.
            aux: 보조 배열 이름 → 배열.
            info: ``meta.json`` 의 ``info`` 에 합칠 값.
            n_new: 새 행 수(행 열이 없으면 ``None``).
            replace: 새 세대로 통째 교체할지 여부.

        Raises:
            ValueError: 덧붙이기인데 저장된 행 수와 ``n_new`` 가 다를 때.
        """
        base = self.path(key)
        old = self.meta(key)
        if replace or old is None:
            gen = (old.get("gen", 0) + 1) if old else 0
            meta: dict[str, Any] = {"gen": gen, "columns": {}, "aux": {}, "info": {}, "rows": None}
        else:
            meta = old
            gen = meta.get("gen", 0)
            if meta.get("rows") is not None and n_new is not None and meta["rows"] != n_new:
                raise ValueError(f"{self.dataset}/{key}: {n_new} rows != stored {meta['rows']}")
        d = base / f"g{gen}"
        d.mkdir(parents=True, exist_ok=True)
        for kind, group in (("columns", arrays), ("aux", aux)):
            for name, arr in group.items():
                meta[kind][name] = self._save(d, name, arr)
        if n_new is not None:
            meta["rows"] = n_new
        meta["info"].update(info)
        self._save_meta(base, meta)
        # 두 세대 전 것은 지운다(직전 세대는 메타를 막 읽은 독자를 위해 남긴다).
        for p in base.glob("g*"):
            if p.is_dir() and p.name[1:].isdigit() and int(p.name[1:]) < gen - 1:
                shutil.rmtree(p, ignore_errors=True)

    @staticmethod
    def _save_meta(base: Path, meta: Mapping[str, Any]) -> None:
        """``meta.json`` 을 원자적으로 바꾼다(임시 파일 → ``os.replace``).

        Args:
            base: 키 디렉터리.
            meta: 쓸 메타.
        """
        fd, tmp = tempfile.mkstemp(dir=base, prefix=".meta.", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, default=str)
        os.replace(tmp, base / "meta.json")

    @staticmethod
    def _save(d: Path, name: str, arr: NDArray[Any]) -> str:
        """배열 하나를 ``{name}.npy`` 로 원자적으로 쓴다(임시 파일 → ``os.replace``).

        Args:
            d: 세대 디렉터리.
            name: 열 이름.
            arr: 저장할 배열(연속 배열로 바꿔 쓴다).

        Returns:
            저장한 배열의 자료형 문자열(``dtype.str``).

        Raises:
            TypeError: object 자료형 배열일 때.
        """
        a = np.ascontiguousarray(arr)
        if a.dtype == object:
            raise TypeError(f"column {name!r} is object dtype — store fixed-width types")
        fd, tmp = tempfile.mkstemp(dir=d, prefix=f".{name}.", suffix=".npy")
        with os.fdopen(fd, "wb") as fh:
            np.save(fh, a, allow_pickle=False)
        os.replace(tmp, d / f"{_safe(name)}.npy")
        return str(a.dtype.str)
