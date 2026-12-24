"""하루치 장중 데이터(틱·호가·분봉) — 종목별 CSR 배열 + 닫힌 날 디스크 캐시.

scalp-it 에 같은 로더가 9벌 있다: ``pd.read_sql`` 로 하루치를 읽고
``dict(tuple(df.groupby("code")))`` 로 종목별 프레임을 복사한다(피크 메모리 2배, object 열).
여기서는

- 하루를 **한 번** ``COPY`` 로 읽어 ``(code, ts[, seq])`` 정렬 그대로 열 배열로 둔다.
  종목 ``i`` 의 행은 ``ptr[i]:ptr[i+1]`` — 복사 없는 슬라이스다.
- 시각은 ``sec``(그날 자정 기준 초, int32), 가격·잔량은 DB 정수형 그대로(int32), 수량 합계는 int64,
  방향 int8, 체결강도 float64(DB 값과 비트 동일 — 피처 골든). 틱 하루 190만 행이
  ``read_sql`` 223MB → 약 65MB.
- **닫힌 날**(KST 오늘 이전)은 :class:`~.store.ColumnStore` 에 저장하고 다음부터 mmap 으로
  연다(DB 왕복 없음). 오늘은 수집 중이라 매번 DB 에서 읽는다.

:meth:`CodeDay.frame` 은 ``ts`` 를 복원하고 정수열을 int64 로 올린 DataFrame 을 낸다 —
``lob.build_second_grid``·기존 ``read_sql`` 소비 코드가 그대로 받는다
(int32 끼리 곱해 넘치는 일 방지).
배열을 직접 쓸 때(:meth:`CodeDay.get`)는 곱하기 전에 ``astype(np.int64)``/``float`` 할 것.
"""

from __future__ import annotations

import warnings
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from datetime import time as dtime
from typing import Any, Literal

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..market.session import KST
from .db import code_list, connect, fetch_frame, is_postgres, sql_literal
from .store import ColumnStore

__all__ = [
    "AFTERMARKET_START",
    "CodeDay",
    "DatasetSpec",
    "IncompleteDayWarning",
    "MINUTE_BARS",
    "QUOTES",
    "REGULAR_FIRST_BAR",
    "REGULAR_LAST_BAR",
    "TICKS",
    "is_closed_day",
    "load_day",
    "load_minute_bars",
    "load_quotes",
    "load_ticks",
    "regular_session",
]


#: KRX 애프터마켓(16:00~20:00 연속매매, ETF·ETN 제외) 첫 거래일. 이날부터 키움 일봉·분봉·수급 종가에
#: 정규장 뒤 체결이 섞였다. 이전 행은 정규장 값 그대로다(:mod:`.daily` 가 다시 내보낸다).
AFTERMARKET_START = date(2026, 9, 14)


class IncompleteDayWarning(UserWarning):
    """닫힌 날인데 수집이 끝나지 않은 것으로 보여 캐시하지 않았다.

    기준은 :attr:`DatasetSpec.complete_after`.

    결과는 DB 에서 지금 읽은 그대로다 — 다음 호출이 다시 DB 를 본다. 수집이 정말 그 시각 전에
    끝나는 날(장 운영 변경 등)이면 :func:`load_day` ``require_complete=False`` 로 예전처럼 캐시한다.
    """


