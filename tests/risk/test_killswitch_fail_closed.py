"""킬스위치 fail-closed — NaN·inf 손익(AUDIT M2)과 과거 날짜 입력(AUDIT D16), 그리고 대조.

* NaN·inf 손익은 그날 킬(``invalid_pnl``)이고 상태에 더해지지 않는다.
* 지금 날짜보다 이른 날짜는 상태를 건드리지 않는다(예전엔 리셋해 오늘 킬이 풀렸다).
* 유한한 손익·단조(비감소) 날짜 입력에서는 고치기 전 상태기계와 매 스텝 상태가 같다.
"""

from __future__ import annotations

import logging
import math
import random
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from krx_quant_core.risk import (
    KILL_CONSECUTIVE,
    KILL_DAILY_LOSS,
    KILL_GIVEBACK,
    KILL_INVALID_PNL,
    KILL_MANUAL,
    KillSwitch,
    KillSwitchConfig,
)
from krx_quant_core.risk import killswitch as ks_mod

D = date(2026, 8, 31)
PREV = D - timedelta(days=1)
NEXT = D + timedelta(days=1)
LOSS = -500.0

NON_FINITE = [float("nan"), float("inf"), float("-inf"), np.float64("nan")]


def _state(ks) -> tuple:
    return (ks.day, ks.realized_krw, ks.peak_realized_krw, ks.consecutive_losses,
            ks.wins, ks.losses, ks.killed, ks.kill_reason)


def test_invalid_pnl_reason_string_and_export():
    assert KILL_INVALID_PNL == "invalid_pnl"
    assert "KILL_INVALID_PNL" in ks_mod.__all__
    # 기존 사유 문자열은 그대로(scalp-it 로그·집계 키).
    assert (KILL_DAILY_LOSS, KILL_CONSECUTIVE, KILL_MANUAL, KILL_GIVEBACK) == (
        "daily_loss", "consecutive_losses", "manual_stop", "profit_giveback")


# --------------------------------------------------------------- M2: NaN·inf 손익

@pytest.mark.parametrize("pnl", NON_FINITE, ids=["nan", "inf", "-inf", "np.nan"])
def test_record_trade_non_finite_kills_the_day(pnl):
    # 모든 트리거가 꺼진 기본 설정에서도 킬 — 판정할 수 없는 손익이다.
    ks = KillSwitch()
    ks.record_trade(LOSS, D)
    assert ks.record_trade(pnl, D) == KILL_INVALID_PNL
    assert ks.killed and ks.kill_reason == KILL_INVALID_PNL
    # 더하지도, 승패로 세지도 않는다(NaN 을 '승' 으로 세면 연속손절이 리셋됐다).
    assert ks.realized_krw == LOSS and math.isfinite(ks.peak_realized_krw)
    assert (ks.wins, ks.losses, ks.consecutive_losses) == (0, 1, 1)
    assert ks.check(D) == KILL_INVALID_PNL


@pytest.mark.parametrize("pnl", NON_FINITE, ids=["nan", "inf", "-inf", "np.nan"])
def test_record_realized_non_finite_kills_the_day(pnl):
    ks = KillSwitch(KillSwitchConfig(daily_loss_limit_krw=1000.0))
    assert ks.record_realized(pnl, D) == KILL_INVALID_PNL
    assert ks.realized_krw == 0.0 and ks.killed


def test_nan_no_longer_disables_daily_loss_and_giveback():
    """고치기 전: NaN 뒤로 −1억 손실에도 킬이 안 걸렸다."""
    cfg = KillSwitchConfig(daily_loss_limit_krw=1000.0, profit_giveback_ratio=0.5)
    ks = KillSwitch(cfg)
    ks.record_trade(float("nan"), D)
    assert ks.record_trade(-1e8, D) == KILL_INVALID_PNL
    assert ks.killed


def test_invalid_pnl_keeps_first_kill_reason():
    ks = KillSwitch(KillSwitchConfig(max_consecutive_losses=1))
    assert ks.record_trade(LOSS, D) == KILL_CONSECUTIVE
    assert ks.record_trade(float("nan"), D) == KILL_CONSECUTIVE
    assert ks.kill_reason == KILL_CONSECUTIVE


def test_invalid_pnl_kill_resets_next_day():
    ks = KillSwitch()
    ks.record_trade(float("inf"), D)
    assert ks.check(NEXT) is None
    assert not ks.killed and ks.kill_reason == "" and ks.realized_krw == 0.0


def test_invalid_pnl_with_past_date_still_kills_today():
    ks = KillSwitch()
    ks.check(D)
    assert ks.record_trade(float("nan"), PREV) == KILL_INVALID_PNL
    assert ks.day == D and ks.killed


