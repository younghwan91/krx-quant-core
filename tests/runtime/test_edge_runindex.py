"""runtime.runindex — DB 없이 가짜 연결로 색인 경로·실패 흡수·JSONL 재동기화를 본다."""

from __future__ import annotations

import json
import sys
from datetime import date

import numpy as np
import pytest

from krx_quant_core.runtime import runindex


class _Cursor:
    def __init__(self, log: list, fail: bool) -> None:
        self.log = log
        self.fail = fail

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def execute(self, sql: str, params: dict | None = None) -> None:
        if self.fail:
            raise RuntimeError("connection reset")
        self.log.append((sql, params))

    def executemany(self, sql: str, params_seq: list) -> None:
        if self.fail:
            raise RuntimeError("connection reset")
        self.log.append(("executemany", len(params_seq)))
        self.log.extend((sql, p) for p in params_seq)


class _Conn:
    def __init__(self, fail: bool = False) -> None:
        self.log: list = []
        self.commits = 0
        self.fail = fail

    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def cursor(self) -> _Cursor:
        return _Cursor(self.log, self.fail)

    def commit(self) -> None:
        self.commits += 1


def test_params_serialises_result_and_whole_row():
    row = {"run_id": "r1", "label": "a", "event": "end", "status": "ok",
           "result": {"sharpe": 1.5, "asof": date(2026, 8, 17)}}
    p = runindex._params(row)
    assert p["run_id"] == "r1" and p["status"] == "ok"
    assert p["repo"] is None and p["git_sha"] is None and p["ts"] is None
    assert json.loads(p["result"]) == {"sharpe": 1.5, "asof": "2026-08-17"}
    assert json.loads(p["row"])["event"] == "end"


def test_params_missing_result_is_json_null():
    assert runindex._params({"run_id": "x"})["result"] == "null"


@pytest.fixture(autouse=True)
def _fresh_ddl_memo():
    runindex._DDL_DONE.clear()
    yield
    runindex._DDL_DONE.clear()


def _sqls(conn: _Conn) -> list:
    return [sql for sql, _ in conn.log if sql != "executemany"]