@dataclass(frozen=True)
class DatasetSpec:
    """장중 테이블 하나의 읽기 규칙. ``columns`` 는 (DB 열, 저장 자료형) — ``code``·``ts`` 제외.

    Attributes:
        name: 데이터셋(캐시) 이름.
        table: DB 테이블 이름.
        columns: (DB 열, 저장 자료형) 목록.
        order: ``ORDER BY`` 열.
        version: 캐시 스키마 버전.
        complete_after: 닫힌 날을 **완결**로 볼 마지막 행 시각 — ``(적용 첫날, 시각)`` 목록. 그날에
            맞는 항목 중 적용 첫날이 가장 늦은 것을 쓴다. 그날의 마지막 행(전 종목 중 가장 늦은
            ``ts``)이 그 시각보다 이르면 수집이 중간에 끊긴 날로 보고 캐시하지 않는다(감사 D11).
            비면 검사하지 않는다(행이 하나라도 있으면 캐시 — 예전 동작).
    """

    name: str
    table: str
    columns: tuple[tuple[str, str], ...]
    order: tuple[str, ...] = ("code", "ts")
    version: int = 1
    complete_after: tuple[tuple[date, dtime], ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        """값 열 이름들(``columns`` 순서)."""
        return tuple(c for c, _ in self.columns)

    def complete_sec(self, day: date) -> int | None:
        """``day`` 를 완결로 볼 마지막 행 시각(자정 기준 초). 기준이 없으면 ``None``.

        Args:
            day: 그날.

        Returns:
            :attr:`complete_after` 중 ``day`` 에 맞는 마지막 항목의 초, 없으면 ``None``.
        """
        hits = [(d, t) for d, t in self.complete_after if d <= day]
        return _sec(max(hits)[1]) if hits else None


#: 실시간 체결·호가 수집기(scalp-it ``scalp-tick-collect``)는 15:20 에 소켓을 닫는다 — 정상 수집일의
#: 마지막 행은 15:19 대다. 5분 여유를 둔 15:15 보다 이르면 장중에 끊긴 날로 본다.
_REALTIME_COMPLETE = ((date.min, dtime(15, 15)),)

TICKS = DatasetSpec(
    "ticks",
    "ticks",
    (
        ("seq", "int32"), ("price", "int32"), ("volume", "int64"), ("side", "int8"),
        ("strength", "float64"), ("cum_volume", "int64"), ("best_bid", "int32"),
        ("best_ask", "int32"),
    ),
    order=("code", "ts", "seq"),
    complete_after=_REALTIME_COMPLETE,
)  # fmt: skip

_LV = range(1, 11)
QUOTES = DatasetSpec(
    "quotes",
    "quotes",
    tuple(
        [(f"bid{i}", "int32") for i in _LV]
        + [(f"bidqty{i}", "int32") for i in _LV]
        + [(f"ask{i}", "int32") for i in _LV]
        + [(f"askqty{i}", "int32") for i in _LV]
        + [("total_bid_qty", "int64"), ("total_ask_qty", "int64")]
    ),
    complete_after=_REALTIME_COMPLETE,
)

MINUTE_BARS = DatasetSpec(
    "minute_bars",
    "minute_bars",
    (
        ("open", "int32"), ("high", "int32"), ("low", "int32"), ("close", "int32"),
        ("volume", "int64"), ("trade_value", "float64"),
    ),
    # 정규장 종가 봉(15:30)이 있어야 완결. 애프터마켓일(2026-09-14~)은 T 의 16:00~ 봉을 다음
    # 거래일 수집 런이 채운다(quant-airflow ``collectors/data_checks.py`` — 2026-10-13 01:30 실측
    # T 애프터마켓이 평소의 ~13%) — 19:30 뒤 봉이 있어야 완결로 본다(평소 20:00 직전까지 봉이 있다).
    complete_after=((date.min, dtime(15, 30)), (AFTERMARKET_START, dtime(19, 30))),
)  # fmt: skip


#: 정규장 첫 분봉(시가 단일가 09:00 체결이 찍히는 봉).
REGULAR_FIRST_BAR = dtime(9, 0)
#: 정규장 마지막 분봉(봉 시작 시각, **포함**). 15:30 종가 단일가는 보통 15:30 봉, 변동성 완화장치로
#: 연장되면 15:32 봉에 찍힌다(swing-it ``krx_session.SESSION_CLOSE``). 그 뒤(15:35~ 장후 시간외,
#: 2026-09-14~ 16:00~19:59 애프터마켓)는 정규장이 아니다.
REGULAR_LAST_BAR = dtime(15, 32)
#: 평소 종가 단일가 호가 접수 시간이라 체결 봉이 없는 구간(전 종목 합쳐 0~1행). 여기 봉이 많으면
#: 마감이 1시간 늦은 날(수능)이다 — 2025-11-13 6,681행, 2026-11-19 12,182행, 종가는 16:30~16:32 봉.
CLOSE_AUCTION_GAP = (dtime(15, 21), dtime(15, 29))
#: 마감이 늦은 날의 정규장 마지막 분봉.
DELAYED_LAST_BAR = dtime(16, 32)


def may_close_late(day: date) -> bool:
    """마감이 1시간 늦을 수 있는 날인가 — 수능일은 늘 11월(2020년은 12월) 목요일이다.

    아닌 날은 분봉을 세지 않는다(날마다 쿼리 하나씩 늘지 않게).

    Args:
        day: 그날.

    Returns:
        11·12월 목요일이면 True.
    """
    return day.month in (11, 12) and day.weekday() == 3


def is_delayed_close(gap_rows: int, n_codes: int) -> bool:
    """:data:`CLOSE_AUCTION_GAP` 행 수로 마감 지연일(수능)인지 본다.

    종목당 2행, 많아도 전체 100행이면 지연일로 본다 — 평일은 전 종목을 합쳐도 0~1행이라 몇 종목만
    읽었을 때도 헷갈리지 않는다. 다만 그 시간에 거래가 거의 없는 종목만 읽으면 알아채지 못한다.

    Args:
        gap_rows: 그 구간의 봉 수.
        n_codes: 센 종목 수.

    Returns:
        마감이 1시간 늦은 날이면 True.
    """
    return gap_rows >= min(100, max(2, 2 * n_codes))


def _sec(t: dtime) -> int:
    """벽시계 시각 → 자정 기준 초.

    Args:
        t: 시각.

    Returns:
        자정부터의 초.
    """
    return t.hour * 3600 + t.minute * 60 + t.second


#: pandas 가 파이썬 datetime 을 받을 때 쓰는 단위(3.x ``us``, 2.x ``ns``) — ``read_sql`` 과 같게.
TS_UNIT = "us" if int(pd.__version__.split(".")[0]) >= 3 else "ns"


def _today_kst() -> date:
    """KST 오늘 날짜."""
    return datetime.now(KST).date()


def is_closed_day(day: date, *, today: date | None = None) -> bool:
    """캐시해도 되는 날인가 — KST 오늘보다 이전.

    Args:
        day: 확인할 날.
        today: 테스트용 "오늘"(기본 KST 오늘).

    Returns:
        ``day`` 가 오늘보다 앞이면 ``True``.
    """
    return day < (today or _today_kst())


@dataclass(frozen=True)
class CodeDay:
    """하루치 장중 데이터, 종목별 CSR. ``codes`` 는 정렬된 6자리 코드, 종목 ``i`` 의 행은
    ``ptr[i]:ptr[i+1]``. ``cols`` 의 배열은 모두 행 길이(``sec`` 포함). mmap 이면 읽기 전용이다.

    Attributes:
        dataset: 데이터셋 이름(:attr:`DatasetSpec.name`).
        day: 그날.
        codes: 정렬된 6자리 종목코드.
        ptr: 종목별 행 경계(길이 ``len(codes) + 1``).
        cols: 열 이름 → 행 길이 배열.
    """

    dataset: str
    day: date
    codes: NDArray[np.str_]
    ptr: NDArray[np.int64]
    cols: Mapping[str, NDArray[Any]]
    _index: dict[str, int] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        """``ptr``·열 길이를 검사하고 코드 색인을 만든다.

        Raises:
            ValueError: ``ptr`` 길이나 열 행 수가 맞지 않을 때.
        """
        if len(self.ptr) != len(self.codes) + 1:
            raise ValueError("ptr must have len(codes) + 1 entries")
        n = int(self.ptr[-1]) if len(self.ptr) else 0
        for k, v in self.cols.items():
            if len(v) != n:
                raise ValueError(f"column {k!r} has {len(v)} rows, ptr says {n}")
        self._index.update({str(c): i for i, c in enumerate(self.codes)})

    def __len__(self) -> int:
        """전체 행 수."""
        return int(self.ptr[-1])

    def __contains__(self, code: object) -> bool:
        """종목이 있는가.

        Args:
            code: 종목코드.

        Returns:
            있으면 ``True``.
        """
        return code in self._index

    def __iter__(self) -> Iterator[str]:
        """종목코드를 정렬 순서로 돈다."""
        return iter(self._index)

    @property
    def n_codes(self) -> int:
        """종목 수."""
        return len(self.codes)

    @property
    def columns(self) -> tuple[str, ...]:
        """열 이름들(``sec`` 포함)."""
        return tuple(self.cols)

    @property
    def nbytes(self) -> int:
        """열 배열 바이트 합(mmap 이면 디스크에 매핑된 크기)."""
        return int(sum(a.nbytes for a in self.cols.values()) + self.ptr.nbytes + self.codes.nbytes)

    def rows(self, code: str) -> slice:
        """종목 하나의 행 범위.

        Args:
            code: 종목코드(없으면 ``KeyError``).

        Returns:
            ``ptr[i]:ptr[i+1]`` 슬라이스.
        """
        i = self._index[code]
        return slice(int(self.ptr[i]), int(self.ptr[i + 1]))

    def get(self, code: str) -> dict[str, NDArray[Any]]:
        """종목 하나의 열 배열(복사 없는 뷰). 없는 종목이면 ``KeyError``.

        Args:
            code: 종목코드.

        Returns:
            열 이름 → 그 종목 행의 뷰.
        """
        s = self.rows(code)
        return {k: v[s] for k, v in self.cols.items()}

    def items(self) -> Iterator[tuple[str, dict[str, NDArray[Any]]]]:
        """종목마다 (코드, :meth:`get` 결과).

        Yields:
            (종목코드, 열 이름 → 뷰) 쌍, 정렬 순서.
        """
        for c in self._index:
            yield c, self.get(c)

    def ts(self, sec: NDArray[Any]) -> NDArray[np.datetime64]:
        """``sec`` → ``datetime64`` (그날 자정 + 초, tz 없음 — DB 와 같은 KST 벽시계).

        단위는 :data:`TS_UNIT`(설치된 pandas 가 ``read_sql`` 로 내는 단위).

        Args:
            sec: 자정 기준 초 배열.

        Returns:
            ``datetime64[TS_UNIT]`` 배열.
        """
        base = np.datetime64(self.day.isoformat(), "s")
        ts = base + np.asarray(sec, np.int64).astype("timedelta64[s]")
        return ts.astype(f"datetime64[{TS_UNIT}]")

    def frame(self, code: str | None = None, columns: Sequence[str] | None = None) -> pd.DataFrame:
        """DataFrame 브리지 — ``ts`` 복원, 정수열 int64(``read_sql`` 과 같은 의미).

        ``code`` 를 주면 그 종목만(``code`` 열 없음), ``None`` 이면 하루 전체(``code`` 범주형 열).

        Args:
            code: 종목코드(``None`` 이면 하루 전체).
            columns: 낼 열(기본 전부, ``sec`` 는 ``ts`` 로 바뀐다).

        Returns:
            ``[code,] ts, 열…`` DataFrame.
        """
        names = [c for c in (columns or self.columns) if c != "sec"]
        if code is not None:
            s = self.rows(code)
            data: dict[str, Any] = {}
        else:
            s = slice(0, len(self))
            counts = np.diff(self.ptr)
            cat = pd.Categorical.from_codes(
                np.repeat(np.arange(self.n_codes, dtype=np.int32), counts),
                categories=pd.Index(self.codes.astype(str)),
            )
            data = {"code": cat}
        data["ts"] = self.ts(self.cols["sec"][s])
        for c in names:
            a = self.cols[c][s]
            data[c] = a.astype(np.int64) if a.dtype.kind in "iu" else np.asarray(a)
        return pd.DataFrame(data)

    def subset(self, codes: Sequence[str]) -> CodeDay:
        """종목 부분집합(있는 것만, 정렬 유지). 행은 복사된다.

        Args:
            codes: 남길 종목코드들(없는 코드는 무시).

        Returns:
            새 :class:`CodeDay`.
        """
        keep = sorted({c for c in codes if c in self._index})
        idx = [self._index[c] for c in keep]
        lens = np.array([self.ptr[i + 1] - self.ptr[i] for i in idx], np.int64)
        take = (
            np.concatenate([np.arange(self.ptr[i], self.ptr[i + 1]) for i in idx])
            if idx
            else np.zeros(0, np.int64)
        )
        ptr = np.zeros(len(keep) + 1, np.int64)
        np.cumsum(lens, out=ptr[1:])
        return CodeDay(
            self.dataset,
            self.day,
            np.array(keep, dtype="<U6"),
            ptr,
            {k: np.asarray(v)[take] for k, v in self.cols.items()},
        )


def _select(spec: DatasetSpec, day: date, codes: Sequence[str] | None) -> str:
    """하루치 ``SELECT`` 문(``spec.order`` 정렬).

    Args:
        spec: 읽을 데이터셋 규칙.
        day: 그날(``[day, day+1)`` 범위).
        codes: 이 종목만(``None`` 이면 전 종목).

    Returns:
        ``code``·``ts``·값 열을 내는 ``SELECT`` 문.
    """
    cols = ", ".join(("code", "ts", *spec.names))
    lo = sql_literal(day)
    hi = sql_literal(day + timedelta(days=1))
    where = f"ts >= {lo} AND ts < {hi}"
    if codes is not None:
        where += f" AND code IN {code_list(sorted(set(codes)))}"
    return f"SELECT {cols} FROM {spec.table} WHERE {where} ORDER BY {', '.join(spec.order)}"


def _compact(values: pd.Series, dtype: str, name: str) -> NDArray[Any]:
    """받은 열을 저장 자료형으로 줄인다(정수형이면 결측·범위·정수성 검사).

    Args:
        values: DB 에서 받은 열.
        dtype: 저장 자료형 이름.
        name: 열 이름(오류 메시지용).

    Returns:
        ``dtype`` 연속 배열.

    Raises:
        ValueError: 정수 열에 결측이나 정수가 아닌 값이 있을 때.
        OverflowError: 값이 ``dtype`` 범위를 넘을 때.
    """
    a = values.to_numpy()
    t = np.dtype(dtype)
    if t.kind in "iu":
        if a.dtype.kind == "f" and np.isnan(a).any():
            raise ValueError(f"column {name!r} has NULLs; cannot store as {dtype}")
        info = np.iinfo(t)
        if len(a) and (a.min() < info.min or a.max() > info.max):
            raise OverflowError(f"column {name!r} does not fit {dtype}")
        if a.dtype.kind == "f" and not np.array_equal(a, np.round(a)):
            raise ValueError(f"column {name!r} has non-integer values; cannot store as {dtype}")
    return np.ascontiguousarray(a.astype(t))


def _from_db(
    spec: DatasetSpec, day: date, codes: Sequence[str] | None, conn: Any
) -> dict[str, Any]:
    """하루치를 DB 에서 받아 CSR 열 배열로 만든다.

    Args:
        spec: 읽을 데이터셋 규칙.
        day: 그날.
        codes: 이 종목만(``None`` 이면 전 종목).
        conn: DB 연결.

    Returns:
        ``codes``·``ptr``·``sec`` 와 ``spec`` 값 열 배열.

    Raises:
        ValueError: 초 미만 시각, 그날 밖의 행, 코드순이 아닌 행이 있을 때.
    """
    names = ("code", "ts", *spec.names)
    # 정수열은 int64(실수열은 float64)로 받고 :func:`_compact` 가 범위를 검사하며 줄인다 — pandas C
    # 파서에 int32·int8 을 바로 주면 범위 초과가 **조용히 wrap** 된다(3e9 → −1.29e9). 결측이면
    # int64 파싱이 실패해 드러난다. 그 밖의 연결(sqlite)은 받은 값을 같은 검사로 줄인다.
    dtypes: dict[str, Any] = {"code": "category"}  # 행마다 파이썬 str 을 만들지 않는다
    if is_postgres(conn):
        dtypes.update(
            {c: ("int64" if np.dtype(t).kind in "iu" else "float64") for c, t in spec.columns}
        )
    df = fetch_frame(conn, _select(spec, day, codes), names, dtypes=dtypes, timestamps=("ts",))
    cat = df["code"].astype("category").cat
    # 행마다 ``<U6`` 문자열(24B/행, 190만 틱 → 45MB)을 만들지 않고 정수 순위로 비교한다(감사 L11).
    # 순위는 ``<U6`` 로 자른 범주의 정렬 순서라 문자열 비교와 답이 같다(자른 뒤 같아지는 범주는 같은
    # 순위, 결측 코드 −1 은 옛 색인처럼 마지막 범주).
    ucat, rank = np.unique(np.asarray(cat.categories, dtype="<U6"), return_inverse=True)
    code = rank.astype(np.int32)[cat.codes.to_numpy()]
    del cat
    ts_full = df["ts"].to_numpy("datetime64[us]")
    ts = ts_full.astype("datetime64[s]")
    if len(ts) and (ts_full != ts.astype("datetime64[us]")).any():
        raise ValueError(f"{spec.name} {day}: sub-second timestamps — sec would truncate them")
    base = np.datetime64(day.isoformat(), "s")
    sec = (ts - base).astype(np.int64)
    if len(sec) and (sec.min() < 0 or sec.max() >= 86400):
        raise ValueError(f"{spec.name} {day}: rows outside the day")
    if len(code) > 1 and (code[1:] < code[:-1]).any():
        raise ValueError(f"{spec.name} {day}: rows are not ordered by code")
    starts = np.flatnonzero(np.r_[True, code[1:] != code[:-1]]) if len(code) else np.zeros(0, int)
    out: dict[str, Any] = {
        "codes": ucat[code[starts]].astype("<U6"),
        "ptr": np.r_[starts, len(code)].astype(np.int64),
        "sec": sec.astype(np.int32),
    }
    for c, t in spec.columns:
        out[c] = _compact(df[c], t, c)
    return out


def _wrap(
    spec: DatasetSpec, day: date, parts: Mapping[str, Any], columns: Sequence[str]
) -> CodeDay:
    """열 배열 묶음을 :class:`CodeDay` 로 감싼다.

    Args:
        spec: 데이터셋 규칙.
        day: 그날.
        parts: ``codes``·``ptr``·``sec``·값 열 배열.
        columns: 담을 값 열(``sec`` 는 항상 담는다).

    Returns:
        :class:`CodeDay`.
    """
    cols = {"sec": parts["sec"], **{c: parts[c] for c in columns}}
    return CodeDay(spec.name, day, np.asarray(parts["codes"]), np.asarray(parts["ptr"]), cols)


def load_day(
    spec: DatasetSpec,
    day: date,
    *,
    codes: Sequence[str] | None = None,
    columns: Sequence[str] | None = None,
    conn: Any = None,
    store: ColumnStore | bool | None = None,
    mmap: bool = True,
    today: date | None = None,
    refresh: bool = False,
    require_complete: bool = True,
) -> CodeDay:
    """``spec`` 테이블의 하루. 닫힌 날이면 캐시(없으면 하루 전체를 한 번 받아 저장)에서 연다.

    Args:
        spec: 읽을 데이터셋 규칙(:data:`TICKS`·:data:`QUOTES`·:data:`MINUTE_BARS`).
        day: 그날(``datetime`` 이면 날짜만 쓴다).
        codes: 이 종목들만(캐시에서 읽으면 잘라내고, 오늘이면 그 종목만 쿼리).
        columns: 낼 열(``sec`` 는 항상 포함). 기본 ``spec`` 전체.
        conn: DB 연결. 없으면 캐시 미스일 때만 :func:`~.db.connect` 로 열고 닫는다.
        store: ``None`` → 기본 :class:`ColumnStore`, ``False`` → 캐시 안 씀, 또는 직접 준 store.
        mmap: 캐시를 메모리 맵(읽기 전용)으로. ``False`` 면 힙으로 읽는다.
        today: 테스트용 "오늘"(KST).
        refresh: 캐시가 있어도 DB 에서 다시 받아 교체(백필·재수집 뒤).
        require_complete: 닫힌 날을 캐시하기 전에 :attr:`DatasetSpec.complete_after` 로 수집이
            끝났는지 본다(기본). ``False`` 면 예전처럼 행이 있으면 캐시한다.

    닫힌 날의 캐시는 그 뒤로 DB 를 다시 보지 않는다 — 하루가 백필되거나 재수집되면 ``refresh=True``.
    행이 0 인 날은 캐시하지 않는다. 마지막 행이 :meth:`DatasetSpec.complete_sec` 보다 이른 날(수집이
    중간에 끊겼거나 다음 거래일 런이 아직 안 채운 날)도 캐시하지 않고 :class:`IncompleteDayWarning`
    을 낸다 — 그런 날을 굳히면 나중에 채워진 값을 영영 못 본다(감사 D11). 어느 쪽이든 돌려주는 값은
    방금 DB 에서 읽은 것이다. ``codes=[]`` 는 빈 결과, ``codes="005930"`` 처럼 문자열 하나는
    ``TypeError``(문자 단위로 돌아 조용히 빈 결과가 되는 걸 막는다).

    Returns:
        그날의 :class:`CodeDay`.

    Raises:
        TypeError: ``codes`` 가 문자열 하나일 때.
        KeyError: ``columns`` 에 ``spec`` 에 없는 열이 있을 때.
    """
    if isinstance(day, datetime):
        day = day.date()
    if codes is not None:
        if isinstance(codes, str):
            raise TypeError("codes must be a sequence of codes, not a str (wrap it: [code])")
        codes = list(codes)
    want = tuple(columns) if columns is not None else spec.names
    bad = [c for c in want if c not in spec.names and c != "sec"]
    if bad:
        raise KeyError(f"{spec.name} has no columns {bad}")
    want = tuple(c for c in want if c != "sec")
    if codes is not None and not codes:
        return _wrap(spec, day, _empty(spec), want)
    cache: ColumnStore | None
    if store is False or not is_closed_day(day, today=today):
        cache = None
    elif store is None or store is True:
        cache = ColumnStore(spec.name, version=spec.version)
    else:
        cache = store
    key = day.isoformat()
    full = ("codes", "ptr", "sec", *spec.names)

    def fetch(sel: Sequence[str] | None) -> dict[str, Any]:
        """DB 에서 받는다(연결이 없으면 열고 닫는다).

        Args:
            sel: 이 종목만(``None`` 이면 전 종목).

        Returns:
            :func:`_from_db` 결과.
        """
        own = conn is None
        c = connect() if own else conn
        try:
            return _from_db(spec, day, sel, c)
        finally:
            if own:
                c.close()

    if cache is None:
        return _wrap(spec, day, fetch(codes), want)
    if refresh or not cache.has(key, full):
        # 잠근 채 다시 확인 — 같은 날을 여러 워커가 동시에 DB 에서 받지 않는다.
        with cache.lock(key):
            if refresh or not cache.has(key, full):
                parts = fetch(None)
                if len(parts["sec"]) == 0:
                    # 빈 날(수집 누락·백필 전)은 캐시하지 않는다 — 나중에 채워지면 보이게.
                    return _wrap(spec, day, parts, want)
                if require_complete and not _looks_complete(spec, day, parts):
                    # 부분 수집일도 마찬가지 — 지금 값은 내되 굳히지 않는다(감사 D11).
                    if refresh:
                        # 옛 캐시를 두면 다음 호출이 방금 본 것보다 낡은 값을 낸다.
                        cache.forget(key)
                    out = _wrap(spec, day, parts, want)
                    return out.subset(codes) if codes is not None else out
                _write_day(cache, key, parts)
    try:
        parts = _read_day(cache, key, want, mmap=mmap)
    except (KeyError, FileNotFoundError):
        parts = fetch(None)  # 확인과 읽기 사이에 다른 프로세스의 refresh 가 캐시를 비웠다
    out = _wrap(spec, day, parts, want)
    return out.subset(codes) if codes is not None else out


def _looks_complete(spec: DatasetSpec, day: date, parts: Mapping[str, Any]) -> bool:
    """닫힌 날의 하루치가 다 모인 것으로 보이는가. 아니면 :class:`IncompleteDayWarning`.

    기준은 :meth:`DatasetSpec.complete_sec` — 전 종목 중 마지막 행이 그 시각 이상이어야 한다.

    Args:
        spec: 데이터셋 규칙.
        day: 그날.
        parts: :func:`_from_db` 결과(행이 하나 이상).

    Returns:
        캐시해도 되면 ``True``.
    """
    need = spec.complete_sec(day)
    if need is None:
        return True
    last = int(np.max(parts["sec"]))
    if last >= need:
        return True
    warnings.warn(
        f"{spec.name} {day}: last row {_hms(last)} is before {_hms(need)} — looks partially "
        f"collected; not caching it (reads go to the DB until it fills in)",
        IncompleteDayWarning,
        stacklevel=3,
    )
    return False


def _hms(sec: int) -> str:
    """자정 기준 초 → ``HH:MM:SS``.

    Args:
        sec: 자정부터의 초.

    Returns:
        ``HH:MM:SS`` 문자열.
    """
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _empty(spec: DatasetSpec) -> dict[str, Any]:
    """행이 없는 열 배열 묶음.

    Args:
        spec: 데이터셋 규칙.

    Returns:
        길이 0 의 ``codes``·``sec``·값 열과 ``ptr=[0]``.
    """
    out: dict[str, Any] = {
        "codes": np.zeros(0, "<U6"),
        "ptr": np.zeros(1, np.int64),
        "sec": np.zeros(0, np.int32),
    }
    out.update({c: np.zeros(0, t) for c, t in spec.columns})
    return out


def _write_day(cache: ColumnStore, key: str, parts: Mapping[str, Any]) -> None:
    """하루치를 캐시에 새 세대로 쓴다(호출부가 잠금을 잡고 있다).

    Args:
        cache: 캐시 저장소.
        key: 날짜 키(ISO).
        parts: :func:`_from_db` 결과.
    """
    rows = {k: v for k, v in parts.items() if k not in ("codes", "ptr")}
    cache.write(
        key, rows, aux={"codes": parts["codes"], "ptr": parts["ptr"]}, replace=True, locked=True
    )


def _read_day(cache: ColumnStore, key: str, want: Sequence[str], *, mmap: bool) -> dict[str, Any]:
    """캐시에서 하루치를 한 세대에서 읽는다(``codes``·``ptr`` 는 힙, 나머지는 ``mmap`` 에 따라).

    Args:
        cache: 캐시 저장소.
        key: 날짜 키(ISO).
        want: 읽을 값 열(``sec`` 는 항상 읽는다).
        mmap: 값 열을 메모리 맵으로 열지 여부.

    Returns:
        ``codes``·``ptr``·``sec``·``want`` 배열.
    """
    # 한 호출로 — ptr 와 행 열이 같은 세대에서 와야 종목 경계가 맞는다(감사 D9).
    return cache.read(key, ["sec", *want], mmap=mmap, heap=("codes", "ptr"))


def load_ticks(day: date, **kwargs: Any) -> CodeDay:
    """하루치 체결(:data:`TICKS`). 인자는 :func:`load_day`.

    Args:
        day: 그날.
        **kwargs: :func:`load_day` 의 키워드 인자.

    Returns:
        그날 체결 :class:`CodeDay`.
    """
    return load_day(TICKS, day, **kwargs)


def load_quotes(day: date, *, levels: int = 10, **kwargs: Any) -> CodeDay:
    """하루치 호가 스냅샷(:data:`QUOTES`). ``levels`` 단계까지의 가격·잔량만 낸다.

    캐시는 10단계 전체를 저장한다(열 단위로 필요한 것만 읽힌다).

    Args:
        day: 그날.
        levels: 낼 호가 단계 수(1~10). ``columns`` 를 주면 무시된다.
        **kwargs: :func:`load_day` 의 키워드 인자.

    Returns:
        그날 호가 :class:`CodeDay`.

    Raises:
        ValueError: ``levels`` 가 1~10 밖일 때.
    """
    if not 1 <= levels <= 10:
        raise ValueError("levels must be 1..10")
    if "columns" not in kwargs:
        kwargs["columns"] = [
            f"{p}{i}" for p in ("bid", "bidqty", "ask", "askqty") for i in range(1, levels + 1)
        ]
    return load_day(QUOTES, day, **kwargs)


def regular_session(bars: CodeDay) -> CodeDay:
    """정규장 봉만 — ``sec`` 가 09:00~15:32(양 끝 포함, :data:`REGULAR_LAST_BAR`)인 행.

    마감이 1시간 늦은 날(수능, :func:`is_delayed_close`)은 16:32 까지다.

    2026-09-14 부터 ``minute_bars`` 에 16:00~19:59 애프터마켓 봉(키움 KRX+NXT 통합)이 섞였다 —
    그대로 모으면 고가·저가·종가·거래량이 정규장 값이 아니다. 행은 복사된다(종목
    순서·``dataset``·``day`` 유지).

    Args:
        bars: 하루치 분봉(:func:`load_minute_bars`).

    Returns:
        정규장 봉만 남긴 새 :class:`CodeDay`.
    """
    sec = np.asarray(bars.cols["sec"])
    lo, hi = CLOSE_AUCTION_GAP
    gap = int(np.count_nonzero((sec >= _sec(lo)) & (sec <= _sec(hi))))
    late = may_close_late(bars.day) and is_delayed_close(gap, bars.n_codes)
    last = DELAYED_LAST_BAR if late else REGULAR_LAST_BAR
    keep = (sec >= _sec(REGULAR_FIRST_BAR)) & (sec <= _sec(last))
    cs = np.r_[0, np.cumsum(keep, dtype=np.int64)]
    ptr = cs[np.asarray(bars.ptr, np.int64)]  # 종목 경계를 남은 행 기준으로 옮긴다
    cols = {k: np.asarray(v)[keep] for k, v in bars.cols.items()}
    return CodeDay(bars.dataset, bars.day, np.asarray(bars.codes), ptr, cols)


def load_minute_bars(
    day: date, *, session: Literal["all", "regular"] = "all", **kwargs: Any
) -> CodeDay:
    """하루치 분봉(:data:`MINUTE_BARS`). ``sec`` 는 분 시작 시각(초).

    Args:
        day: 그날.
        session: ``"all"``(기본 — 테이블 그대로, 2026-09-14~ 애프터마켓 봉 포함) 또는 ``"regular"``
            (:func:`regular_session` — 09:00~15:32 봉만). 캐시는 어느 쪽이든 하루 전체를 저장한다.
        **kwargs: :func:`load_day`.

    Returns:
        그날 분봉 :class:`CodeDay`.

    Raises:
        ValueError: ``session`` 이 ``"all"``·``"regular"`` 가 아닐 때.
    """
    if session not in ("all", "regular"):
        raise ValueError("session must be 'all' or 'regular'")
    out = load_day(MINUTE_BARS, day, **kwargs)
    return regular_session(out) if session == "regular" else out
