"""공용 DB(TimescaleDB ``kr_quant``) 접속과 빠른 읽기.

세 소비 레포가 ``KR_QUANT_DB`` 를 각자 찾고(.env 파싱 3벌), ``pd.read_sql`` 로 행 튜플을 만든다.
여기서는 Postgres 면 ``COPY (SELECT …) TO STDOUT (FORMAT csv)`` 로 받아 pandas C 파서에 바로
넘긴다 — 하루치 틱(190만 행) 기준 ``read_sql`` 7.6s → 4.5s, 행 튜플·object 열을 만들지 않는다.

드라이버는 psycopg(3) 가 있으면 그것, 없으면 psycopg2(소비 레포 셋 다 psycopg2). psycopg2 폴백은
best-effort 다 — 어느 extra 에도 없고 CI 도 psycopg2 로 돌지 않는다(미검증). 그 밖의 DB-API
연결(sqlite — 테스트용)은 커서로 읽는다. SQL 은 이 패키지 안에서만 만들고 값은
:func:`sql_literal` 로 검증해 넣는다(``COPY`` 는 서버측 파라미터를 받지 않는다).
"""

from __future__ import annotations

import io
import math
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
import pandas as pd

from .. import config

_T = TypeVar("_T")

__all__ = ["code_list", "connect", "fetch_frame", "is_postgres", "resolve_dsn", "sql_literal"]

#: DSN 을 담는 환경 변수(세 소비 레포·quant-airflow 공통). 정의는 :mod:`krx_quant_core.config`.
DSN_ENV = config.DSN_ENV
#: DSN 을 찾을 .env 파일을 직접 지정하는 환경 변수. 정의는 :mod:`krx_quant_core.config`.
ENV_FILE_ENV = config.ENV_FILE_ENV

# .env 파일 안의 키 이름은 환경 변수 이름과 같다. re.escape("KR_QUANT_DB") 는 그대로라
# 패턴 문자열이 예전 리터럴과 한 글자도 다르지 않다.
_DSN_LINE = re.compile(rf"^\s*(?:export\s+)?{re.escape(DSN_ENV)}\s*=\s*(.+?)\s*$", re.M)
_CODE = re.compile(r"^[0-9A-Z]{6}$")
#: :func:`connect` 가 넣는 기본 접속 타임아웃(초). libpq 기본은 무제한이라 방화벽이 패킷을 조용히
#: 버리면 OS TCP 재시도가 끝날 때까지(2분+) 매달렸다(감사 L15, 2026-11-09 DB 장애 유형).
#: 접속이 되는 경우의 결과는 바뀌지 않는다 — 접속 단계에만 걸린다.
CONNECT_TIMEOUT_S = 10


