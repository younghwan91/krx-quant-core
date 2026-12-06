"""데이터 층 성능·메모리 패치(감사 M9·L10·L11·L14)가 옛 경로와 같은 결과를 내는지.

옛 구현을 테스트 안에 그대로 옮겨 무작위·경계 입력에서 바이트(또는 ``DataFrame.equals``)로 대조한다.
"""

from __future__ import annotations

import io
import sqlite3
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from krx_quant_core import data as D
from krx_quant_core.data import daily as daily_mod
from krx_quant_core.data import db as db_mod
from krx_quant_core.data import intraday as intraday_mod


def _same(a: np.ndarray, b: np.ndarray) -> bool:
    """모양·자료형·바이트가 모두 같은가(NaN 비트 포함)."""
    a, b = np.asarray(a), np.asarray(b)
    return a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes()


# ── M9 _snap_retro ──────────────────────────────────────────────────────────────────────────


def _old_snap_retro(obs, codes, days, events):
    """감사 M9 전 구현(정규장 이후 전 행 파이썬 루프)."""
    o = np.asarray(obs, dtype=np.float64)
    out = np.full(len(o), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        lr = np.where((o > 0) & np.isfinite(o), np.log(o), np.nan)
    d = np.asarray(days).astype("datetime64[D]")
    ok = np.isfinite(lr)
    out[ok & (np.abs(lr) <= daily_mod._SCALE_TOL)] = 1.0
    for i in np.flatnonzero(ok):
        ev = events.get(str(codes[i]))
        if ev is None:
            continue
        ed, ef = ev
        later = ef[ed > d[i]]
        if not len(later):
            continue
        cands = np.r_[1.0, np.cumprod(later)]
        err = np.abs(lr[i] - np.log(cands))
        k = int(err.argmin())
        out[i] = cands[k] if err[k] <= daily_mod._SCALE_TOL else np.nan
    return out


def _snap_inputs(rng: np.random.Generator, n: int, n_ev_codes: int):
    universe = [f"{i:06d}" for i in range(20)] + ["0155E0"]
    codes = list(rng.choice(universe, size=n))
    days = (np.datetime64("2026-09-14") + rng.integers(0, 40, n)).astype("datetime64[ns]")
    events = {}
    for c in rng.choice(universe, size=n_ev_codes, replace=False):
        k = int(rng.integers(1, 4))
        ed = np.sort(np.datetime64("2026-09-14") + rng.choice(50, size=k, replace=False))
        events[str(c)] = (ed.astype("datetime64[D]"), rng.choice([0.5, 0.2, 2.0, 0.8173], k))
    # 배율: 1 근처·사건 누적곱 근처·아무것도 아닌 값·NaN·0·음수·inf
    base = rng.choice([1.0, 0.5, 0.1, 0.2, 0.8173, 0.4, 3.7, np.nan, 0.0, -1.0, np.inf], size=n)
    obs = base * (1.0 + rng.normal(0, 0.001, n))
    return obs, codes, days, events


@pytest.mark.parametrize("seed", range(30))
def test_snap_retro_only_event_rows_is_bit_identical(seed):
    rng = np.random.default_rng(seed)
    obs, codes, days, events = _snap_inputs(rng, int(rng.integers(0, 300)), int(rng.integers(0, 8)))
    for c in (codes, np.asarray(codes), pd.Series(codes).astype("category").tolist()):
        assert _same(daily_mod._snap_retro(obs, c, days, events),
                     _old_snap_retro(obs, c, days, events))  # fmt: skip


def test_snap_retro_edges_match_old():
    empty_days = np.array([], dtype="datetime64[ns]")
    snap, old = daily_mod._snap_retro, _old_snap_retro
    assert _same(snap([], [], empty_days, {}), old([], [], empty_days, {}))
    obs, codes, days, events = _snap_inputs(np.random.default_rng(1), 50, 5)
    for ev in ({}, events, {"999999": events[next(iter(events))]}):
        assert _same(snap(obs, codes, days, ev), old(obs, codes, days, ev))
    nan_obs = np.full(len(obs), np.nan)
    assert _same(daily_mod._snap_retro(nan_obs, codes, days, events),
                 _old_snap_retro(nan_obs, codes, days, events))  # fmt: skip


# ── L11 intraday._from_db ─────────────────────────────────────────────────────────────────────


def _old_from_db_codes(df: pd.DataFrame, spec, day):
    """감사 L11 전 ``_from_db`` 의 코드·경계 부분(행마다 ``<U6`` 배열)."""
    cat = df["code"].astype("category").cat
    code = np.asarray(cat.categories, dtype="<U6")[cat.codes.to_numpy()]
    if len(code) > 1 and (code[1:] < code[:-1]).any():
        raise ValueError(f"{spec.name} {day}: rows are not ordered by code")
    starts = np.flatnonzero(np.r_[True, code[1:] != code[:-1]]) if len(code) else np.zeros(0, int)
    return code[starts].astype("<U6"), np.r_[starts, len(code)].astype(np.int64)


def _tick_frame(rng: np.random.Generator, n: int, *, shuffle_cats: bool, extra_cats: bool):
    day = date(2026, 10, 7)
    universe = [f"{i:06d}" for i in range(0, 60, 3)] + ["0155E0", "A00000"]
    codes = np.sort(rng.choice(universe, size=n))
    cats = sorted(set(codes.tolist()))
    if extra_cats:
        cats += ["999990", "000001X"]  # 안 쓰는 범주·6자보다 긴 범주
    if shuffle_cats:
        cats = list(rng.permutation(cats))  # 등장 순서 범주(정렬 안 됨)
    df = pd.DataFrame(
        {
            "code": pd.Categorical(codes, categories=cats),
            "ts": pd.Timestamp(day) + pd.to_timedelta(rng.integers(32400, 55000, n), "s"),
        }
    )
    for c, t in intraday_mod.TICKS.columns:
        kind = np.dtype(t).kind
        df[c] = rng.integers(0, 100, n) if kind in "iu" else rng.normal(100, 1, n)
    return day, df


@pytest.mark.parametrize("seed", range(15))
@pytest.mark.parametrize("shuffle_cats", [False, True])
@pytest.mark.parametrize("extra_cats", [False, True])
def test_from_db_integer_ranks_match_string_path(monkeypatch, seed, shuffle_cats, extra_cats):
    rng = np.random.default_rng(seed)
    day, df = _tick_frame(rng, int(rng.integers(0, 200)), shuffle_cats=shuffle_cats,
                          extra_cats=extra_cats)  # fmt: skip
    monkeypatch.setattr(intraday_mod, "fetch_frame", lambda *a, **k: df.copy())
    got = intraday_mod._from_db(intraday_mod.TICKS, day, None, sqlite3.connect(":memory:"))
    codes, ptr = _old_from_db_codes(df, intraday_mod.TICKS, day)
    assert _same(got["codes"], codes) and _same(got["ptr"], ptr)


def test_from_db_unordered_rows_still_refused(monkeypatch):
    rng = np.random.default_rng(0)
    day, df = _tick_frame(rng, 50, shuffle_cats=True, extra_cats=False)
    df = df.iloc[::-1].reset_index(drop=True)
    monkeypatch.setattr(intraday_mod, "fetch_frame", lambda *a, **k: df.copy())
    with pytest.raises(ValueError, match="not ordered by code"):
        _old_from_db_codes(df, intraday_mod.TICKS, day)
    with pytest.raises(ValueError, match="not ordered by code"):
        intraday_mod._from_db(intraday_mod.TICKS, day, None, sqlite3.connect(":memory:"))


def test_from_db_truncated_categories_collapse_like_strings(monkeypatch):
    # 6자로 자르면 같아지는 두 범주 — 옛 문자열 비교처럼 한 종목으로 본다
    day = date(2026, 10, 7)
    df = pd.DataFrame(
        {
            "code": pd.Categorical(["0000011", "0000012", "000002"],
                                   categories=["0000012", "000002", "0000011"]),  # fmt: skip
            "ts": pd.Timestamp(day) + pd.to_timedelta([32400, 32401, 32402], "s"),
        }
    )
    for c, _t in intraday_mod.TICKS.columns:
        df[c] = 1
    monkeypatch.setattr(intraday_mod, "fetch_frame", lambda *a, **k: df.copy())
    got = intraday_mod._from_db(intraday_mod.TICKS, day, None, sqlite3.connect(":memory:"))
    codes, ptr = _old_from_db_codes(df, intraday_mod.TICKS, day)
    assert _same(got["codes"], codes) and _same(got["ptr"], ptr)
    assert got["codes"].tolist() == ["000001", "000002"]


# ── L10 fetch_frame COPY 스트림 ────────────────────────────────────────────────────────────────


class _FakeCopy:
    def __init__(self, chunks):
        self._chunks = chunks

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._chunks)


