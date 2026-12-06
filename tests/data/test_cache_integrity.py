"""열 캐시 무결성(이슈 #55, 감사 D9·D10·D11·L15) — 세대 혼합, 지문 범위, 부분 수집일, 접속 타임아웃.

캐시가 최신이고 일관될 때의 출력은 그대로여야 한다(캐시 미스·적중·캐시 없음이 바이트 같다).
값이 바뀌는 것은 캐시가 낡았거나 섞였던 경우뿐이다. DB 는 sqlite·가짜 드라이버로만 흉내 낸다.
"""

from __future__ import annotations

import sqlite3
import sys
import types
import warnings
from datetime import date

import numpy as np
import pandas as pd
import pytest

from krx_quant_core import data as D
from krx_quant_core.data import daily as daily_mod
from krx_quant_core.data import db as db_mod
from krx_quant_core.data import store as store_mod

DAY = date(2026, 10, 7)  # 애프터마켓 이후 — 분봉은 19:30 뒤 봉까지 있어야 완결
OLD_DAY = date(2026, 9, 1)  # 애프터마켓 이전 — 분봉은 15:30 종가 봉이면 완결
TODAY = date(2026, 10, 8)


def _no_db(*_a, **_k):
    raise AssertionError("DB must not be touched on a cache hit")


# ── 픽스처 ────────────────────────────────────────────────────────────────────────────────


def _daily_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    rng = np.random.default_rng(3)
    for t in ("daily_bars", "daily_bars_adjusted"):
        con.execute(
            f"create table {t} (code text, date date, open real, high real, low real, close real, "
            "volume int, trade_value int)"
        )
        rows = []
        for d in pd.bdate_range("2025-12-15", "2026-10-08"):
            for code in ("000660", "005930", "0155E0"):
                c = float(1000 + rng.integers(0, 500)) + 0.25
                rows.append((code, d.date().isoformat(), c - 3, c + 7, c - 9, c,
                             int(rng.integers(1, 10**6)), int(rng.integers(1, 10**5))))  # fmt: skip
        con.executemany(f"insert into {t} values (?,?,?,?,?,?,?,?)", rows)
    con.commit()
    return con


def _intraday_db(days=(DAY,), *, tick_end="15:19", bar_times=None) -> sqlite3.Connection:
    """체결·분봉 테이블. 체결은 09:00 부터 ``tick_end`` 까지, 분봉은 ``bar_times`` 시각들."""
    con = sqlite3.connect(":memory:")
    con.execute(
        "create table ticks (code text, ts timestamp, seq int, price int, volume int, side int, "
        "strength real, cum_volume int, best_bid int, best_ask int)"
    )
    con.execute(
        "create table minute_bars (code text, ts timestamp, open real, high real, low real, "
        "close real, volume int, trade_value real)"
    )
    for day in days:
        _add_ticks(con, day, "09:00", tick_end)
        for hm in bar_times or ["09:00", "09:01", "15:30", "19:59"]:
            for code in ("000660", "005930"):
                con.execute(
                    "insert into minute_bars values (?,?,?,?,?,?,?,?)",
                    (code, f"{day} {hm}:00", 1000, 1010, 990, 1005, 10, 10050.0),
                )
    con.commit()
    return con


def _add_ticks(con, day, start, end, codes=("000660", "005930")):
    h0, m0 = map(int, start.split(":"))
    h1, m1 = map(int, end.split(":"))
    for code in codes:
        lo, hi = h0 * 3600 + m0 * 60, h1 * 3600 + m1 * 60
        for k, s in enumerate([*range(lo, hi, 600), hi]):  # 10분 간격 + 끝 시각
            ts = f"{day} {s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
            con.execute("insert into ticks values (?,?,?,?,?,?,?,?,?,?)",
                        (code, ts, k, 1000 + k, 1 + k, 1, 100.0, k, 999, 1001))  # fmt: skip


# ── 캐시가 최신일 때 바이트 동일 ────────────────────────────────────────────────────────────


