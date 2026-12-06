"""``load_daily_bars(fingerprint_closed_years=False)`` 옵트인(감사 L12) — 지난 해 지문 쿼리 생략."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from krx_quant_core import data as D
from krx_quant_core.data import daily as daily_mod


def _db():
    con = sqlite3.connect(":memory:")
    con.execute(
        "create table daily_bars_adjusted (code text, date date, open real, high real, low real, "
        "close real, volume int, trade_value int, source text)"
    )
    rows = [
        ("005930", "2025-06-02", 100.0), ("000660", "2025-06-02", 50.0),
        ("005930", "2025-12-30", 101.0), ("005930", "2026-01-02", 102.0),
        ("000660", "2026-03-03", 55.0),
    ]  # fmt: skip
    con.executemany(
        "insert into daily_bars_adjusted values (?,?,?,?,?,?,1,1,'k')",
        [(c, d, x, x, x, x) for c, d, x in rows],
    )
    return con


@pytest.fixture
def fp_calls(monkeypatch):
    monkeypatch.setattr(daily_mod, "_today_kst", lambda: date(2026, 6, 1))
    calls: list[tuple[date, date]] = []
    real = daily_mod._cache_fingerprint

    def spy(conn, table, lo, hi):
        calls.append((lo, hi))
        return real(conn, table, lo, hi)

    monkeypatch.setattr(daily_mod, "_cache_fingerprint", spy)
    return calls


def _years(calls):
    return [lo.year for lo, _ in calls]


def test_default_still_fingerprints_every_year(fp_calls, tmp_path):
    con, st = _db(), D.ColumnStore("daily_bars_adjusted", root=tmp_path)
    D.load_daily_bars("2025-01-01", "2026-12-31", conn=con, store=st)
    D.load_daily_bars("2025-01-01", "2026-12-31", conn=con, store=st)
    assert _years(fp_calls) == [2025, 2026, 2025, 2026]


@pytest.mark.parametrize("codes", [None, ["000660"]])
def test_opt_out_skips_closed_years_and_returns_the_same(fp_calls, tmp_path, codes):
    con, st = _db(), D.ColumnStore("daily_bars_adjusted", root=tmp_path)
    base = D.load_daily_bars("2025-01-01", "2026-12-31", conn=con, store=st, codes=codes)
    fp_calls.clear()
    fast = D.load_daily_bars(
        "2025-01-01", "2026-12-31", conn=con, store=st, codes=codes,
        fingerprint_closed_years=False,
    )  # fmt: skip
    assert _years(fp_calls) == [2026]  # 올해만 지문
    assert fast.equals(base) and list(fast.dtypes) == list(base.dtypes)
    nocache = D.load_daily_bars("2025-01-01", "2026-12-31", conn=con, store=False, codes=codes)
    assert fast.equals(nocache)


def test_opt_out_still_fingerprints_a_closed_year_without_cache(fp_calls, tmp_path):
    con, st = _db(), D.ColumnStore("daily_bars_adjusted", root=tmp_path)
    got = D.load_daily_bars(
        "2025-01-01", "2026-12-31", conn=con, store=st, fingerprint_closed_years=False
    )
    assert _years(fp_calls) == [2025, 2026]  # 캐시가 없으니 만든다
    assert got.equals(D.load_daily_bars("2025-01-01", "2026-12-31", conn=con, store=False))


def test_opt_out_trusts_closed_year_cache_by_design(fp_calls, tmp_path):
    """옵트인의 대가 — 지난 해가 소급 수정돼도 캐시 그대로다(기본값은 본다)."""
    con, st = _db(), D.ColumnStore("daily_bars_adjusted", root=tmp_path)
    D.load_daily_bars("2025-01-01", "2025-12-31", conn=con, store=st)
    con.execute("update daily_bars_adjusted set close = 1 where date = '2025-06-02'")
    stale = D.load_daily_bars(
        "2025-01-01", "2025-12-31", conn=con, store=st, fingerprint_closed_years=False
    )
    fresh = D.load_daily_bars("2025-01-01", "2025-12-31", conn=con, store=st)
    assert (stale["close"] != 1).all()
    assert (fresh.loc[fresh["date"] == "2025-06-02", "close"] == 1).all()