class _FakeCursor:
    def __init__(self, chunks):
        self._chunks = chunks
        self.sql = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def copy(self, sql):
        self.sql = sql
        return _FakeCopy(self._chunks)


class _FakePg:
    """psycopg(3) 처럼 보이는 연결 — COPY 결과를 주어진 청크로 쪼개 준다."""

    __module__ = "psycopg.fake"

    def __init__(self, chunks):
        self.chunks = chunks

    def cursor(self):
        return _FakeCursor(self.chunks)


def _old_fetch_frame_pg(payload: bytes, cols, dtypes, timestamps):
    """감사 L10 전 Postgres 경로(전부 BytesIO 에 담은 뒤 파싱)."""
    dt = dict(dtypes or {})
    if len(payload) == 0:
        df = pd.DataFrame({c: pd.Series(dtype=dt.get(c, object)) for c in cols})
    else:
        df = pd.read_csv(
            io.BytesIO(payload), header=None, names=cols, dtype={c: dt[c] for c in cols if c in dt},
            engine="c", keep_default_na=False, na_values=[""],
        )  # fmt: skip
    for c in timestamps:
        df[c] = pd.to_datetime(df[c], format="ISO8601")
    return df


def _csv_payload(rng: np.random.Generator, n: int) -> bytes:
    lines = []
    for _ in range(n):
        code = rng.choice(["005930", "0155E0", "000660"])
        ts = pd.Timestamp("2026-10-07 09:00:00") + pd.Timedelta(seconds=int(rng.integers(0, 9e4)))
        frac = rng.choice(["", ".5", ".25"])  # Postgres 가 소수 끝 0 을 지운 꼴
        price = "" if rng.random() < 0.05 else str(int(rng.integers(1, 3_000_000)))
        x = "" if rng.random() < 0.05 else repr(float(rng.normal(0, 1e3)))
        name = rng.choice(['"a,b"', '"한글 종목"', "plain", '""'])  # 따옴표·쉼표·멀티바이트
        lines.append(f"{code},{ts.isoformat(sep=' ')}{frac},{price},{x},{name}")
    return ("\n".join(lines) + ("\n" if lines else "")).encode()


