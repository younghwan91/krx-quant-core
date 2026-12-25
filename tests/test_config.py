"""config — 설정 환경 변수의 이름·기본값·해석이 예전 호출부와 같은지, 다른 모듈이 환경을 직접
읽지 않는지.

예전 식(호출부에 흩어져 있던 것)을 그대로 적어 두고 새 접근자와 대조한다. 읽는 시점(호출마다
vs ``_jit`` 의 import 시점)과 빈 문자열의 뜻이 설정마다 다르다 — 이 파일이 그 계약이다.
"""

from __future__ import annotations

import ast
import dataclasses
import os
import re
import subprocess
import sys
import traceback
import types
from pathlib import Path

import pytest

from krx_quant_core import config
from krx_quant_core.data import db, store
from krx_quant_core.research import sweep
from krx_quant_core.runtime import gitstate, runindex

SRC = Path(config.__file__).resolve().parent

#: 예전 호출부에 적혀 있던 이름·기본값 리터럴.
OLD_NAMES = {
    "DISABLE_NUMBA_ENV": "KRX_QUANT_CORE_DISABLE_NUMBA",  # _jit.py
    "DSN_ENV": "KR_QUANT_DB",  # data/db.py, runtime/runindex.py
    "ENV_FILE_ENV": "KQC_ENV_FILE",  # data/db.py
    "DATA_ROOT_ENV": "KQC_DATA",  # data/store.py
    "RUNS_ROOT_ENV": "KQC_RUNS_ROOT",  # runtime/gitstate.py
    "MAX_JOBS_ENV": "KQC_MAX_JOBS",  # research/sweep.py
    "CACHE_ENV": "KQC_CACHE",  # research/sweep.py
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """설정 변수를 모두 지우고 ``HOME`` 을 tmp 로 — ``~`` 확장 결과를 고정한다."""
    for name in config.SETTING_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


# --- 이름·기본값 ---


def test_names_and_defaults_equal_old_literals():
    for attr, name in OLD_NAMES.items():
        assert getattr(config, attr) == name, attr
    assert config.DEFAULT_DATA_ROOT == "~/.kqc/data"
    assert config.DEFAULT_CACHE_ROOT == "~/.kqc/cache"
    assert config.DEFAULT_MAX_JOBS == 14
    assert type(config.DEFAULT_MAX_JOBS) is int
    assert sorted(config.SETTING_ENV_NAMES) == sorted(OLD_NAMES.values())


def test_module_level_aliases_kept():
    """소비 레포·테스트가 import 할 수 있는 예전 상수는 그대로 남는다."""
    assert db.DSN_ENV == "KR_QUANT_DB"
    assert db.ENV_FILE_ENV == "KQC_ENV_FILE"
    assert store.ROOT_ENV == "KQC_DATA"
    assert sweep._DEFAULT_MAX_JOBS == 14
    # .env 파싱 정규식은 예전 리터럴과 패턴 문자열까지 같다.
    assert db._DSN_LINE.pattern == r"^\s*(?:export\s+)?KR_QUANT_DB\s*=\s*(.+?)\s*$"
    assert db._DSN_LINE.flags & re.M


def test_defaults_when_unset(home):
    assert config.numba_disabled() is False
    assert config.db_dsn() is None
    assert config.env_file() is None
    assert config.data_root() == home / ".kqc" / "data"
    assert config.runs_root_override() is None
    assert config.max_jobs_cap() == 14
    assert config.cache_root() == home / ".kqc" / "cache"
    # 호출부도 같은 기본값.
    assert store.default_root() == home / ".kqc" / "data"
    assert gitstate.runs_root(home / "repo") == home / "repo" / "research" / "runs"
    assert runindex._connect() is None


# --- 호출마다 읽는다(캐시 없음) ---


def test_accessors_honour_env_per_call(home, monkeypatch):
    monkeypatch.setenv("KRX_QUANT_CORE_DISABLE_NUMBA", "1")
    assert config.numba_disabled() is True
    monkeypatch.delenv("KRX_QUANT_CORE_DISABLE_NUMBA")
    assert config.numba_disabled() is False

    monkeypatch.setenv("KR_QUANT_DB", "postgresql://a")
    assert config.db_dsn() == "postgresql://a"
    assert db.resolve_dsn() == "postgresql://a"
    monkeypatch.setenv("KR_QUANT_DB", "postgresql://b")
    assert db.resolve_dsn() == "postgresql://b"

    monkeypatch.setenv("KQC_ENV_FILE", str(home / "a.env"))
    assert config.env_file() == home / "a.env"
    monkeypatch.setenv("KQC_ENV_FILE", str(home / "b.env"))
    assert config.env_file() == home / "b.env"

    monkeypatch.setenv("KQC_DATA", str(home / "a"))
    assert store.default_root() == home / "a"
    assert store.ColumnStore("x").root == home / "a"
    monkeypatch.setenv("KQC_DATA", str(home / "b"))
    assert store.default_root() == home / "b"

    monkeypatch.setenv("KQC_RUNS_ROOT", str(home / "a"))
    assert gitstate.runs_root(home / "repo") == home / "a" / "research" / "runs"
    monkeypatch.setenv("KQC_RUNS_ROOT", str(home / "b"))
    assert gitstate.runs_root(home / "repo") == home / "b" / "research" / "runs"

    monkeypatch.setattr(os, "cpu_count", lambda: 64)
    monkeypatch.setenv("KQC_MAX_JOBS", "8")
    assert sweep._default_n_jobs() == 8
    monkeypatch.setenv("KQC_MAX_JOBS", "3")
    assert sweep._default_n_jobs() == 3

    monkeypatch.setenv("KQC_CACHE", str(home / "a"))
    assert config.cache_root() == home / "a"
    monkeypatch.setenv("KQC_CACHE", str(home / "b"))
    assert config.cache_root() == home / "b"


def test_tilde_expanded_per_call_with_current_home(home, monkeypatch):
    """``~`` 는 부를 때의 ``HOME`` 으로 확장한다(import 때 고정하지 않는다)."""
    monkeypatch.setenv("KQC_DATA", "~/d")
    monkeypatch.setenv("KQC_CACHE", "~/c")
    monkeypatch.setenv("KQC_ENV_FILE", "~/x.env")
    assert store.default_root() == home / "d"
    assert config.cache_root() == home / "c"
    assert config.env_file() == home / "x.env"
    other = home / "other"
    monkeypatch.setenv("HOME", str(other))
    assert store.default_root() == other / "d"
    assert config.cache_root() == other / "c"
    assert config.env_file() == other / "x.env"
    monkeypatch.delenv("KQC_DATA")
    assert config.data_root() == other / ".kqc" / "data"


def test_runs_root_is_not_tilde_expanded(home, monkeypatch):
    """예전 ``gitstate.runs_root`` 는 ``expanduser`` 를 하지 않았다 — 그대로 둔다."""
    monkeypatch.setenv("KQC_RUNS_ROOT", "~/r")
    assert config.runs_root_override() == "~/r"
    assert gitstate.runs_root(home / "repo") == Path("~/r") / "research" / "runs"


def test_max_jobs_parsing_matches_int(home, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 64)
    for raw, want in ((" 8 ", 8), ("1_000", 1000), ("-3", -3)):
        monkeypatch.setenv("KQC_MAX_JOBS", raw)
        assert config.max_jobs_cap() == want == int(raw)
    monkeypatch.setenv("KQC_MAX_JOBS", "0")
    assert sweep._default_n_jobs() == 1  # max(1, min(62, 0))
    monkeypatch.setenv("KQC_MAX_JOBS", "500")
    assert sweep._default_n_jobs() == 62  # CPU − 2 가 자른다
    for bad in ("abc", "1.5", "8 jobs"):
        monkeypatch.setenv("KQC_MAX_JOBS", bad)
        with pytest.raises(ValueError):
            config.max_jobs_cap()
        with pytest.raises(ValueError):
            sweep._default_n_jobs()


def test_sweep_default_max_jobs_still_patchable(home, monkeypatch):
    """예전 식은 ``_DEFAULT_MAX_JOBS`` 를 부를 때 찾았다 — 모듈 전역을 바꾸면 따라간다."""
    monkeypatch.setattr(os, "cpu_count", lambda: 64)
    monkeypatch.setattr(sweep, "_DEFAULT_MAX_JOBS", 5)
    assert sweep._default_n_jobs() == 5
    monkeypatch.setenv("KQC_MAX_JOBS", "7")
    assert sweep._default_n_jobs() == 7


# --- 빈 문자열의 뜻(설정마다 다르다) ---


def test_empty_disable_numba_means_enabled_any_other_value_disables(home):
    assert config.numba_disabled({"KRX_QUANT_CORE_DISABLE_NUMBA": ""}) is False
    for raw in ("1", "0", "false", "no", " "):
        assert config.numba_disabled({"KRX_QUANT_CORE_DISABLE_NUMBA": raw}) is True, raw


def test_empty_dsn_counts_as_unset(home, monkeypatch):
    monkeypatch.setenv("KR_QUANT_DB", "")
    assert config.db_dsn() is None
    assert runindex._connect() is None
    # resolve_dsn 은 다음 후보(.env)로 넘어간다.
    env_file = home / "x.env"
    env_file.write_text("export KR_QUANT_DB='postgresql://file'\n", encoding="utf-8")
    monkeypatch.setenv("KQC_ENV_FILE", str(env_file))
    empty = home / "empty"
    empty.mkdir()
    assert db.resolve_dsn(search_from=empty) == "postgresql://file"


def test_env_file_tilde_and_empty(home, monkeypatch):
    (home / "x.env").write_text("KR_QUANT_DB=postgresql://tilde\n", encoding="utf-8")
    monkeypatch.setenv("KQC_ENV_FILE", "~/x.env")
    empty = home / "empty"
    empty.mkdir()
    assert db.resolve_dsn(search_from=empty) == "postgresql://tilde"
    monkeypatch.setenv("KQC_ENV_FILE", "")
    assert config.env_file() is None


def test_empty_data_and_cache_roots_mean_current_dir(home, monkeypatch):
    """``Path("")`` 는 ``Path(".")`` — 예전 ``.get(NAME, default)`` 도 빈 값을 썼다."""
    monkeypatch.setenv("KQC_DATA", "")
    monkeypatch.setenv("KQC_CACHE", "")
    assert store.default_root() == Path(".")
    assert config.cache_root() == Path(".")


def test_empty_runs_root_falls_back_to_repo(home, monkeypatch):
    monkeypatch.setenv("KQC_RUNS_ROOT", "")
    assert config.runs_root_override() is None
    assert gitstate.runs_root(home / "repo") == home / "repo" / "research" / "runs"


def test_empty_max_jobs_raises(home, monkeypatch):
    monkeypatch.setenv("KQC_MAX_JOBS", "")
    with pytest.raises(ValueError):
        sweep._default_n_jobs()


# --- 오류 메시지는 그대로 ---


def test_error_messages_unchanged(home, monkeypatch):
    monkeypatch.setattr(db, "_dsn_from_env_file", lambda _p: None)
    with pytest.raises(RuntimeError) as exc:
        db.resolve_dsn(search_from=home)
    assert str(exc.value).startswith(
        "no KR_QUANT_DB: set the env var or KQC_ENV_FILE, or put it in a .env "
        "(looked at $KR_QUANT_DB, "
    )
    with pytest.raises(RuntimeError) as exc:
        runindex.sync(home)
    assert str(exc.value) == (
        "KR_QUANT_DB unset or psycopg missing — install krx-quant-core[db]"
    )


# --- CoreSettings ---


def test_from_env_with_explicit_mapping(home, monkeypatch):
    monkeypatch.setenv("KR_QUANT_DB", "postgresql://process")
    defaults = config.CoreSettings.from_env({})
    assert defaults == config.CoreSettings(
        numba_disabled=False,
        dsn=None,
        env_file=None,
        data_root=home / ".kqc" / "data",
        runs_root=None,
        max_jobs=14,
        cache_root=home / ".kqc" / "cache",
    )
    s = config.CoreSettings.from_env(
        {
            "KRX_QUANT_CORE_DISABLE_NUMBA": "1",
            "KR_QUANT_DB": "postgresql://map",
            "KQC_ENV_FILE": "~/e.env",
            "KQC_DATA": "/data",
            "KQC_RUNS_ROOT": "/runs",
            "KQC_MAX_JOBS": "4",
            "KQC_CACHE": "~/cache",
        }
    )
    assert s.numba_disabled is True
    assert s.dsn == "postgresql://map"  # 프로세스 환경이 아니라 넘긴 매핑
    assert s.env_file == home / "e.env"
    assert s.data_root == Path("/data")
    assert s.runs_root == "/runs"
    assert s.max_jobs == 4
    assert s.cache_root == home / "cache"


def test_from_env_reads_process_env_each_call(home, monkeypatch):
    monkeypatch.setenv("KR_QUANT_DB", "postgresql://one")
    assert config.CoreSettings.from_env().dsn == "postgresql://one"
    monkeypatch.setenv("KR_QUANT_DB", "postgresql://two")
    assert config.CoreSettings.from_env().dsn == "postgresql://two"
    monkeypatch.setenv("KQC_MAX_JOBS", "nope")
    with pytest.raises(ValueError):
        config.CoreSettings.from_env()


def test_core_settings_is_frozen_with_slots(home):
    s = config.CoreSettings.from_env({})
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.dsn = "x"  # type: ignore[misc]
    assert not hasattr(s, "__dict__")
    assert [f.name for f in dataclasses.fields(s)] == [
        "numba_disabled",
        "dsn",
        "env_file",
        "data_root",
        "runs_root",
        "max_jobs",
        "cache_root",
    ]


# --- _jit 은 import 시점에 한 번 읽는다 ---


def _child_have_numba(value: str | None) -> bool:
    env = dict(os.environ)
    env.pop(config.DISABLE_NUMBA_ENV, None)
    if value is not None:
        env[config.DISABLE_NUMBA_ENV] = value
    out = subprocess.run(
        [sys.executable, "-c", "import krx_quant_core._jit as j; print(j.HAVE_NUMBA)"],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip() == "True"


def test_jit_reads_disable_flag_at_import():
    """``"0"`` 도 끈다(진릿값), 빈 문자열은 안 끈다 — 새 프로세스에서 본다."""
    assert _child_have_numba("0") is False
    assert _child_have_numba("") == _child_have_numba(None)


# --- 가드: 설정 환경 변수는 config.py 만 읽는다 ---

#: ``os.environ`` 을 만져도 되는 모듈과 이유. config.py 밖의 둘은 설정을 읽지 않고
#: 자식 프로세스에 넘길 환경을 다룬다. 새 설정은 여기 넣지 말고 config.py 에 접근자를 둔다.
ENV_ALLOWLIST = {
    "config.py": "설정 층 자신",
    "research/evolve/pool.py": "자식 프로세스 스레드 수(THREAD_ENV)를 잠시 1 로 둔다",
    "runtime/nightly.py": "PATH 를 보태 자식 프로세스 환경으로 넘긴다",
}
#: 설정 이름 리터럴을 가져도 되는 모듈(환경을 읽지 않는다).
NAME_LITERAL_ALLOWLIST = {
    "config.py": "정의",
    "runtime/cli.py": "원격 셸에 넘길 변수 이름 목록 _ENV_KEYS — 셸이 읽는다",
}
_ENV_ATTRS = frozenset({"environ", "environb", "getenv", "getenvb", "putenv", "unsetenv"})


def _sources() -> list[tuple[str, ast.Module]]:
    out: list[tuple[str, ast.Module]] = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        out.append((rel, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))))
    return out


