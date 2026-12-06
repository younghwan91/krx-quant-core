"""risk.killswitch 경계 — 한도 부호·None·eps 승패 경계·반납 하한 경계·킬 뒤 기록·정지파일 값."""

from __future__ import annotations

from datetime import date

import pytest

from krx_quant_core.risk import (
    KILL_DAILY_LOSS,
    KILL_GIVEBACK,
    KILL_MANUAL,
    KillSwitch,
    KillSwitchConfig,
)

D = date(2026, 8, 31)
NEXT = date(2026, 9, 1)


def test_loss_limit_none_or_zero_is_off():
    assert KillSwitchConfig(daily_loss_limit_krw=None).loss_limit_krw() == 0.0
    ks = KillSwitch(KillSwitchConfig(daily_loss_limit_krw=None))
    assert ks.record_trade(-1e12, D) is None
    assert not ks.killed


def test_negative_limits_are_taken_as_magnitudes():
    assert KillSwitchConfig(daily_loss_limit_krw=-1000.0).loss_limit_krw() == 1000.0
    cfg = KillSwitchConfig(daily_loss_limit_pct=-0.01, daily_capital=1_000_000.0)
    assert cfg.loss_limit_krw() == pytest.approx(10_000.0)
    ks = KillSwitch(KillSwitchConfig(daily_loss_limit_krw=-1000.0))
    assert ks.record_trade(-999.0, D) is None
    assert ks.record_trade(-1.0, D) == KILL_DAILY_LOSS


def test_pct_zero_falls_back_to_absolute_limit():
    cfg = KillSwitchConfig(daily_loss_limit_krw=700.0, daily_loss_limit_pct=0.0)
    assert cfg.loss_limit_krw() == 700.0


def test_loss_classification_eps_boundary():
    ks = KillSwitch()
    ks.record_trade(-1e-9, D)   # −eps 는 손실이 아니다(< −eps 만 손실)
    assert (ks.wins, ks.losses, ks.consecutive_losses) == (1, 0, 0)
    ks.record_trade(-2e-9, D)
    assert (ks.wins, ks.losses, ks.consecutive_losses) == (1, 1, 1)


def test_refresh_before_any_date_keeps_day_unset():
    ks = KillSwitch()
    assert ks.refresh() is None
    assert ks.day is None


def test_giveback_min_is_inclusive():
    ks = KillSwitch(KillSwitchConfig(profit_giveback_ratio=0.5, profit_giveback_min_krw=1000.0))
    assert ks.record_realized(1000.0, D) is None   # 정점 == 하한 → 규칙 적용 대상
    assert ks.record_realized(-499.0, D) is None   # 501 > 500
    assert ks.record_realized(-1.0, D) == KILL_GIVEBACK


def test_giveback_needs_positive_peak_even_with_zero_min():
    ks = KillSwitch(KillSwitchConfig(profit_giveback_ratio=0.5, profit_giveback_min_krw=0.0))
    # 정점 0(손실만) → 0 ≥ 0 이지만 정점 > 0 조건에 걸려 반납 킬이 아니다
    assert ks.record_trade(-100.0, D) is None
    assert ks.peak_realized_krw == 0.0


def test_trades_after_kill_still_counted_and_reason_kept():
    ks = KillSwitch(KillSwitchConfig(daily_loss_limit_krw=100.0))
    assert ks.record_trade(-100.0, D) == KILL_DAILY_LOSS
    assert ks.record_trade(5_000.0, D) == KILL_DAILY_LOSS
    assert ks.wins == 1 and ks.losses == 1
    assert ks.realized_krw == 4_900.0
    assert ks.check(NEXT) is None  # 날짜가 바뀌어야 풀린다
    assert ks.realized_krw == 0.0 and ks.wins == 0


def test_force_stop_then_new_day_resets():
    ks = KillSwitch()
    ks.check(D)
    ks.force_stop()
    assert ks.check(D) == KILL_MANUAL
    assert ks.check(NEXT) is None and not ks.killed and ks.kill_reason == ""


def test_empty_string_stop_file_means_off(tmp_path, monkeypatch):
    # Path("") 는 현재 디렉터리(존재)지만 빈 값은 '끔' 으로 본다.
    monkeypatch.chdir(tmp_path)
    ks = KillSwitch(KillSwitchConfig(stop_file=""))
    assert ks.stop_file_present() is False
    assert ks.check(D) is None


def test_str_stop_file_path(tmp_path):
    stop = tmp_path / "STOP"
    ks = KillSwitch(KillSwitchConfig(stop_file=str(stop), sticky_stop_file=False))
    assert ks.check(D) is None
    stop.write_text("", encoding="utf-8")
    assert ks.check(D) == KILL_MANUAL
    assert not ks.killed  # 비고정: 파일이 있는 동안만
    stop.unlink()
    assert ks.check(D) is None