def test_daily_fresh_cache_is_byte_identical_to_db(tmp_path, monkeypatch):
    con = _daily_db()
    st = D.ColumnStore("daily_bars_adjusted", version=daily_mod._BARS_VERSION, root=tmp_path)
    real = daily_mod.fetch_frame
    calls: list[int] = []

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    for kw in ({}, {"codes": ["0155E0", "005930"]}):
        ref = D.load_daily_bars("2025-12-20", "2026-10-08", conn=con, store=False, **kw)
        miss = D.load_daily_bars("2025-12-20", "2026-10-08", conn=con, store=st, **kw)
        calls.clear()
        monkeypatch.setattr(daily_mod, "fetch_frame", counting)
        hit = D.load_daily_bars("2025-12-20", "2026-10-08", conn=con, store=st, **kw)
        monkeypatch.setattr(daily_mod, "fetch_frame", real)
        assert not calls  # 적중은 지문 쿼리만
        pd.testing.assert_frame_equal(miss, ref, check_exact=True)
        pd.testing.assert_frame_equal(hit, ref, check_exact=True)


@pytest.mark.parametrize("loader", [D.load_ticks, D.load_minute_bars])
def test_intraday_fresh_cache_is_byte_identical_to_db(tmp_path, monkeypatch, loader):
    con = _intraday_db()
    st = D.ColumnStore("x", root=tmp_path)
    ref = loader(DAY, conn=con, store=False, today=TODAY)
    with warnings.catch_warnings():
        warnings.simplefilter("error", D.IncompleteDayWarning)  # 완결 날은 경고 없이 캐시
        miss = loader(DAY, conn=con, store=st, today=TODAY)
    assert st.columns(DAY.isoformat())
    monkeypatch.setattr("krx_quant_core.data.intraday.connect", _no_db)
    hit = loader(DAY, store=st, today=TODAY)
    for got in (miss, hit):
        assert list(got.codes) == list(ref.codes)
        np.testing.assert_array_equal(got.ptr, ref.ptr)
        for k, v in ref.cols.items():
            a = np.asarray(got.cols[k])
            assert a.dtype == v.dtype and a.tobytes() == np.asarray(v).tobytes()


# ── D9: 한 세대에서만 읽는다 ──────────────────────────────────────────────────────────────


def _swap_on_first_load(monkeypatch, swap):
    """``np.load`` 첫 호출 직전에 ``swap()``(다른 프로세스의 세대 교체 흉내)을 한 번 끼운다."""
    real = np.load
    fired = []

    def load(*a, **k):
        if not fired:
            fired.append(1)
            swap()
        return real(*a, **k)

    monkeypatch.setattr(store_mod.np, "load", load)
    return fired


def test_store_read_heap_columns_from_one_generation(tmp_path):
    st = D.ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.arange(3)}, aux={"idx": np.arange(2)})
    got = st.read("k", ["a"], heap=["idx"])
    assert list(got) == ["a", "idx"]
    assert isinstance(got["a"], np.memmap) and not isinstance(got["idx"], np.memmap)
    got["idx"][0] = 9  # 힙 복사본은 쓸 수 있다
    with pytest.raises(ValueError):
        got["a"][0] = 9


def test_store_read_survives_swap_between_meta_and_files(tmp_path, monkeypatch):
    st = D.ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.zeros(3)}, aux={"n": np.array([0])})
    other = D.ColumnStore("x", root=tmp_path)  # 다른 프로세스 흉내(같은 디렉터리)

    def swap_once():
        other.write("k", {"a": np.ones(5)}, aux={"n": np.array([1])}, replace=True)

    fired = _swap_on_first_load(monkeypatch, swap_once)
    got = st.read("k", ["a"], heap=["n"])
    assert fired and int(got["n"][0]) == 0 and len(got["a"]) == 3  # 고정한 옛 세대 하나에서만
    monkeypatch.undo()
    assert int(st.read("k", ["n"])["n"][0]) == 1


