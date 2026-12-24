"""마감 지연일(수능)과 낡은 캐시 — 조용히 틀린 종가·빠진 날을 내던 경로(sqlite 가짜 DB)."""

from __future__ import annotations

import sqlite3
import warnings
from datetime import date

import numpy as np
import pytest

from krx_quant_core import data as D
from krx_quant_core.data import daily as daily_mod
from krx_quant_core.data.intraday import is_delayed_close

CSAT, NEXT = date(2026, 11, 19), date(2026, 11, 20)
PRICE_TABLES = ("daily_bars", "daily_bars_adjusted", "daily_bars_raw")


@pytest.fixture
def db():
    con = sqlite3.connect(":memory:")
    con.execute(
        "create table minute_bars (code text, ts timestamp, open int, high int, low int, "
        "close int, volume int, trade_value real)"
    )
    for t in PRICE_TABLES:
        con.execute(
            f"create table {t} (code text, date date, open real, high real, low real, close real, "
            "volume int, trade_value int)"
        )
    con.execute("create table supply_demand (code text, date date, close int, flu_rt real)")
    con.execute("create table stocks (code text)")
    con.execute("create table delisted_stocks (code text)")
    con.execute("create table kind_delistings (code text)")
    con.execute("create table corporate_actions (code text, date date, upd_rt real, kind text)")
    con.execute("insert into stocks values ('005930')")
    return con


def _bar(con, day, hms, price, code="005930"):
    con.execute(
        "insert into minute_bars values (?,?,?,?,?,?,10,1.0)",
        (code, f"{day} {hms}", price, price, price, price),
    )


def _daily(con, day, price, code="005930", tables=PRICE_TABLES):
    for t in tables:
        con.execute(
            f"insert into {t} values (?,?,?,?,?,?,1,1)",
            (code, str(day), price, price, price, price),
        )


def _csat_bars(con):
    """10:00 개장, 15:21~15:32 연속매매, 16:30 종가 단일가, 이후 애프터마켓."""
    _bar(con, CSAT, "10:00:00", 10000)
    for m in range(21, 33):
        _bar(con, CSAT, f"15:{m}:00", 10200)
    _bar(con, CSAT, "16:30:00", 11000)
    _bar(con, CSAT, "17:30:00", 12000)
    _daily(con, CSAT, 10000)


def test_delayed_close_rule_separates_real_days():
    assert is_delayed_close(6681, 917) and is_delayed_close(12182, 2535)  # 2025·2026 수능 실측
    assert not is_delayed_close(0, 0) and not is_delayed_close(1, 2500)  # 평일은 0~1행
    assert is_delayed_close(9, 1) and not is_delayed_close(1, 1)  # 한 종목만 읽었을 때


def test_regular_session_runs_to_1632_on_csat_day(db):
    _csat_bars(db)
    bars = D.regular_session_bars(CSAT, CSAT, conn=db)
    assert bars["close"].tolist() == [11000.0] and bars["volume"].tolist() == [140.0]
    day = D.load_minute_bars(CSAT, session="regular", conn=db, store=False, today=NEXT)
    assert day.cols["close"][-1] == 11000 and len(day) == 14
    daily = D.load_daily_bars(CSAT, CSAT, session="regular", conn=db, store=False)
    assert daily["close"].tolist() == [11000.0] and daily["regular_ok"].tolist() == [True]


def test_base_price_after_csat_day_uses_1630_auction(db):
    _csat_bars(db)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # 수급표가 아직 비어 있다
        got = D.base_price(NEXT, ["005930"], conn=db)
    assert got["base"].tolist() == [11000.0] and got["src"].tolist() == ["minute_bars"]
    # 16:30 단일가가 없으면(수집이 끊김) 15:32 연속매매 가격을 종가로 내지 않는다.
    db.execute("delete from minute_bars where ts >= '2026-11-19 16:00:00'")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        assert np.isnan(D.base_price(NEXT, ["005930"], conn=db)["base"][0])


def test_restored_close_is_not_taken_from_a_later_day(db):
    """다음 거래일(10-14) 수급 적재가 빠졌으면 그다음 날 항등식을 쓰지 않는다."""
    days = [date(2026, 10, d) for d in (13, 14, 15)]
    for d, p in zip(days, (10500, 12000, 12000), strict=True):
        _daily(db, d, p)
    db.execute("insert into supply_demand values ('005930', '2026-10-13', 10500, 0)")
    db.execute("insert into supply_demand values ('005930', '2026-10-15', 12000, 0)")
    first = D.load_daily_bars(days[0], days[0], session="regular", conn=db, store=False)
    assert first["close_ok"].tolist() == [False]
    # flu_rt 단위는 0.01% — 2000 = +20%
    db.execute("insert into supply_demand values ('005930', '2026-10-14', 12000, 2000)")
    first = D.load_daily_bars(days[0], days[0], session="regular", conn=db, store=False)
    assert first["close_ok"].tolist() == [True] and first["close"].tolist() == [10000.0]