def test_invalid_pnl_is_logged(caplog):
    ks = KillSwitch()
    with caplog.at_level(logging.ERROR, logger=ks_mod.__name__):
        ks.record_realized(float("nan"), D)
    assert any("invalid_pnl" in r.getMessage() for r in caplog.records)


def test_directly_assigned_nan_realized_fails_closed():
    # scalp-it RiskGuard 는 realized_krw setter 로 상태를 직접 놓고 refresh() 한다.
    ks = KillSwitch(KillSwitchConfig(daily_loss_limit_krw=1000.0))
    ks.realized_krw = float("nan")
    assert ks.refresh() == KILL_INVALID_PNL
    ks2 = KillSwitch(KillSwitchConfig(profit_giveback_ratio=0.5))
    ks2.realized_krw = float("inf")
    assert ks2.check(D) == KILL_INVALID_PNL


# --------------------------------------------------------------- D16: 과거 날짜

def _killed_today() -> KillSwitch:
    ks = KillSwitch(KillSwitchConfig(daily_loss_limit_krw=1000.0, max_consecutive_losses=5))
    ks.record_trade(LOSS, D)
    assert ks.record_trade(LOSS, D) == KILL_DAILY_LOSS
    return ks


@pytest.mark.parametrize("call", [
    lambda ks: ks.observe(PREV),
    lambda ks: ks.check(PREV),
    lambda ks: ks.record_trade(+10_000.0, PREV),
    lambda ks: ks.record_trade(LOSS, PREV),
    lambda ks: ks.record_realized(+10_000.0, PREV),
    lambda ks: ks.observe(datetime(2026, 8, 30, 15, 0)),
    lambda ks: ks.check(D - timedelta(days=400)),
], ids=["observe", "check", "trade_win", "trade_loss", "realized", "datetime", "far_past"])
def test_past_date_leaves_today_untouched(call):
    ks = _killed_today()
    before = _state(ks)
    call(ks)
    assert _state(ks) == before
    # 예전엔 이 다음 check(D) 가 다시 리셋해 오늘 매수가 재개됐다.
    assert ks.check(D) == KILL_DAILY_LOSS
    assert ks.killed and ks.realized_krw == 2 * LOSS and ks.consecutive_losses == 2


def test_past_date_return_is_todays_verdict():
    ks = _killed_today()
    assert ks.record_trade(+10_000.0, PREV) == KILL_DAILY_LOSS
    assert ks.check(PREV) == KILL_DAILY_LOSS
    fresh = KillSwitch()
    fresh.check(D)
    assert fresh.record_trade(LOSS, PREV) is None and fresh.realized_krw == 0.0


def test_past_date_then_next_day_resets_as_before():
    ks = _killed_today()
    ks.record_trade(+10_000.0, PREV)
    assert ks.check(NEXT) is None
    assert _state(ks) == (NEXT, 0.0, 0.0, 0, 0, 0, False, "")


def test_same_day_earlier_time_is_not_past():
    ks = KillSwitch(KillSwitchConfig(max_consecutive_losses=2))
    ks.record_trade(LOSS, datetime(2026, 8, 31, 14, 0))
    assert ks.record_trade(LOSS, datetime(2026, 8, 31, 9, 5)) == KILL_CONSECUTIVE


def test_past_date_warns_once_per_day(caplog):
    ks = _killed_today()
    with caplog.at_level(logging.WARNING, logger=ks_mod.__name__):
        ks.observe(PREV)
        ks.record_trade(1.0, PREV)
        ks.check(PREV - timedelta(days=1))
    warns = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warns) == 1 and str(PREV) in warns[0].getMessage()
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=ks_mod.__name__):
        ks.check(NEXT)
        ks.check(D)   # 새 날의 첫 과거 날짜는 다시 경고한다
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_first_observation_still_not_a_reset():
    ks = KillSwitch()
    ks.force_stop()
    assert ks.check(D) == KILL_MANUAL
    assert ks.check(PREV) == KILL_MANUAL   # 과거 날짜도 풀지 않는다


# --------------------------------------------------------------- 대조: 유한·단조 입력

_EPS = 1e-9