def test_store_read_retries_whole_snapshot_when_generation_pruned(tmp_path, monkeypatch):
    st = D.ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.zeros(3)}, aux={"n": np.array([0])})
    other = D.ColumnStore("x", root=tmp_path)

    def swap_twice():  # 두 번 교체 → 읽으려던 g0 이 지워진다
        for g in (1, 2):
            other.write("k", {"a": np.full(3 + g, g)}, aux={"n": np.array([g])}, replace=True)

    _swap_on_first_load(monkeypatch, swap_twice)
    got = st.read("k", ["a"], heap=["n"])
    assert int(got["n"][0]) == 2 and len(got["a"]) == 5 and (np.asarray(got["a"]) == 2).all()
    with pytest.raises(FileNotFoundError):  # 세대가 그대로인데 없는 열은 그대로 실패
        st.read("k", ["missing"])


def test_daily_codes_and_code_idx_come_from_one_generation(tmp_path, monkeypatch):
    con = _daily_db()
    st = D.ColumnStore("daily_bars_adjusted", version=daily_mod._BARS_VERSION, root=tmp_path)
    ref = D.load_daily_bars("2026-01-01", "2026-10-08", conn=con, store=st)
    other = D.ColumnStore("daily_bars_adjusted", version=daily_mod._BARS_VERSION, root=tmp_path)
    cur = other.read("2026", ["code_idx", "date", *D.DAILY_COLUMNS], mmap=False, heap=["codes"])

    def swap():  # 신규 상장 코드가 정렬 앞에 끼면 code_idx 가 한 칸씩 밀린다
        rows = {k: v for k, v in cur.items() if k != "codes"}
        rows["code_idx"] = cur["code_idx"] + 1
        codes = np.array(["000001", *cur["codes"]], dtype="<U6")
        fp = other.meta("2026")["info"]["fingerprint"]
        other.write("2026", rows, aux={"codes": codes}, info={"fingerprint": fp}, replace=True)

    fired = _swap_on_first_load(monkeypatch, swap)
    got = D.load_daily_bars("2026-01-01", "2026-10-08", conn=con, store=st)
    assert fired and st.meta("2026")["gen"] == 1  # 교체는 읽는 도중에 일어났다
    pd.testing.assert_frame_equal(got, ref, check_exact=True)  # 라벨이 밀리지 않았다
    monkeypatch.undo()
    again = D.load_daily_bars("2026-01-01", "2026-10-08", conn=con, store=st)
    pd.testing.assert_frame_equal(  # 새 세대도 그 세대 안에서는 일관된다
        again.assign(code=again["code"].astype(str)), ref.assign(code=ref["code"].astype(str))
    )


def test_intraday_codes_ptr_and_rows_come_from_one_generation(tmp_path, monkeypatch):
    con = _intraday_db()
    st = D.ColumnStore("ticks", root=tmp_path)
    ref = D.load_ticks(DAY, conn=con, store=st, today=TODAY)
    key = DAY.isoformat()
    other = D.ColumnStore("ticks", root=tmp_path)
    cur = other.read(key, ["sec", *D.TICKS.names], mmap=False, heap=["codes", "ptr"])

    def swap():  # 재수집으로 앞 종목 행이 생긴 새 세대
        extra = 5
        rows = {k: np.r_[v[:extra], v] for k, v in cur.items() if k not in ("codes", "ptr")}
        codes = np.array(["000001", *cur["codes"]], dtype="<U6")
        ptr = np.r_[0, cur["ptr"] + extra].astype(np.int64)
        other.write(key, rows, aux={"codes": codes, "ptr": ptr}, replace=True)

    fired = _swap_on_first_load(monkeypatch, swap)
    got = D.load_ticks(DAY, store=st, today=TODAY, conn=con)
    assert fired and st.meta(key)["gen"] == 1
    assert list(got.codes) == list(ref.codes)
    np.testing.assert_array_equal(got.ptr, ref.ptr)
    for k in ref.cols:
        np.testing.assert_array_equal(got.cols[k], ref.cols[k])
    monkeypatch.undo()
    again = D.load_ticks(DAY, store=st, today=TODAY, conn=con)
    assert list(again.codes) == ["000001", *ref.codes] and len(again) == len(ref) + 5