def _split(payload: bytes, rng: np.random.Generator, how: str) -> list:
    if how == "one":
        return [payload] if payload else []
    if how == "bytes":
        return [payload[i : i + 1] for i in range(len(payload))]
    if how == "lines":
        return [memoryview(x + b"\n") for x in payload.split(b"\n")[:-1]]
    cuts = np.sort(rng.integers(0, len(payload) + 1, size=int(rng.integers(0, 40))))
    parts = [payload[a:b] for a, b in zip([0, *cuts], [*cuts, len(payload)], strict=True)]
    return [b"", *parts, b""]  # 빈 청크가 섞여도 끝이 아니다


COLS = ["code", "ts", "price", "x", "name"]
DTYPES = {"code": "category", "price": "float64", "x": "float64", "name": str}


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("how", ["one", "bytes", "lines", "random"])
def test_fetch_frame_streamed_copy_equals_buffered(seed, how):
    rng = np.random.default_rng(seed)
    payload = _csv_payload(rng, int(rng.integers(0, 120)))
    conn = _FakePg(_split(payload, rng, how))
    got = db_mod.fetch_frame(conn, "SELECT 1", COLS, dtypes=DTYPES, timestamps=["ts"])
    old = _old_fetch_frame_pg(payload, COLS, DTYPES, ["ts"])
    assert got.equals(old) and list(got.dtypes) == list(old.dtypes)


def test_fetch_frame_large_stream_crosses_reader_buffers():
    # 파서·BufferedReader 버퍼(1MB)를 여러 번 넘는 크기, 행마다 청크(psycopg 실제 모양)
    rng = np.random.default_rng(7)
    payload = _csv_payload(rng, 60_000)
    assert len(payload) > 3 << 20
    for how in ("lines", "one"):
        conn = _FakePg(_split(payload, rng, how))
        got = db_mod.fetch_frame(conn, "SELECT 1", COLS, dtypes=DTYPES, timestamps=["ts"])
        assert got.equals(_old_fetch_frame_pg(payload, COLS, DTYPES, ["ts"]))


