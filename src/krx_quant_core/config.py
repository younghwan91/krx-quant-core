"""코어 설정 층 — 환경 변수 이름·기본값·해석을 한 곳에 둔다.

예전에는 ``os.environ`` 읽기가 모듈 여섯 곳에 흩어져 있었고 ``KR_QUANT_DB`` 는 두 군데서
따로 적혔다. 이제 코어 안에서 설정용 환경 변수를 읽는 곳은 이 모듈뿐이다
(``tests/test_config.py`` 의 가드 테스트가 막는다).

- 이름은 ``*_ENV`` 상수, 기본값은 ``DEFAULT_*`` 상수다.
- 호출부는 설정별 접근자(:func:`numba_disabled`·:func:`db_dsn` …)를 부른다. 접근자는
  **부를 때마다** 환경을 읽는다(캐시 없음) — 테스트·소비 레포가 import 뒤에 환경을 바꿔도
  다음 호출이 그 값을 본다. 읽는 시점은 예전 호출부 그대로다(``_jit`` 만 import 시점).
- 해석(빈 문자열·``int``·``~`` 확장)은 예전 호출부의 식을 한 글자도 바꾸지 않고 옮겼다.
  설정마다 빈 문자열의 뜻이 다르다 — 각 접근자 docstring 에 적는다.
- :class:`CoreSettings` 는 모든 설정을 한 번에 읽은 불변 스냅샷이다(진단·로그용).

표준 라이브러리만 쓰고 ``krx_quant_core`` 의 어떤 모듈도 import 하지 않는다 —
``_jit`` 가 패키지 초기화 중에 이 모듈을 부르므로 순환을 만들면 안 된다.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "CACHE_ENV",
    "DATA_ROOT_ENV",
    "DEFAULT_CACHE_ROOT",
    "DEFAULT_DATA_ROOT",
    "DEFAULT_MAX_JOBS",
    "DISABLE_NUMBA_ENV",
    "DSN_ENV",
    "ENV_FILE_ENV",
    "MAX_JOBS_ENV",
    "RUNS_ROOT_ENV",
    "SETTING_ENV_NAMES",
    "CoreSettings",
    "cache_root",
    "data_root",
    "db_dsn",
    "env_file",
    "max_jobs_cap",
    "numba_disabled",
    "runs_root_override",
]

#: 값이 참(비어 있지 않은 문자열)이면 numba 가 있어도 순수 파이썬 폴백을 쓴다.
#: ``"0"`` 도 참이다. ``_jit`` 가 **import 시점에 한 번** 읽는다.
DISABLE_NUMBA_ENV = "KRX_QUANT_CORE_DISABLE_NUMBA"
#: 공용 DB DSN(세 소비 레포·quant-airflow 공통). ``.env`` 파일 안의 키 이름도 같다.
DSN_ENV = "KR_QUANT_DB"
#: DSN 을 찾을 .env 파일을 직접 지정한다.
ENV_FILE_ENV = "KQC_ENV_FILE"
#: 열 캐시(:class:`~krx_quant_core.data.store.ColumnStore`) 루트.
DATA_ROOT_ENV = "KQC_DATA"
#: 실행 기록 루트 — ``kqc run`` 이 원래 체크아웃을 가리키려고 넘긴다.
RUNS_ROOT_ENV = "KQC_RUNS_ROOT"
#: ``run_sweep``·``evolve`` 풀의 기본 병렬 상한.
MAX_JOBS_ENV = "KQC_MAX_JOBS"
#: ``run_sweep`` 결과 캐시 루트.
CACHE_ENV = "KQC_CACHE"

#: ``$KQC_DATA`` 가 없을 때. ``~`` 는 읽을 때마다 확장한다.
DEFAULT_DATA_ROOT = "~/.kqc/data"
#: ``$KQC_CACHE`` 가 없을 때. ``~`` 는 읽을 때마다 확장한다.
DEFAULT_CACHE_ROOT = "~/.kqc/cache"
#: ``$KQC_MAX_JOBS`` 가 없을 때의 병렬 상한.
DEFAULT_MAX_JOBS = 14

#: 코어가 **읽는** 설정 환경 변수 전부. 가드 테스트가 이 목록을 쓴다.
SETTING_ENV_NAMES: tuple[str, ...] = (
    DISABLE_NUMBA_ENV,
    DSN_ENV,
    ENV_FILE_ENV,
    DATA_ROOT_ENV,
    RUNS_ROOT_ENV,
    MAX_JOBS_ENV,
    CACHE_ENV,
)


def _env(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    # 기본 인자에 os.environ 을 묶지 않는다 — 부를 때마다 지금의 os.environ 을 본다.
    return os.environ if environ is None else environ


def numba_disabled(environ: Mapping[str, str] | None = None) -> bool:
    """``$KRX_QUANT_CORE_DISABLE_NUMBA`` 가 참인가.

    빈 문자열은 "끄지 않음", 그 밖의 값은 ``"0"``·``"false"`` 까지 전부 "끔"이다
    (예전 ``if os.environ.get(...)`` 의 진릿값 그대로).

    Args:
        environ: 읽을 환경. ``None`` 이면 지금의 ``os.environ``.

    Returns:
        폴백을 강제하면 ``True``.
    """
    return bool(_env(environ).get(DISABLE_NUMBA_ENV))


def db_dsn(environ: Mapping[str, str] | None = None) -> str | None:
    """``$KR_QUANT_DB``. 없거나 빈 문자열이면 ``None``.

    빈 문자열은 "없음"이다 — ``resolve_dsn`` 은 다음 후보(.env)로 넘어가고
    ``runindex`` 는 색인을 건너뛴다(예전 ``if env:``·``if not dsn:`` 그대로).

    Args:
        environ: 읽을 환경. ``None`` 이면 지금의 ``os.environ``.

    Returns:
        DSN 문자열(가공하지 않음) 또는 ``None``.
    """
    return _env(environ).get(DSN_ENV) or None


def env_file(environ: Mapping[str, str] | None = None) -> Path | None:
    """``$KQC_ENV_FILE`` 을 ``expanduser`` 한 경로. 없거나 빈 문자열이면 ``None``.

    Args:
        environ: 읽을 환경. ``None`` 이면 지금의 ``os.environ``. ``~`` 확장은
            :meth:`pathlib.Path.expanduser` 라 언제나 프로세스의 ``HOME`` 을 쓴다.

    Returns:
        .env 파일 경로 또는 ``None``.

    Raises:
        RuntimeError: ``~user`` 의 홈을 찾지 못할 때(``expanduser`` 그대로).
    """
    raw = _env(environ).get(ENV_FILE_ENV)
    return Path(raw).expanduser() if raw else None


def data_root(environ: Mapping[str, str] | None = None) -> Path:
    """``$KQC_DATA`` 또는 ``~/.kqc/data`` 를 ``expanduser`` 한 경로.

    빈 문자열도 "설정됨"이다 — ``Path("")`` 는 ``Path(".")``(현재 디렉터리)가 된다.
    예전 ``os.environ.get(ROOT_ENV, "~/.kqc/data")`` 가 그랬다.

    Args:
        environ: 읽을 환경. ``None`` 이면 지금의 ``os.environ``.

    Returns:
        열 캐시 루트.
    """
    return Path(_env(environ).get(DATA_ROOT_ENV, DEFAULT_DATA_ROOT)).expanduser()


def runs_root_override(environ: Mapping[str, str] | None = None) -> str | None:
    """``$KQC_RUNS_ROOT``. 없거나 빈 문자열이면 ``None``(호출부가 ``repo_root`` 를 쓴다).

    ``~`` 는 확장하지 않는다 — 예전 ``gitstate.runs_root`` 도 하지 않았다
    (``kqc run`` 은 절대 경로를 넘긴다).

    Args:
        environ: 읽을 환경. ``None`` 이면 지금의 ``os.environ``.

    Returns:
        기록 루트 문자열(가공하지 않음) 또는 ``None``.
    """
    return _env(environ).get(RUNS_ROOT_ENV) or None


def max_jobs_cap(
    environ: Mapping[str, str] | None = None, *, default: int = DEFAULT_MAX_JOBS
) -> int:
    """``int($KQC_MAX_JOBS)``, 없으면 ``default``.

    값이 있으면 ``int(str)`` 로 바꾼다 — 앞뒤 공백·``"1_000"`` 은 받고, 빈 문자열과
    ``"abc"``·``"1.5"`` 는 ``ValueError`` 다(예전 ``int(os.environ.get(..., 14))`` 그대로).

    Args:
        environ: 읽을 환경. ``None`` 이면 지금의 ``os.environ``.
        default: 변수가 없을 때의 값. ``sweep`` 은 자기 ``_DEFAULT_MAX_JOBS`` 를 넘긴다.

    Returns:
        병렬 상한(CPU 수로 자르기 전).

    Raises:
        ValueError: 값이 정수로 읽히지 않을 때.
    """
    return int(_env(environ).get(MAX_JOBS_ENV, default))


def cache_root(environ: Mapping[str, str] | None = None) -> Path:
    """``$KQC_CACHE`` 또는 ``~/.kqc/cache`` 를 ``expanduser`` 한 경로.

    빈 문자열도 "설정됨"이다(``Path(".")``) — :func:`data_root` 와 같다.

    Args:
        environ: 읽을 환경. ``None`` 이면 지금의 ``os.environ``.

    Returns:
        스윕 캐시 루트(``label`` 은 호출부가 붙인다).
    """
    return Path(_env(environ).get(CACHE_ENV, DEFAULT_CACHE_ROOT)).expanduser()


#: libpq 가 DSN 을 해석하지 못할 때의 문구 — 이때 메시지에 DSN 전체나 조각이 그대로 실린다.
_DSN_PARSE_ERROR = re.compile(r"connection info string|invalid dsn|invalid connection option|URI")


def redact_dsn_error(exc: Exception, dsn: str) -> Exception:
    """드라이버 접속 예외에 DSN·비밀번호가 실렸으면 가린 예외를, 아니면 ``exc`` 를 그대로.

    libpq 는 해석하지 못한 DSN(예: ``postgresql+psycopg2://…``)을 비밀번호까지 메시지에 옮긴다. 그
    메시지는 로그와 git 에 올라가는 ``RUNS.jsonl`` 의 ``error`` 로 나간다.

    Args:
        exc: 드라이버가 낸 예외.
        dsn: 접속에 쓴 DSN.

    Returns:
        ``exc`` 또는 같은 타입의 가린 예외(호출부가 ``raise … from None``).
    """
    text = str(exc)
    secrets = re.findall(r"password=([^\s&]+)", dsn)
    if "://" in dsn and "@" in dsn:
        userinfo = dsn.split("://", 1)[1].rsplit("@", 1)[0]
        secrets.append(userinfo.partition(":")[2])
    # 이스케이프 안 된 구분자가 있으면 비밀번호 조각이 포트·호스트로 읽혀 메시지에 나온다.
    parts = [p for s in secrets for p in (s, *re.split(r"[@/:?#]", s)) if len(p) >= 3]
    if not (dsn in text or _DSN_PARSE_ERROR.search(text) or any(p in text for p in parts)):
        return exc
    msg = "cannot connect to Postgres (driver message hidden: it may contain the password)"
    if dsn in text or _DSN_PARSE_ERROR.search(text):
        msg += (
            f". Check {DSN_ENV}: use postgresql://user:password@host:port/db without a +driver "
            "suffix and percent-encode special characters in the password"
        )
    try:
        return type(exc)(msg)
    except TypeError:
        return RuntimeError(msg)


@dataclass(frozen=True, slots=True)
class CoreSettings:
    """모든 코어 설정을 한 번에 읽은 불변 스냅샷.

    호출부는 이것을 쓰지 않고 설정별 접근자를 부른다 — 스냅샷은 모든 값을 한꺼번에
    해석하므로 ``KQC_MAX_JOBS`` 가 잘못되면 DSN 만 필요한 곳까지 ``ValueError`` 가 난다.
    진단 출력·로그·테스트에서 "지금 코어가 보는 설정"을 볼 때 쓴다.

    Attributes:
        numba_disabled: :func:`numba_disabled`. ``_jit`` 은 import 때 값을 이미 정했다.
        dsn: :func:`db_dsn`. 비밀번호가 있어 ``repr`` 에서 뺀다(``asdict`` 에는 나온다).
        env_file: :func:`env_file`.
        data_root: :func:`data_root`.
        runs_root: :func:`runs_root_override`(``None`` 이면 레포 루트).
        max_jobs: :func:`max_jobs_cap`.
        cache_root: :func:`cache_root`.
    """

    numba_disabled: bool
    dsn: str | None = field(repr=False)
    env_file: Path | None
    data_root: Path
    runs_root: str | None
    max_jobs: int
    cache_root: Path

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> CoreSettings:
        """지금 환경을 읽어 스냅샷을 만든다. 부를 때마다 새로 읽는다(캐시 없음).

        Args:
            environ: 읽을 환경. ``None`` 이면 지금의 ``os.environ``. ``~`` 확장은
                이 매핑이 아니라 프로세스의 ``HOME`` 을 쓴다.

        Returns:
            새 :class:`CoreSettings`.

        Raises:
            ValueError: ``KQC_MAX_JOBS`` 가 정수가 아닐 때.
        """
        env = _env(environ)
        return cls(
            numba_disabled=numba_disabled(env),
            dsn=db_dsn(env),
            env_file=env_file(env),
            data_root=data_root(env),
            runs_root=runs_root_override(env),
            max_jobs=max_jobs_cap(env),
            cache_root=cache_root(env),
        )
