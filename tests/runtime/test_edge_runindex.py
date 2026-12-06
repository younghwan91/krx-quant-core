"""runtime.runindex — DB 없이 가짜 연결로 색인 경로·실패 흡수·JSONL 재동기화를 본다."""

from __future__ import annotations

import json
import sys
from datetime import date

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


def test_upsert_start_and_end_choose_their_statements(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr(runindex, "_connect", lambda: conn)
    assert runindex.upsert({"run_id": "r", "label": "a", "event": "start"}) is True
    assert runindex.upsert({"run_id": "r", "label": "a", "event": "end"}) is True
    assert runindex.upsert({"run_id": "r", "label": "a"}) is True  # event 없음 → end 로 본다
    sqls = [sql for sql, _ in conn.log]
    assert sqls == [runindex.DDL, runindex._UPSERT_START,
                    runindex.DDL, runindex._UPSERT_END,
                    runindex.DDL, runindex._UPSERT_END]
    assert conn.commits == 3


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
    ids = [params["run_id"] for sql, params in conn.log if sql != runindex.DDL]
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