@pytest.mark.parametrize("chunks", [[], [b""], [b"", memoryview(b"")]])
def test_fetch_frame_empty_copy_equals_buffered(chunks):
    got = db_mod.fetch_frame(_FakePg(chunks), "SELECT 1", COLS, dtypes=DTYPES, timestamps=["ts"])
    old = _old_fetch_frame_pg(b"", COLS, DTYPES, ["ts"])
    assert got.equals(old) and list(got.dtypes) == list(old.dtypes) and got.empty


def test_chunk_reader_copies_driver_buffers():
    # 드라이버가 같은 bytearray 를 다시 써도 앞 청크가 바뀌지 않는다
    shared = bytearray(b"1,2\n")

    def chunks():
        yield memoryview(shared)
        shared[:] = b"9,9\n"
        yield memoryview(shared)

    it = chunks()
    rd = db_mod._ChunkReader(it, next(it))
    assert io.BufferedReader(rd).read() == b"1,2\n9,9\n"


# ── L14 달력 메모·디스크 캐시 ─────────────────────────────────────────────────────────────────


def _cal_db(days):
    con = sqlite3.connect(":memory:")
    con.execute("create table daily_bars (code text, date date)")
    con.executemany("insert into daily_bars values ('005930', ?)", [(d,) for d in days])
    return con


def test_calendar_memo_and_disk_stay_bounded(tmp_path):
    daily_mod._CAL_MEMO.clear()
    start = date(2026, 1, 2)
    days = [(start + timedelta(k)).isoformat() for k in range(400)]
    con = _cal_db(days)
    st = D.ColumnStore("cal", root=tmp_path)
    cals = {}
    for k in range(60):
        t = date(2026, 3, 2) + timedelta(k)
        cals[t] = D.trading_calendar(start=start, conn=con, store=st, today=t)
    keys = {p.name for p in st.path("x").parent.iterdir()}
    last = max(cals)
    keep = daily_mod._CAL_DISK_KEEP_DAYS
    want = {f"{start}@{last - timedelta(k)}" for k in range(keep + 1)}
    assert keys == want  # 디스크: 마지막 날과 그 앞 KEEP 일만
    assert {k[1] for k in daily_mod._CAL_MEMO} == {last - timedelta(k) for k in range(keep + 1)}
    # 결과는 지우기 전과 같다: 남은 키는 캐시로, 지운 날은 DB 로 다시 읽어도 같은 달력
    for t in (last, last - timedelta(keep), date(2026, 3, 2)):
        again = D.trading_calendar(start=start, conn=con, store=st, today=t)
        assert again.sessions == cals[t].sessions
    daily_mod._CAL_MEMO.clear()


def test_calendar_prune_ignores_other_starts_and_odd_keys(tmp_path):
    daily_mod._CAL_MEMO.clear()
    con = _cal_db(["2026-01-02", "2026-02-27"])  # 02-27(금) = 03-01(일)의 직전 평일 → 캐시
    st = D.ColumnStore("cal", root=tmp_path)
    one = {"date": np.array(["2026-01-02"], dtype="datetime64[D]")}
    for key in ("2025-01-01@2026-01-01", "2026-01-01@junk", "2026-01-01@2026-02-01"):
        st.write(key, one)
    D.trading_calendar(start=date(2026, 1, 1), conn=con, store=st, today=date(2026, 3, 1))
    keys = {p.name for p in st.path("x").parent.iterdir()}
    assert keys == {"2025-01-01@2026-01-01", "2026-01-01@junk", "2026-01-01@2026-03-01"}
    daily_mod._CAL_MEMO.clear()


def test_calendar_read_race_falls_back_to_db(tmp_path, monkeypatch):
    daily_mod._CAL_MEMO.clear()
    con = _cal_db(["2026-01-02", "2026-01-05"])
    st = D.ColumnStore("cal", root=tmp_path)
    t = date(2026, 1, 6)
    want = D.trading_calendar(start=date(2026, 1, 1), conn=con, store=st, today=t)
    daily_mod._CAL_MEMO.clear()

    def gone(*a, **k):
        raise FileNotFoundError("pruned by another process")

    monkeypatch.setattr(st, "read", gone)
    got = D.trading_calendar(start=date(2026, 1, 1), conn=con, store=st, today=t)
    assert got.sessions == want.sessions
    daily_mod._CAL_MEMO.clear()