def test_opt_out_does_not_trust_a_cache_made_before_the_year_ended(db, tmp_path, monkeypatch):
    st = D.ColumnStore("daily_bars_adjusted", root=tmp_path)
    kw = {"conn": db, "store": st, "fingerprint_closed_years": False}
    _daily(db, "2025-12-18", 100)
    monkeypatch.setattr(daily_mod, "_today_kst", lambda: date(2025, 12, 18))
    D.load_daily_bars("2025-01-01", "2025-12-31", **kw)
    _daily(db, "2025-12-30", 110)
    monkeypatch.setattr(daily_mod, "_today_kst", lambda: date(2026, 1, 5))
    assert len(D.load_daily_bars("2025-01-01", "2025-12-31", **kw)) == 2
    monkeypatch.setattr(daily_mod, "_cache_fingerprint", pytest.fail)  # 이제는 지문을 건너뛴다
    assert len(D.load_daily_bars("2025-01-01", "2025-12-31", **kw)) == 2


def test_opt_out_stamps_a_matching_cache_from_an_older_version(db, tmp_path, monkeypatch):
    st = D.ColumnStore("daily_bars_adjusted", root=tmp_path)
    monkeypatch.setattr(daily_mod, "_today_kst", lambda: date(2026, 1, 5))
    _daily(db, "2025-12-18", 100)
    D.load_daily_bars("2025-01-01", "2025-12-31", conn=db, store=st)
    meta = st.path("2025") / "meta.json"
    text = meta.read_text(encoding="utf-8")
    meta.write_text(text.replace('"checked"', '"old"').replace('"table"', '"old2"'), "utf-8")
    kw = {"conn": db, "store": st, "fingerprint_closed_years": False}
    fetches: list[int] = []
    real = daily_mod._fetch
    monkeypatch.setattr(daily_mod, "_fetch", lambda *a: fetches.append(1) or real(*a))
    D.load_daily_bars("2025-01-01", "2025-12-31", **kw)
    monkeypatch.setattr(daily_mod, "_cache_fingerprint", pytest.fail)
    assert len(D.load_daily_bars("2025-01-01", "2025-12-31", **kw)) == 1
    assert fetches == []  # 옛 캐시는 확인만 하고 다시 받지 않는다


def test_shared_store_does_not_mix_adjusted_and_raw(db, tmp_path, monkeypatch):
    monkeypatch.setattr(daily_mod, "_today_kst", lambda: date(2026, 1, 5))
    st = D.ColumnStore("shared", root=tmp_path)
    _daily(db, "2025-06-02", 50, tables=("daily_bars_adjusted",))
    _daily(db, "2025-06-02", 100, tables=("daily_bars",))
    kw = {"conn": db, "store": st, "fingerprint_closed_years": False}
    for adjusted, want in ((True, 50.0), (False, 100.0), (True, 50.0)):
        got = D.load_daily_bars("2025-01-01", "2025-12-31", adjusted=adjusted, **kw)
        assert got["close"].tolist() == [want]


def test_refresh_of_incomplete_day_drops_the_older_cache(db, tmp_path):
    st = D.ColumnStore("minute_bars", root=tmp_path)
    kw = {"conn": db, "store": st, "today": date(2026, 10, 14)}
    day = date(2026, 10, 12)
    _bar(db, day, "09:00:00", 100)
    D.load_minute_bars(day, require_complete=False, **kw)
    db.execute("update minute_bars set close = 999")
    for refresh in (True, False):
        with pytest.warns(D.IncompleteDayWarning):
            got = D.load_minute_bars(day, refresh=refresh, **kw)
        assert np.asarray(got.cols["close"]).tolist() == [999]


def test_calendar_without_store_reads_the_given_database(db, tmp_path):
    other = sqlite3.connect(":memory:")
    other.execute("create table daily_bars (code text, date date)")
    other.execute("insert into daily_bars values ('005930', '2026-01-05')")
    _daily(db, "2026-01-02", 1)
    today = date(2026, 1, 3)
    first = D.trading_calendar(conn=db, store=False, today=today)
    second = D.trading_calendar(conn=other, store=False, today=today)
    assert first.is_session(date(2026, 1, 2)) and not second.is_session(date(2026, 1, 2))


def test_only_possible_csat_days_cost_a_query(db):
    seen: list[str] = []
    db.set_trace_callback(seen.append)
    D.regular_session_bars(date(2026, 10, 12), date(2026, 10, 16), conn=db)
    assert not any("count(" in q for q in seen)
    D.regular_session_bars(CSAT, CSAT, conn=db)
    assert sum("count(" in q for q in seen) == 1


def test_forget_keeps_readers_on_one_generation(tmp_path):
    """비운 뒤 다시 써도, 옛 세대를 읽던 독자가 새 파일과 섞어 읽지 않는다."""
    st = D.ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.zeros(3), "b": np.zeros(3)})
    pinned = st.meta("k")["gen"]
    with st.lock("k"):
        st.forget("k")
    assert not st.has("k", ["a"])
    st.write("k", {"a": np.ones(3), "b": np.ones(3)})
    assert st.meta("k")["gen"] > pinned
    assert st._read_gen("k", pinned, ["a", "b"], [], False)["b"].tolist() == [0, 0, 0]


def test_load_day_survives_a_cache_emptied_before_the_read(db, tmp_path, monkeypatch):
    st = D.ColumnStore("minute_bars", root=tmp_path)
    day = date(2026, 10, 12)
    kw = {"conn": db, "store": st, "today": date(2026, 10, 14)}
    _bar(db, day, "19:59:00", 100)
    D.load_minute_bars(day, **kw)
    real = st.read

    def emptied(*a, **k):
        with st.lock(day.isoformat()):
            st.forget(day.isoformat())
        return real(*a, **k)

    monkeypatch.setattr(st, "read", emptied)
    assert len(D.load_minute_bars(day, **kw)) == 1