def test_upsert_start_and_end_choose_their_statements(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr(runindex, "_connect", lambda: conn)
    assert runindex.upsert({"run_id": "r", "label": "a", "event": "start"}) is True
    assert runindex.upsert({"run_id": "r", "label": "a", "event": "end"}) is True
    assert runindex.upsert({"run_id": "r", "label": "a"}) is True  # event 없음 → end 로 본다
    # DDL 은 프로세스(DSN)마다 처음 한 번만(감사 L13)
    assert _sqls(conn) == [runindex.DDL, runindex._UPSERT_START,
                           runindex._UPSERT_END, runindex._UPSERT_END]
    assert conn.commits == 3


def test_upsert_reissues_ddl_after_a_failure(monkeypatch):
    ok, bad = _Conn(), _Conn(fail=True)
    conns = iter([ok, bad, ok])
    monkeypatch.setattr(runindex, "_connect", lambda: next(conns))
    assert runindex.upsert({"run_id": "r", "event": "start"}) is True
    assert runindex.upsert({"run_id": "r", "event": "end"}) is False  # 표가 지워졌을 수도
    assert runindex.upsert({"run_id": "r", "event": "end"}) is True
    assert _sqls(ok) == [runindex.DDL, runindex._UPSERT_START,
                         runindex.DDL, runindex._UPSERT_END]


def test_upsert_ddl_memo_is_per_dsn(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr(runindex, "_connect", lambda: conn)
    monkeypatch.setenv("KR_QUANT_DB", "postgresql://a")
    runindex.upsert({"run_id": "r", "event": "start"})
    monkeypatch.setenv("KR_QUANT_DB", "postgresql://b")
    runindex.upsert({"run_id": "r", "event": "start"})
    assert _sqls(conn).count(runindex.DDL) == 2


def test_write_batches_consecutive_rows_and_keeps_order():
    """같은 종류가 이어지는 행만 묶는다 — start·end 순서는 행 그대로."""
    conn = _Conn()
    rows = [
        {"run_id": "a", "event": "start"}, {"run_id": "b", "event": "start"},
        {"run_id": "a", "event": "end"}, {"run_id": "b"},
        {"run_id": "c", "event": "start"}, {"run_id": "c", "event": "end"},
    ]  # fmt: skip
    runindex._write(conn, rows)
    batches = [n for sql, n in conn.log if sql == "executemany"]
    assert batches == [2, 2, 1, 1]
    flat = [(sql, p["run_id"]) for sql, p in conn.log if sql not in ("executemany", runindex.DDL)]
    S, E = runindex._UPSERT_START, runindex._UPSERT_END
    assert flat == [(S, "a"), (S, "b"), (E, "a"), (E, "b"), (S, "c"), (E, "c")]
    assert [runindex._params(r) for r in rows] == [p for sql, p in conn.log
                                                   if sql in (S, E)]  # fmt: skip


def test_upsert_swallows_connect_errors(monkeypatch):
    def boom():
        raise OSError("could not connect")

    monkeypatch.setattr(runindex, "_connect", boom)
    assert runindex.upsert({"run_id": "r", "event": "start"}) is False


def test_upsert_swallows_execute_errors(monkeypatch):
    conn = _Conn(fail=True)
    monkeypatch.setattr(runindex, "_connect", lambda: conn)
    assert runindex.upsert({"run_id": "r", "event": "start"}) is False
    assert conn.commits == 0


def test_dsn_set_but_psycopg_missing_is_skipped(monkeypatch):
    monkeypatch.setenv("KR_QUANT_DB", "postgresql://nobody@127.0.0.1:1/none")
    monkeypatch.setitem(sys.modules, "psycopg", None)  # import psycopg → ImportError
    assert runindex._connect() is None
    assert runindex.upsert({"run_id": "r", "event": "start"}) is False


def test_sync_without_db_raises_even_with_no_runs(tmp_path, monkeypatch):
    monkeypatch.delenv("KR_QUANT_DB", raising=False)
    monkeypatch.delenv("KQC_RUNS_ROOT", raising=False)
    with pytest.raises(RuntimeError, match="KR_QUANT_DB"):
        runindex.sync(tmp_path)


def test_sync_skips_corrupt_lines_and_counts_rows(tmp_path, monkeypatch):
    monkeypatch.delenv("KQC_RUNS_ROOT", raising=False)
    runs = tmp_path / "research" / "runs"
    (runs / "b").mkdir(parents=True)
    (runs / "a").mkdir()
    (runs / "a" / "RUNS.jsonl").write_text(
        json.dumps({"run_id": "a1", "label": "a", "event": "start"}) + "\n"
        + "{ truncated\n"
        + "\n"
        + json.dumps({"run_id": "a1", "label": "a", "event": "end", "result": {"x": 1}}) + "\n",
        encoding="utf-8",
    )
    (runs / "b" / "RUNS.jsonl").write_text(
        json.dumps({"run_id": "b1", "label": "b", "event": "start"}) + "\n", encoding="utf-8"
    )
    (runs / "b" / "notes.txt").write_text("ignored", encoding="utf-8")
    conn = _Conn()
    monkeypatch.setattr(runindex, "_connect", lambda: conn)
    assert runindex.sync(tmp_path) == 3
    ids = [params["run_id"] for sql, params in conn.log if sql not in (runindex.DDL, "executemany")]
    assert ids == ["a1", "a1", "b1"]  # 레이블 디렉터리 정렬 순
    assert conn.commits == 1


def test_sync_honours_runs_root_env(tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    (other / "research" / "runs" / "a").mkdir(parents=True)
    (other / "research" / "runs" / "a" / "RUNS.jsonl").write_text(
        json.dumps({"run_id": "z", "label": "a", "event": "start"}) + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("KQC_RUNS_ROOT", str(other))
    conn = _Conn()
    monkeypatch.setattr(runindex, "_connect", lambda: conn)
    assert runindex.sync(tmp_path / "repo-without-runs") == 1


def test_params_turn_nan_into_null_because_jsonb_rejects_it():
    row = {"event": "end", "run_id": "r", "result": {"sharpe": float("nan"), "x": [1.5, -np.inf]}}
    p = runindex._params(row)
    assert json.loads(p["result"], parse_constant=pytest.fail) == {"sharpe": None, "x": [1.5, None]}
    assert json.loads(p["row"], parse_constant=pytest.fail)["result"]["sharpe"] is None
    assert np.isnan(row["result"]["sharpe"])  # 원본 행은 그대로