# ── D10: 지문이 OHLC·거래대금 정정을 본다 ──────────────────────────────────────────────────


@pytest.mark.parametrize("col", ["open", "high", "low", "trade_value"])
def test_daily_cache_invalidated_by_single_value_correction(tmp_path, col):
    con = _daily_db()
    st = D.ColumnStore("daily_bars_adjusted", version=daily_mod._BARS_VERSION, root=tmp_path)
    before = D.load_daily_bars("2026-01-01", "2026-10-08", conn=con, store=st)
    con.execute(
        f"update daily_bars_adjusted set {col} = {col} + 1 "
        "where code='005930' and date='2026-03-03'"
    )
    after = D.load_daily_bars("2026-01-01", "2026-10-08", conn=con, store=st)
    pd.testing.assert_frame_equal(
        after, D.load_daily_bars("2026-01-01", "2026-10-08", conn=con, store=False),
        check_exact=True,
    )  # fmt: skip
    row = (after.code == "005930") & (after.date == pd.Timestamp("2026-03-03"))
    assert after.loc[row, col].item() == before.loc[row, col].item() + 1
    assert st.meta("2026")["gen"] == 1


def test_public_fingerprint_unchanged_and_cache_version_bumped(tmp_path, monkeypatch):
    con = _daily_db()
    lo, hi = date(2026, 1, 1), date(2026, 12, 31)
    fp = daily_mod._fingerprint(con, "daily_bars_adjusted", lo, hi)
    full = daily_mod._cache_fingerprint(con, "daily_bars_adjusted", lo, hi)
    # swing-it 연구 스크립트가 저장해 둔 4값 지문은 그대로, 캐시 지문은 그 뒤에 네 합을 더한다
    assert len(fp) == 4 and full[:4] == fp and len(full) == 4 + len(daily_mod._FP_EXTRA)
    monkeypatch.setenv("KQC_DATA", str(tmp_path))
    D.load_daily_bars("2026-01-01", "2026-01-31", conn=con)
    assert (tmp_path / "daily_bars_adjusted" / "v2" / "2026" / "meta.json").exists()
    assert not (tmp_path / "daily_bars_adjusted" / "v1").exists()


# ── D11: 부분 수집일은 굳히지 않는다 ────────────────────────────────────────────────────────


def test_partial_tick_day_not_cached_and_warns(tmp_path):
    con = _intraday_db(tick_end="11:00")  # 11 시에 수집기가 죽었다
    st = D.ColumnStore("ticks", root=tmp_path)
    with pytest.warns(D.IncompleteDayWarning, match="ticks 2026-10-07: last row 11:00:00"):
        part = D.load_ticks(DAY, conn=con, store=st, today=TODAY)
    assert not st.columns(DAY.isoformat())
    with pytest.warns(D.IncompleteDayWarning):  # codes 를 줘도 잘라서 낸다
        sub = D.load_ticks(DAY, conn=con, store=st, today=TODAY, codes=["005930"])
    assert list(sub.codes) == ["005930"]
    _add_ticks(con, DAY, "11:10", "15:19")  # 스풀 재적재로 채워졌다
    with warnings.catch_warnings():
        warnings.simplefilter("error", D.IncompleteDayWarning)
        full = D.load_ticks(DAY, conn=con, store=st, today=TODAY)
    assert len(full) > len(part) and st.columns(DAY.isoformat())  # 이제 완결 → 캐시


def test_partial_day_old_behaviour_is_opt_out(tmp_path):
    con = _intraday_db(tick_end="11:00")
    st = D.ColumnStore("ticks", root=tmp_path)
    with warnings.catch_warnings():
        warnings.simplefilter("error", D.IncompleteDayWarning)
        D.load_ticks(DAY, conn=con, store=st, today=TODAY, require_complete=False)
    assert st.columns(DAY.isoformat())