class _ReferenceKillSwitch:
    """고치기 전(main 19519ba) ``KillSwitch`` 상태기계를 그대로 옮긴 기준 구현."""

    def __init__(self, config: KillSwitchConfig) -> None:
        self.config = config
        self.day = None
        self.realized_krw = 0.0
        self.peak_realized_krw = 0.0
        self.consecutive_losses = 0
        self.wins = 0
        self.losses = 0
        self.killed = False
        self.kill_reason = ""

    def observe(self, on):
        d = on.date() if isinstance(on, datetime) else on
        if self.day is None:
            self.day = d
            return
        if d != self.day:
            self.day = d
            self.realized_krw = 0.0
            self.peak_realized_krw = 0.0
            self.consecutive_losses = 0
            self.wins = 0
            self.losses = 0
            self.killed = False
            self.kill_reason = ""

    def record_trade(self, pnl_krw, on, *, is_loss=None):
        self.observe(on)
        self.realized_krw += pnl_krw
        loss = (pnl_krw < -_EPS) if is_loss is None else bool(is_loss)
        if loss:
            self.losses += 1
            self.consecutive_losses += 1
        else:
            self.wins += 1
            self.consecutive_losses = 0
        return self._refresh()

    def record_realized(self, pnl_krw, on):
        self.observe(on)
        self.realized_krw += pnl_krw
        return self._refresh()

    def force_stop(self):
        self._trigger(KILL_MANUAL)

    def check(self, on):
        self.observe(on)
        return self._refresh()

    def refresh(self):
        return self._refresh()

    def stop_file_present(self):
        sf = self.config.stop_file
        return bool(sf) and Path(sf).exists()

    def _refresh(self):
        cfg = self.config
        self.peak_realized_krw = max(self.peak_realized_krw, self.realized_krw)
        if self.killed:
            return self.kill_reason
        if (cfg.profit_giveback_ratio > 0
                and self.peak_realized_krw >= cfg.profit_giveback_min_krw
                and self.peak_realized_krw > 0
                and self.realized_krw <= self.peak_realized_krw * cfg.profit_giveback_ratio + _EPS):
            self._trigger(KILL_GIVEBACK)
            return self.kill_reason
        if self.stop_file_present():
            if cfg.sticky_stop_file:
                self._trigger(KILL_MANUAL)
                return self.kill_reason
            return KILL_MANUAL
        if (cfg.max_consecutive_losses > 0
                and self.consecutive_losses >= cfg.max_consecutive_losses):
            self._trigger(KILL_CONSECUTIVE)
        elif (cfg.loss_limit_krw() > 0
              and self.realized_krw <= -cfg.loss_limit_krw() + _EPS):
            self._trigger(KILL_DAILY_LOSS)
        return self.kill_reason if self.killed else None

    def _trigger(self, reason):
        self.killed = True
        self.kill_reason = reason


def _random_config(rng: random.Random, stop: Path) -> KillSwitchConfig:
    return KillSwitchConfig(
        daily_loss_limit_krw=rng.choice([0.0, None, 1_000.0, 3_000.0, -2_000.0]),
        daily_loss_limit_pct=rng.choice([None, 0.0, 0.002, 0.005]),
        daily_capital=1_000_000.0,
        max_consecutive_losses=rng.choice([0, 1, 2, 3, 5]),
        profit_giveback_ratio=rng.choice([0.0, 0.3, 0.5, 0.7]),
        profit_giveback_min_krw=rng.choice([0.0, 500.0, 2_000.0]),
        stop_file=rng.choice([None, stop]),
        sticky_stop_file=rng.choice([True, False]),
    )


@pytest.mark.parametrize("seed", range(30))
def test_matches_reference_on_finite_monotone_inputs(seed, tmp_path):
    """30 설정 × 300 스텝 = 9,000 스텝 — 유한 손익·비감소 날짜면 매 스텝 반환·상태가 같다."""
    rng = random.Random(seed)
    stop = tmp_path / "STOP"
    cfg = _random_config(rng, stop)
    new, ref = KillSwitch(cfg), _ReferenceKillSwitch(cfg)
    day = date(2026, 8, 3)
    for _ in range(300):
        if rng.random() < 0.04:
            day += timedelta(days=rng.choice([1, 1, 3]))
        on = day if rng.random() < 0.5 else datetime.combine(day, datetime.min.time()).replace(
            hour=rng.randint(9, 15), minute=rng.randint(0, 59))
        op = rng.random()
        if op < 0.03:
            stop.touch()
        elif op < 0.06:
            stop.unlink(missing_ok=True)
        pnl = rng.choice([
            round(rng.gauss(0, 700), 2), 0.0, -1e-9, -2e-9, 1_000.0, -1_000.0,
            float(rng.randint(-3_000, 3_000)),
        ])
        kind = rng.random()
        if kind < 0.45:
            is_loss = rng.choice([None, None, True, False])
            got = (new.record_trade(pnl, on, is_loss=is_loss),
                   ref.record_trade(pnl, on, is_loss=is_loss))
        elif kind < 0.65:
            got = (new.record_realized(pnl, on), ref.record_realized(pnl, on))
        elif kind < 0.92:
            got = (new.check(on), ref.check(on))
        elif kind < 0.96:
            new.observe(on)
            ref.observe(on)
            got = (new.refresh(), ref.refresh())
        else:
            new.force_stop()
            ref.force_stop()
            got = (new.kill_reason, ref.kill_reason)
        assert got[0] == got[1]
        assert _state(new) == _state(ref)
    stop.unlink(missing_ok=True)
