"""일일 킬스위치 — 손실한도·연속손절·이익반납·수동정지. 시계 없는 순수 상태기계.

scalp-it ``realtime/risk_guard.py`` ``RiskGuard`` 에서 **킬 판정만** 뽑아냈다. 가상
포지션·체결 가정·국면 배수 같은 전략 쪽 회계는 가져오지 않는다. 겹치는 개념은
의미를 원본과 **정확히** 맞췄다 — scalp-it 이 나중에 이쪽으로 위임해도 킬 시점이
한 틱도 달라지지 않게:

* **판정 순서**(:meth:`KillSwitch.check` 한 번에 하나만 발동):
  이익반납 → 수동정지 파일 → 연속손절 → 일일손실. 이미 킬이면 다시 보지 않는다.
* **킬은 그날 내내 유지된다.** 정지 파일을 지워도, 손실을 만회해도 안 풀린다.
  날짜가 앞으로 가야(:meth:`check`·:meth:`record_trade` 에 더 늦은 날짜가 들어와야) 리셋된다.
* **첫 관측일은 리셋이 아니다** — 원본 ``_observe_date`` 와 같다.
* **과거 날짜는 무시한다.** 지금 날짜보다 이른 날짜(늦게 도착한 전일 체결, 시계 역행)는
  상태를 건드리지 않는다 — 원본은 ``!=`` 로 리셋해, 과거 날짜 하나로 오늘 걸린 킬이 풀렸다
  (AUDIT D16). 그 날짜로 들어온 손익도 오늘 손익에 더하지 않는다. 경고 로그는 하루에 한 번.
* **손익이 NaN·inf 면 그날 킬(``invalid_pnl``, fail-closed).** 그대로 더하면 ``realized`` 가
  NaN 이 되어 손실한도·이익반납 비교가 늘 거짓 — 날짜가 바뀔 때까지 킬이 조용히 꺼진다
  (AUDIT M2). 유한한 손익·단조 날짜 입력의 출력은 원본과 그대로다.
* 손실한도 ``loss_limit_krw()``: ``daily_loss_limit_pct`` 가 참이면 ``|자본×pct|``,
  아니면 ``|daily_loss_limit_krw|``. 0 이면 끔.
* 비교는 원본의 ``_EPS = 1e-9`` 여유를 그대로 둔다(``<= 한도 + eps``).
* 이익반납: 정점(``peak_realized_krw``)이 ``profit_giveback_min_krw`` 이상이고 0 초과일 때
  ``realized <= peak × ratio`` 면 킬. 정점은 판정 때마다 갱신된다.
* 수동 킬 :meth:`force_stop` 은 원본처럼 이미 킬이어도 사유를 ``manual_stop`` 으로 덮는다.

daytrade-it ``data/live_STOP`` 관례와의 차이
===========================================

daytrade-it 은 파일이 **있는 동안만** 주문을 거부하고, 지우면 즉시 재개된다(비고정).
scalp-it ``data/pair_STOP`` 은 한 번 보면 그날 끝(고정)이다. 둘 다 실운영 규약이라
하나로 뭉개지 않고 :attr:`KillSwitchConfig.sticky_stop_file` 로 고른다. 기본은 scalp-it
쪽(고정) — 킬스위치라는 이름에 맞는 보수적 쪽이다. ``stop_file`` 기본값은 ``None``
(끔)이다: 상대경로 기본값은 실행 디렉터리에 따라 조용히 다른 파일을 보게 되므로
각 레포가 명시한다(scalp-it ``"data/pair_STOP"``, daytrade-it ``"data/live_STOP"``).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

__all__ = [
    "KILL_CONSECUTIVE",
    "KILL_DAILY_LOSS",
    "KILL_GIVEBACK",
    "KILL_INVALID_PNL",
    "KILL_MANUAL",
    "KillSwitch",
    "KillSwitchConfig",
]

# 킬 사유 문자열 — scalp-it risk_guard 와 같은 값(로그·집계가 이 문자열로 거른다).
KILL_DAILY_LOSS = "daily_loss"
KILL_CONSECUTIVE = "consecutive_losses"
KILL_MANUAL = "manual_stop"
#: 정점 이익 대비 반납 하드스톱(scalp-it 천이오 B-3 "50% rule").
KILL_GIVEBACK = "profit_giveback"
#: 손익이 NaN/inf — 그대로 더하면 그날 손실한도·이익반납 킬이 영영 안 걸린다(fail-closed).
#: scalp-it 원본에는 없는 코어 전용 사유다.
KILL_INVALID_PNL = "invalid_pnl"

_EPS = 1e-9

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class KillSwitchConfig:
    """킬스위치 파라미터. 모든 트리거는 0/None 이면 꺼진다.

    Attributes:
        daily_loss_limit_krw: 일일 손실한도(원). 0/None 이면 끈다.
        daily_loss_limit_pct: 자본 대비 손실한도 비율. 있으면 절대액보다 우선한다.
        daily_capital: 비율 한도의 기준 자본(원).
        max_consecutive_losses: 연속 손절 상한. 0 이면 끈다.
        profit_giveback_ratio: 정점 대비 이 비율 이하로 떨어지면 킬. 0 이면 끈다.
        profit_giveback_min_krw: 반납 규칙을 보기 위한 최소 정점 이익(원).
        stop_file: 존재하면 수동 킬로 보는 파일 경로. None 이면 끈다.
        sticky_stop_file: True 면 정지 파일을 한 번 보면 그날 고정(scalp-it),
            False 면 파일이 있는 동안만 막는다(daytrade-it).
    """

    daily_loss_limit_krw: float | None = 0.0   # 일일 손실한도(원). 0/None = 끔
    daily_loss_limit_pct: float | None = None  # 있으면 자본 대비 %로 한도 산출(우선)
    daily_capital: float = 1_000_000.0         # % 한도 기준 자본(원)
    max_consecutive_losses: int = 0            # 연속 손절 상한. 0 = 끔
    profit_giveback_ratio: float = 0.0         # 정점 대비 이 비율 이하로 떨어지면 킬. 0 = 끔
    profit_giveback_min_krw: float = 0.0       # 정점이 이만큼은 돼야 반납 규칙을 본다
    stop_file: str | Path | None = None        # 존재 시 수동 킬. None = 끔
    sticky_stop_file: bool = True              # True=scalp-it(그날 고정), False=daytrade-it

    def loss_limit_krw(self) -> float:
        """실효 일일 손실한도(원). pct 가 있으면 자본×pct, 없으면 절대액.

        Returns:
            0 이상의 손실한도(원). 0 이면 손실한도 트리거가 꺼진 것이다.
        """
        if self.daily_loss_limit_pct:
            return abs(self.daily_capital * self.daily_loss_limit_pct)
        return abs(self.daily_loss_limit_krw or 0.0)


def _as_date(on: date) -> date:
    """``datetime`` 이면 날짜 부분만 떼고, ``date`` 면 그대로 돌려준다.

    Args:
        on: 관측 날짜 또는 시각.

    Returns:
        비교용 ``date``.
    """
    # datetime 은 date 의 서브클래스라 그대로 비교하면 같은 날도 다르다고 나온다.
    return on.date() if isinstance(on, datetime) else on


class KillSwitch:
    """하루 단위 킬스위치. 시계를 모른다 — 날짜는 호출부가 넘긴다.

    Attributes:
        config: 킬스위치 파라미터.
        day: 마지막으로 관측한 날짜. 아직 관측 전이면 None.
        realized_krw: 그날 누적 실현손익(원).
        peak_realized_krw: 그날 실현손익의 정점(원).
        consecutive_losses: 현재 연속 손절 횟수.
        wins: 그날 이긴 청산 수.
        losses: 그날 진 청산 수.
        killed: 그날 킬이 발동했는지.
        kill_reason: 킬 사유 문자열. 킬 전이면 빈 문자열.

    Args:
        config: 킬스위치 파라미터. None 이면 :class:`KillSwitchConfig` 기본값.
    """

    def __init__(self, config: KillSwitchConfig | None = None) -> None:
        """킬스위치를 빈 상태로 만든다.

        Args:
            config: 킬스위치 파라미터. None 이면 :class:`KillSwitchConfig` 기본값.
        """
        self.config = config or KillSwitchConfig()
        self.day: date | None = None
        self.realized_krw: float = 0.0
        self.peak_realized_krw: float = 0.0
        self.consecutive_losses: int = 0
        self.wins: int = 0
        self.losses: int = 0
        self.killed: bool = False
        self.kill_reason: str = ""
        # 과거 날짜 경고를 이미 남긴 "오늘" — 늦은 체결이 몰려도 하루에 한 번만 남긴다.
        self._past_warned_day: date | None = None

    # ----- 일일 리셋 ----------------------------------------------------------

    def observe(self, on: date) -> None:
        """날짜를 관측한다. 처음이면 기록만, 앞으로 갔으면 카운터·킬을 리셋.

        지금 날짜보다 이른 날짜는 무시한다(상태 그대로, 경고 로그는 하루에 한 번).

        Args:
            on: 관측 날짜. ``datetime`` 이면 날짜 부분만 쓴다.
        """
        self._observe(on)

    def _observe(self, on: date) -> bool:
        """:meth:`observe` 본체. 그 날짜가 지금 상태의 날짜인지 돌려준다.

        Args:
            on: 관측 날짜. ``datetime`` 이면 날짜 부분만 쓴다.

        Returns:
            관측 뒤 ``on`` 이 지금 날짜(``self.day``)면 True, 무시한 과거 날짜면 False.
        """
        d = _as_date(on)
        if self.day is None:
            self.day = d
            return True
        if d < self.day:
            # 과거 날짜로 리셋하면 오늘 걸린 킬이 풀리고, 다음 오늘 날짜가 또 리셋해
            # 오늘 손익·연속손절이 0 에서 다시 시작한다(AUDIT D16). 그래서 무시한다.
            if self._past_warned_day != self.day:
                self._past_warned_day = self.day
                _log.warning(
                    "KillSwitch: 과거 날짜 %s 를 무시한다(지금 %s) — 상태·손익 그대로. "
                    "같은 날의 이후 과거 날짜 입력은 다시 경고하지 않는다.",
                    d, self.day,
                )
            return False
        if d > self.day:
            self.day = d
            self.realized_krw = 0.0
            self.peak_realized_krw = 0.0
            self.consecutive_losses = 0
            self.wins = 0
            self.losses = 0
            self.killed = False
            self.kill_reason = ""
        return True

    # ----- 기록 --------------------------------------------------------------

    def record_trade(self, pnl_krw: float, on: date, *, is_loss: bool | None = None) -> str | None:
        """청산 1건을 기록하고 킬 상태를 갱신한다. 반환은 :meth:`check` 와 같다.

        승패는 기본적으로 ``pnl_krw < -eps`` 로 가른다. scalp-it 은 원 손익이 아니라
        **수익률**(분할 매도가 있었으면 합계 원 손익)로 가르므로, 그 판정을 그대로
        옮기려면 ``is_loss`` 를 명시해 넘긴다.

        ``pnl_krw`` 가 NaN·inf 면 아무것도 더하지 않고 그날 킬(``invalid_pnl``)을 건다.
        ``on`` 이 지금 날짜보다 이르면 손익·승패를 기록하지 않는다(그날 몫이지 오늘 몫이
        아니다) — 단 NaN·inf 는 날짜와 무관하게 킬이다(호출부 회계가 깨졌다는 신호).

        Args:
            pnl_krw: 이 청산의 실현손익(원).
            on: 청산 날짜.
            is_loss: 손절 여부. None 이면 ``pnl_krw < -eps`` 로 가른다.

        Returns:
            킬 사유 문자열, 킬이 아니면 None.
        """
        current = self._observe(on)
        if not self._pnl_is_finite(pnl_krw, on):
            return self.kill_reason
        if not current:
            return self._refresh()
        self.realized_krw += pnl_krw
        loss = (pnl_krw < -_EPS) if is_loss is None else bool(is_loss)
        if loss:
            self.losses += 1
            self.consecutive_losses += 1
        else:
            self.wins += 1
            self.consecutive_losses = 0
        return self._refresh()

    def record_realized(self, pnl_krw: float, on: date) -> str | None:
        """승패 없이 실현손익만 더한다 — 분할 매도 1차분(scalp-it ``_maybe_partial``).

        포지션이 아직 안 끝났으니 연속손절 카운터는 건드리지 않는다. 1차 익절로
        카운터가 리셋되면 연속손절 킬이 무력화된다.

        NaN·inf 손익과 과거 날짜는 :meth:`record_trade` 와 같게 다룬다.

        Args:
            pnl_krw: 더할 실현손익(원).
            on: 실현 날짜.

        Returns:
            킬 사유 문자열, 킬이 아니면 None.
        """
        current = self._observe(on)
        if not self._pnl_is_finite(pnl_krw, on):
            return self.kill_reason
        if not current:
            return self._refresh()
        self.realized_krw += pnl_krw
        return self._refresh()

    def _pnl_is_finite(self, pnl_krw: float, on: date) -> bool:
        """손익이 유한한지 본다. 아니면 그날 킬(fail-closed)을 걸고 False.

        이미 킬이면 처음 사유를 그대로 둔다(킬은 첫 원인을 남긴다).

        Args:
            pnl_krw: 기록하려던 실현손익(원).
            on: 호출부가 넘긴 날짜(로그용).

        Returns:
            유한하면 True, NaN·inf 면 False.
        """
        if math.isfinite(pnl_krw):
            return True
        _log.error(
            "KillSwitch: 유한하지 않은 손익 %r (on=%s) — 더하지 않고 킬(%s)",
            pnl_krw, on, KILL_INVALID_PNL,
        )
        if not self.killed:
            self._trigger(KILL_INVALID_PNL)
        return False

    def force_stop(self) -> None:
        """수동 킬(파일 없이 즉시). 이미 킬이어도 사유를 manual_stop 으로 덮는다."""
        self._trigger(KILL_MANUAL)

    # ----- 판정 --------------------------------------------------------------

    def check(self, on: date) -> str | None:
        """``on`` 날짜 기준 킬 사유, 아니면 None. 신규 진입 직전에 부른다.

        Args:
            on: 판정 날짜. 날짜가 바뀌었으면 먼저 리셋한다.

        Returns:
            킬 사유 문자열, 킬이 아니면 None.
        """
        self.observe(on)
        return self._refresh()

    def refresh(self) -> str | None:
        """날짜 관측 없이 지금 상태로 킬 사유를 다시 판정한다(정점 갱신 포함).

        :meth:`check` 와 달리 :meth:`observe` 를 부르지 않는다 — 호출부가 ``realized_krw`` 를
        직접 놓고 판정만 다시 보고 싶을 때(scalp-it ``RiskGuard._refresh_kill``·그 테스트)
        쓴다. 날짜를 지어내 ``check`` 를 부르면 첫 관측이 그 날짜로 잡혀 상태를 왜곡한다.

        Returns:
            킬 사유 문자열, 킬이 아니면 None.
        """
        return self._refresh()

    def stop_file_present(self) -> bool:
        """수동 정지 파일이 설정돼 있고 지금 존재하는지.

        Returns:
            ``config.stop_file`` 이 있고 그 경로가 존재하면 True.
        """
        sf = self.config.stop_file
        if not sf:  # None·빈 문자열은 끔(Path("") 는 현재 디렉터리라 존재한다)
            return False
        return Path(sf).exists()

    def _refresh(self) -> str | None:
        """정점을 갱신하고 판정 순서대로 킬 트리거를 본다.

        Returns:
            킬 사유 문자열, 킬이 아니면 None. 비고정 정지 파일이 있으면
            킬 상태로 만들지 않고 ``manual_stop`` 만 돌려준다.
        """
        cfg = self.config
        self.peak_realized_krw = max(self.peak_realized_krw, self.realized_krw)
        if self.killed:
            return self.kill_reason
        # 호출부가 realized_krw 를 직접 놓는 경로(scalp-it RiskGuard setter)로 NaN·inf 가
        # 들어오면 아래 비교가 전부 거짓이 된다 — 판정할 수 없으니 킬(fail-closed).
        if not (math.isfinite(self.realized_krw) and math.isfinite(self.peak_realized_krw)):
            self._trigger(KILL_INVALID_PNL)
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
            # 비고정(daytrade-it live_STOP): 파일이 있는 동안만 막는다. 나머지 트리거는
            # 원본 elif 순서대로 이번 판정에선 보지 않고, 파일이 사라진 뒤 판정에서 본다.
            return KILL_MANUAL
        if (cfg.max_consecutive_losses > 0
                and self.consecutive_losses >= cfg.max_consecutive_losses):
            self._trigger(KILL_CONSECUTIVE)
        elif (cfg.loss_limit_krw() > 0
              and self.realized_krw <= -cfg.loss_limit_krw() + _EPS):
            self._trigger(KILL_DAILY_LOSS)
        return self.kill_reason if self.killed else None

    def _trigger(self, reason: str) -> None:
        """킬 상태로 만들고 사유를 기록한다.

        Args:
            reason: 킬 사유 문자열(``KILL_*`` 상수).
        """
        self.killed = True
        self.kill_reason = reason