def test_minute_bars_aftermarket_day_needs_late_bars(tmp_path):
    # 애프터마켓일: 15:30 종가 봉만 있고 16:00~ 봉을 다음 거래일 런이 아직 안 채웠다
    con = _intraday_db(days=(DAY, OLD_DAY), tick_end="15:19",
                       bar_times=["09:00", "15:30", "16:05"])  # fmt: skip
    st = D.ColumnStore("minute_bars", root=tmp_path)
    with pytest.warns(D.IncompleteDayWarning, match="before 19:30:00"):
        D.load_minute_bars(DAY, conn=con, store=st, today=TODAY)
    assert not st.columns(DAY.isoformat())
    with warnings.catch_warnings():  # 애프터마켓 전 날은 15:30 종가 봉이면 완결
        warnings.simplefilter("error", D.IncompleteDayWarning)
        D.load_minute_bars(OLD_DAY, conn=con, store=st, today=TODAY)
    assert st.columns(OLD_DAY.isoformat())


def test_minute_bars_without_close_bar_not_cached(tmp_path):
    con = _intraday_db(days=(OLD_DAY,), bar_times=["09:00", "14:59"])
    st = D.ColumnStore("minute_bars", root=tmp_path)
    with pytest.warns(D.IncompleteDayWarning, match="before 15:30:00"):
        D.load_minute_bars(OLD_DAY, conn=con, store=st, today=TODAY)
    assert not st.columns(OLD_DAY.isoformat())


def test_custom_spec_without_rule_keeps_old_behaviour(tmp_path):
    spec = D.DatasetSpec("ticks_custom", "ticks", D.TICKS.columns, order=D.TICKS.order)
    assert spec.complete_sec(DAY) is None
    con = _intraday_db(tick_end="09:30")
    st = D.ColumnStore("ticks_custom", root=tmp_path)
    D.load_day(spec, DAY, conn=con, store=st, today=TODAY)
    assert st.columns(DAY.isoformat())


def test_complete_sec_picks_latest_applicable_rule():
    assert D.MINUTE_BARS.complete_sec(date(2026, 9, 11)) == 15 * 3600 + 30 * 60
    assert D.MINUTE_BARS.complete_sec(D.AFTERMARKET_START) == 19 * 3600 + 30 * 60
    assert D.TICKS.complete_sec(DAY) == D.QUOTES.complete_sec(DAY) == 15 * 3600 + 15 * 60
    assert daily_mod.AFTERMARKET_START is D.AFTERMARKET_START == date(2026, 9, 14)


# ── L15: 접속 타임아웃 기본값 ────────────────────────────────────────────────────────────────


def _fake_driver(monkeypatch, name):
    seen: dict = {}
    mod = types.ModuleType(name)
    mod.connect = lambda target, **kw: seen.update(target=target, kw=kw) or "conn"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, name, mod)
    return seen


@pytest.mark.parametrize("driver", ["psycopg", "psycopg2"])
def test_connect_passes_default_timeout(monkeypatch, driver):
    if driver == "psycopg2":
        monkeypatch.setitem(sys.modules, "psycopg", None)  # psycopg 없음 → psycopg2 로
    seen = _fake_driver(monkeypatch, driver)
    assert db_mod.connect("postgresql://u@h/db") == "conn"
    assert seen["kw"] == {"connect_timeout": db_mod.CONNECT_TIMEOUT_S}
    assert seen["target"] == "postgresql://u@h/db"
    assert db_mod.CONNECT_TIMEOUT_S == 10


def test_connect_timeout_caller_and_dsn_win(monkeypatch):
    seen = _fake_driver(monkeypatch, "psycopg")
    db_mod.connect("postgresql://u@h/db", connect_timeout=3, autocommit=True)
    assert seen["kw"] == {"connect_timeout": 3, "autocommit": True}
    db_mod.connect("postgresql://u@h/db", connect_timeout=None)  # None = 드라이버 기본(무제한)
    assert seen["kw"] == {"connect_timeout": None}
    db_mod.connect("postgresql://u@h/db?connect_timeout=2")  # DSN 값을 인자로 덮지 않는다
    assert seen["kw"] == {}
    db_mod.connect("host=h dbname=db connect_timeout=2")
    assert seen["kw"] == {}