def _dsn_from_env_file(path: Path) -> str | None:
    """``.env`` 파일에서 ``KR_QUANT_DB`` 값을 찾는다.

    Args:
        path: 읽을 ``.env`` 파일 경로.

    Returns:
        따옴표를 벗긴 DSN. 파일을 못 읽거나 줄이 없거나 값이 비면 ``None``.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    m = _DSN_LINE.search(text)
    if not m:
        return None
    return m.group(1).strip().strip("'\"") or None


def resolve_dsn(dsn: str | None = None, *, search_from: Path | str | None = None) -> str:
    """DSN 을 정한다: 인자 → ``$KR_QUANT_DB`` → ``$KQC_ENV_FILE`` → ``search_from``(기본 cwd)부터
    위로 올라가며 ``.env`` → 형제 ``quant-airflow/.env``.

    Args:
        dsn: 직접 준 DSN. 비어 있지 않으면 그대로 돌려준다.
        search_from: ``.env`` 를 찾기 시작할 디렉터리(기본 cwd).

    Returns:
        찾은 DSN 문자열.

    Raises:
        RuntimeError: 어디에도 없을 때(어디를 봤는지 메시지에 적는다).
    """
    if dsn:
        return dsn
    env = config.db_dsn()  # 빈 문자열은 None — 다음 후보로 넘어간다
    if env:
        return env
    tried: list[str] = [f"${DSN_ENV}"]
    explicit = config.env_file()  # 이미 expanduser 했다. 빈 문자열은 None
    candidates: list[Path] = [explicit] if explicit is not None else []
    start = Path(search_from) if search_from is not None else Path.cwd()
    for d in [start, *start.resolve().parents]:
        candidates.append(d / ".env")
        candidates.append(d / "quant-airflow" / ".env")
    for path in candidates:
        found = _dsn_from_env_file(path)
        if found:
            return found
        tried.append(str(path))
    raise RuntimeError(
        f"no {DSN_ENV}: set the env var or {ENV_FILE_ENV}, or put it in a .env "
        f"(looked at {', '.join(tried[:4])}, …)"
    )


def connect(dsn: str | None = None, **kwargs: Any) -> Any:
    """Postgres 연결 — psycopg(3) 가 있으면 그것, 없으면 psycopg2. DSN 은 :func:`resolve_dsn`.

    접속 타임아웃 기본값은 :data:`CONNECT_TIMEOUT_S` 초다. 호출부가 ``connect_timeout`` 을 주면
    그 값을 쓰고(``None`` 이면 드라이버가 인자를 버려 libpq 기본 = 무제한), DSN 문자열에
    ``connect_timeout`` 이 있으면 그 값을 존중해 덧붙이지 않는다(인자가 DSN 값을 덮기 때문). 시간
    안에 못 붙으면 드라이버 ``OperationalError`` 가 난다 — 매달리는 대신 실패한다.

    Args:
        dsn: 접속 DSN(``None`` 이면 :func:`resolve_dsn` 이 찾는다).
        **kwargs: 드라이버 ``connect`` 에 그대로 넘기는 인자.

    Returns:
        psycopg(3) 또는 psycopg2 연결 객체.

    Raises:
        ImportError: psycopg·psycopg2 둘 다 없을 때.
    """
    target = resolve_dsn(dsn)
    if "connect_timeout" not in kwargs and "connect_timeout" not in target:
        kwargs["connect_timeout"] = CONNECT_TIMEOUT_S
    try:
        import psycopg as driver  # type: ignore[import-not-found]
    except ImportError:
        try:
            import psycopg2 as driver  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ImportError(
                "no Postgres driver: pip install 'krx-quant-core[db]' (psycopg) or psycopg2"
            ) from exc
    try:
        return driver.connect(target, **kwargs)
    except Exception as exc:
        safe = config.redact_dsn_error(exc, target)
        if safe is exc:
            raise
        raise safe from None


def is_postgres(conn: Any) -> bool:
    """psycopg(3)·psycopg2 연결인가.

    Args:
        conn: 검사할 DB-API 연결.

    Returns:
        연결 타입의 모듈이 ``psycopg``·``psycopg2`` 면 ``True``.
    """
    mod = type(conn).__module__
    return mod.startswith("psycopg2") or mod.startswith("psycopg")


def sql_literal(value: Any) -> str:
    """``COPY`` 문에 넣을 리터럴. 날짜·시각·숫자·6자리 종목코드만 받는다(그 밖은 ``ValueError``).

    Args:
        value: 넣을 값(``datetime``·``date``·정수·유한 실수·6자리 코드 문자열).

    Returns:
        SQL 리터럴 문자열(날짜·시각·코드는 작은따옴표로 감싼다).

    Raises:
        ValueError: ``bool``, 유한하지 않은 실수, 그 밖의 허용하지 않는 값일 때.
    """
    if isinstance(value, bool):
        raise ValueError("bool is not a SQL literal here")
    if isinstance(value, datetime):
        return f"'{value.isoformat(sep=' ')}'"
    if isinstance(value, date):
        return f"'{value.isoformat()}'"
    if isinstance(value, int | np.integer):
        return str(int(value))
    if isinstance(value, float | np.floating):
        v = float(value)
        if not math.isfinite(v):
            raise ValueError(f"refusing to inline non-finite {value!r}")
        return repr(v)
    if isinstance(value, str) and _CODE.match(value):
        return f"'{value}'"
    raise ValueError(f"refusing to inline {value!r} into SQL")


def code_list(codes: Sequence[str]) -> str:
    """``('005930','000660')`` — 종목코드 IN 목록(각각 :func:`sql_literal` 검증).

    Args:
        codes: 6자리 종목코드들(비어 있으면 안 된다).

    Returns:
        괄호로 감싼 쉼표 구분 리터럴 목록.

    Raises:
        ValueError: ``codes`` 가 비었을 때.
    """
    if not codes:
        raise ValueError("codes must be non-empty")
    return "(" + ",".join(sql_literal(c) for c in codes) + ")"


def _copy_bytes(conn: Any, sql: str) -> io.BytesIO:
    """``COPY (sql) TO STDOUT`` CSV 결과를 메모리 버퍼로 받는다(psycopg2 경로).

    psycopg2 ``copy_expert`` 는 파일에 밀어 넣는 방식이라 스트림으로 넘길 수 없다. psycopg(3) 는
    :func:`_read_copy_csv` 가 버퍼 없이 파서에 바로 흘린다.

    Args:
        conn: psycopg2 연결.
        sql: 감쌀 ``SELECT`` 문.

    Returns:
        처음으로 되감은 CSV 바이트 버퍼.
    """
    buf = io.BytesIO()
    with conn.cursor() as cur:
        cur.copy_expert(f"COPY ({sql}) TO STDOUT WITH (FORMAT csv)", buf)
    buf.seek(0)
    return buf


class _ChunkReader(io.RawIOBase):
    """COPY 청크 반복자를 읽기 전용 바이트 파일로 — 파서가 당기는 만큼만 받는다.

    psycopg(3) 의 COPY 반복은 행마다 작은 청크를 준다. 청크마다 파이썬 일을 적게 하려고 요청 크기를
    채울 때까지 모아 한 번에 잇는다(``memoryview`` 라 남은 꼬리는 복사하지 않는다).

    Args:
        chunks: 남은 청크 반복자(bytes·memoryview).
        first: 이미 꺼낸 첫 청크.
    """

    def __init__(self, chunks: Iterator[Any], first: Any) -> None:
        """반복자와 첫 청크를 쥔다(인자는 클래스 독스트링)."""
        self._it = chunks
        self._left = memoryview(bytes(first))

    def readable(self) -> bool:
        """읽기 전용이다.

        Returns:
            늘 ``True``.
        """
        return True

    def readinto(self, b: Any) -> int:
        """``b`` 를 채울 만큼 청크를 당겨 복사한다.

        Args:
            b: 채울 쓰기 가능한 버퍼.

        Returns:
            복사한 바이트 수(0 이면 끝).
        """
        want = len(b)
        parts: list[Any] = [self._left]
        size = len(self._left)
        while size < want:
            c = next(self._it, None)
            if c is None:
                break
            parts.append(bytes(c))  # 드라이버가 버퍼를 다시 써도 안전하게(bytes 면 복사 없음)
            size += len(parts[-1])
        # 남은 조각은 memoryview 로 — 큰 청크를 여러 번 나눠 읽어도 꼬리를 복사하지 않는다.
        data = memoryview(b"".join(parts)) if len(parts) > 1 else parts[0]
        n = min(want, len(data))
        b[:n] = data[:n]
        self._left = data[n:]
        return n


def _read_copy_csv(conn: Any, sql: str, read: Callable[[Any], _T]) -> _T | None:
    """``COPY (sql) TO STDOUT`` CSV 를 버퍼에 다 담지 않고 ``read(파일)`` 에 흘린다.

    예전에는 스트림 전체를 ``BytesIO`` 에 담은 뒤 파싱해 CSV 바이트와 프레임이 함께 메모리에 있었다
    (감사 L10, 최대 2배). 파서가 보는 바이트는 같으므로 결과 프레임도 같다
    (tests/data/test_db_copy_stream.py).

    Args:
        conn: psycopg(3) 또는 psycopg2 연결.
        sql: 감쌀 ``SELECT`` 문.
        read: 바이너리 파일을 받아 프레임을 만드는 함수.

    Returns:
        ``read`` 의 결과. 결과 바이트가 없으면 ``None``.
    """
    if type(conn).__module__.startswith("psycopg2"):
        buf = _copy_bytes(conn, sql)
        return None if buf.getbuffer().nbytes == 0 else read(buf)
    copy_sql = f"COPY ({sql}) TO STDOUT WITH (FORMAT csv)"
    with conn.cursor() as cur, cur.copy(copy_sql) as cp:
        it = iter(cp)
        first = next((c for c in it if len(c)), None)
        if first is None:
            return None
        return read(io.BufferedReader(_ChunkReader(it, first), buffer_size=1 << 20))


def _parse_csv(fh: Any, cols: list[str], dt: Mapping[str, Any]) -> pd.DataFrame:
    """COPY CSV 를 pandas C 파서로 읽는다(:func:`fetch_frame` Postgres 경로의 파서).

    Args:
        fh: CSV 바이트 파일.
        cols: 열 이름.
        dt: 열별 자료형.

    Returns:
        파싱한 프레임(시각 열은 아직 문자열).
    """
    return pd.read_csv(
        fh, header=None, names=cols, dtype={c: dt[c] for c in cols if c in dt},
        engine="c", keep_default_na=False, na_values=[""],
    )  # fmt: skip


def _empty_frame(cols: list[str], dt: Mapping[str, Any]) -> pd.DataFrame:
    """COPY 결과가 비었을 때의 프레임.

    Args:
        cols: 열 이름.
        dt: 열별 자료형(없으면 object).

    Returns:
        행 없는 프레임.
    """
    return pd.DataFrame({c: pd.Series(dtype=dt.get(c, object)) for c in cols})


def _parse_timestamps(df: pd.DataFrame, timestamps: Sequence[str]) -> pd.DataFrame:
    """시각 열을 ISO8601 로 파싱한다(제자리).

    Args:
        df: 프레임.
        timestamps: 파싱할 열.

    Returns:
        같은 프레임.
    """
    for c in timestamps:
        # Postgres 는 소수 초 끝 0 을 지워 "…:02"·"…:02.5" 가 섞여 나온다 — 형식 추론 대신 ISO8601.
        df[c] = pd.to_datetime(df[c], format="ISO8601")
    return df


def _copy_payload(conn: Any, sql: str) -> bytes:
    """Postgres ``COPY (sql) TO STDOUT`` CSV 바이트 그대로(캐시에 두고 :func:`_frame_from_csv` 로
    다시 읽을 때). 결과가 없으면 ``b""``.

    Args:
        conn: psycopg(3) 또는 psycopg2 연결.
        sql: 감쌀 ``SELECT`` 문.

    Returns:
        CSV 바이트.
    """
    got = _read_copy_csv(conn, sql, lambda fh: fh.read())
    return b"" if got is None else bytes(got)


def _frame_from_csv(
    payload: bytes,
    columns: Sequence[str],
    *,
    dtypes: Mapping[str, Any] | None = None,
    timestamps: Sequence[str] = (),
) -> pd.DataFrame:
    """:func:`_copy_payload` 바이트 → :func:`fetch_frame`(Postgres) 과 같은 프레임.

    같은 바이트를 같은 파서에 넣으므로 그 쿼리를 다시 ``fetch_frame`` 한 것과 같다.

    Args:
        payload: COPY CSV 바이트.
        columns: 결과 열 이름.
        dtypes: 열별 자료형.
        timestamps: ``datetime64`` 로 파싱할 열.

    Returns:
        프레임(바이트가 비었으면 빈 프레임).
    """
    cols = list(columns)
    dt = dict(dtypes or {})
    df = _empty_frame(cols, dt) if not payload else _parse_csv(io.BytesIO(payload), cols, dt)
    return _parse_timestamps(df, timestamps)


def fetch_frame(
    conn: Any,
    sql: str,
    columns: Sequence[str],
    *,
    dtypes: Mapping[str, Any] | None = None,
    timestamps: Sequence[str] = (),
) -> pd.DataFrame:
    """``SELECT`` 결과를 DataFrame 으로 — Postgres 는 COPY CSV, 그 밖은 커서.

    Args:
        conn: DB-API 연결(Postgres 면 COPY 경로).
        sql: ``columns`` 순서로 열을 내는 ``SELECT`` 문(끝 세미콜론 없이).
        columns: 결과 열 이름(``SELECT`` 순서).
        dtypes: 열별 numpy 자료형(결측이 있을 수 있는 정수 열은 float 로 줄 것).
        timestamps: ``datetime64`` 로 파싱할 열(날짜 열 포함).

    Returns:
        ``columns`` 열을 가진 DataFrame(행이 없으면 빈 프레임).
    """
    cols = list(columns)
    dt = dict(dtypes or {})
    if is_postgres(conn):
        got = _read_copy_csv(conn, sql, lambda fh: _parse_csv(fh, cols, dt))
        df = _empty_frame(cols, dt) if got is None else got
    else:
        cur = conn.cursor()
        try:
            cur.execute(sql)
            rows = cur.fetchall()
        finally:
            cur.close()
        df = pd.DataFrame(rows, columns=cols)
        for c, t in dt.items():
            if c in df.columns and c not in timestamps:
                df[c] = df[c].astype(t)
    return _parse_timestamps(df, timestamps)