def _env_touches(tree: ast.Module) -> list[int]:
    """``os.environ``·``os.getenv`` 등이 나오는 줄 번호(``from os import ...`` 포함)."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _ENV_ATTRS:
            lines.add(node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            if any(alias.name in _ENV_ATTRS for alias in node.names):
                lines.add(node.lineno)
    return sorted(lines)


def test_guard_scans_the_package():
    rels = {rel for rel, _ in _sources()}
    assert {"config.py", "_jit.py", "data/db.py", "research/sweep.py"} <= rels
    for rel in ENV_ALLOWLIST:
        assert rel in rels, f"허용 목록의 {rel} 이 없다 — 옮겼으면 목록도 고친다"


def test_only_config_reads_the_environment():
    """환경 읽기가 다시 흩어지지 않게 — config.py 밖의 ``os.environ`` 은 실패."""
    offenders = [
        f"{rel}:{lines}"
        for rel, tree in _sources()
        if rel not in ENV_ALLOWLIST and (lines := _env_touches(tree))
    ]
    assert not offenders, (
        "os.environ/getenv 를 직접 쓴다 — krx_quant_core.config 에 접근자를 두고 부른다: "
        + ", ".join(offenders)
    )


def test_setting_names_spelled_only_in_config():
    """``runindex`` 의 ``"KR_QUANT_DB"`` 처럼 이름 리터럴을 다시 적지 않는다."""
    names = set(config.SETTING_ENV_NAMES)
    offenders: list[str] = []
    for rel, tree in _sources():
        if rel in NAME_LITERAL_ALLOWLIST:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in names:
                offenders.append(f"{rel}:{node.lineno} {node.value}")
    assert not offenders, "설정 이름은 config 의 *_ENV 상수로 쓴다: " + ", ".join(offenders)


def test_config_imports_stdlib_only():
    """``_jit`` 가 일찍 부르므로 config 는 코어의 어떤 모듈도 import 하지 않는다."""
    tree = ast.parse(Path(config.__file__).read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "상대 import 금지"
            roots.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
    assert roots <= {"__future__", "collections", "dataclasses", "os", "pathlib", "re"}, roots


# ── DSN 이 로그·git 에 새지 않는다 ─────────────────────────────────────────────────────────────

_BAD_URL = "postgresql+psycopg2://u:FAKEPW@h/db"


class _DriverError(Exception):
    pass


@pytest.mark.parametrize(
    ("dsn", "message"),
    [
        (_BAD_URL, f'missing "=" after "{_BAD_URL}" in connection info string'),
        ("postgresql://u:FAKEPW/x@h/db", 'invalid integer value "FAKEPW" for option "port"'),
        ("host=h password=FAKEPW x", 'missing "=" after "FAKEPW" in connection info string'),
    ],
)  # fmt: skip
def test_connect_errors_never_quote_the_password(monkeypatch, caplog, dsn, message):
    def connect(*_a, **_k):
        raise _DriverError(message)

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=connect))
    monkeypatch.setenv(config.DSN_ENV, dsn)
    with pytest.raises(_DriverError) as err:
        db.connect()
    assert "FAKEPW" not in "".join(traceback.format_exception(err.value))
    with caplog.at_level("WARNING"):
        assert runindex.upsert({"run_id": "r", "event": "start"}) is False
    assert "index upsert failed" in caplog.text and "FAKEPW" not in caplog.text


def test_ordinary_connect_errors_are_kept(monkeypatch):
    original = _DriverError('connection to server at "h", port 5432 failed: Connection refused')
    assert config.redact_dsn_error(original, "postgresql://u:FAKEPW@h/db") is original


def test_core_settings_repr_hides_the_dsn():
    got = config.CoreSettings.from_env({config.DSN_ENV: "postgresql://u:FAKEPW@h/db"})
    assert "FAKEPW" not in repr(got) and got.dsn is not None


def test_redaction_gives_dsn_advice_only_for_parse_errors():
    dsn = "postgresql://quant:quant@h/db"
    plain = config.redact_dsn_error(_DriverError('database "quant" does not exist'), dsn)
    assert "may contain the password" in str(plain) and "+driver" not in str(plain)
    parse = config.redact_dsn_error(_DriverError(f'missing "=" after "{dsn}"'), dsn)
    assert "+driver" in str(parse)
