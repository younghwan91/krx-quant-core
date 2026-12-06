"""``EngineCore`` — 실매매와 리플레이가 **같은 전략 코드**를 돌리는 이벤트 루프 한 겹.

NautilusTrader 의 원칙을 빌렸다: 전략은 시세 이벤트와 :class:`OrderManager` 만 보고,
어디서 체결되는지는 모른다. 실매매는 웹소켓 이벤트를 ``KiwoomBroker`` 위 엔진에,
리플레이(:mod:`krx_quant_core.backtest.replay`)는 과거 이벤트를 ``PaperBroker`` 위
엔진에 먹인다. 바뀌는 것은 브로커 어댑터뿐이라, 리플레이에서 검증한 코드가 그대로
실계좌로 간다(백테스트 전용 전략을 따로 짜다 실전과 어긋나는 사고를 막는다).

``feed`` 한 번의 순서는 고정이다: (페이퍼면) 시세로 대기 주문 판정 → ``oms.sync()`` 로
체결을 장부에 반영 → ``strategy.on_event``. 그래서 전략은 언제나 이번 이벤트까지의
체결이 반영된 장부를 본다. 이번 이벤트에 전략이 낸 주문은 **다음** 시세부터 판정된다
(같은 시세로 즉시 체결시키면 미래 정보를 쓰는 셈이다).

주의할 점:

- **틱 리플레이 지연** — Trade 는 직전 Quote 의 bid/ask 를 다시 내민다. ``latency_sec=0``
  이면 이미 한 번 체결에 쓴 호가를 다음 Trade 에서 또 가져갈 수 있다(내 체결이 호가를
  소진하지 않는다는 가정 탓). 틱 리플레이는 ``latency_sec>=1`` 을 권한다.
- **실매매 배선** — ``KiwoomBroker`` 위에서 ``feed`` 는 이벤트마다 ``oms.sync()`` 를
  부른다. ``fills_verified=False``(기본)면 ``poll_fills`` 가 조회 없이 ``[]`` 라 비용이
  없다. ``fills_verified=True`` 로 켜면 웹소켓 틱마다 체결 조회 REST 가 나가 조회 한도를
  넘으니, 시세는 ``feed`` 로 먹이고 체결 동기화는 타이머(예: 2초마다 ``oms.sync()``)로
  따로 돌리도록 배선할 것. ``sync`` 는 조회 실패를 삼키고 로그만 남긴다. ``OrderManager``
  의 공개 메서드는 매니저 잠금으로 직렬화되므로 타이머 스레드의 ``sync`` 와 전략의
  ``buy``·``sell`` 이 겹쳐도 된다(제출 중이면 조회가 그 한 번을 기다린다).
- 이름 주의: 여기 :class:`Trade` 는 **시세 체결 틱**이다. ``krx_quant_core.backtest`` 의
  ``Trade``(청산 원장 한 행)와 이름만 같다 — 둘을 한 파일에서 쓰면 별칭으로 임포트할 것.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from .events import Fill
from .oms import OrderManager
from .paper import PaperBroker

__all__ = ["Bar", "EngineCore", "Event", "Quote", "Strategy", "StrategyContext", "Trade"]

_NAN = float("nan")


@dataclass(frozen=True)
class Quote:
    """호가 1건(최우선 매수/매도 호가).

    Attributes:
        ts: 호가 시각.
        code: 종목코드.
        bid: 최우선 매수호가.
        ask: 최우선 매도호가.
        bid_qty: 최우선 매수호가 잔량.
        ask_qty: 최우선 매도호가 잔량.
    """

    ts: datetime
    code: str
    bid: float
    ask: float
    bid_qty: float = 0
    ask_qty: float = 0


@dataclass(frozen=True)
class Trade:
    """체결(틱) 1건.

    Attributes:
        ts: 체결 시각.
        code: 종목코드.
        price: 체결가.
        qty: 체결량.
    """

    ts: datetime
    code: str
    price: float
    qty: float


@dataclass(frozen=True)
class Bar:
    """봉 1개. ``ts`` 는 봉이 **닫힌** 시각이어야 한다 — 종가를 그 시각에 안다고 보기 때문.

    Attributes:
        ts: 봉이 닫힌 시각.
        code: 종목코드.
        open: 시가.
        high: 고가.
        low: 저가.
        close: 종가.
        volume: 거래량.
    """

    ts: datetime
    code: str
    open: float
    high: float
    low: float
    close: float
    volume: float


Event = Quote | Trade | Bar


@dataclass
class StrategyContext:
    """전략이 보는 전부 — 주문 창구, 현재(이벤트) 시각, 종목별 마지막 이벤트.

    Attributes:
        oms: 주문 관리자.
        now: 지금 처리 중인 이벤트의 시각. 시작 전이면 None.
        last: 종목코드 → 마지막 이벤트.
    """

    oms: OrderManager
    now: datetime | None = None
    last: dict[str, Event] = field(default_factory=dict)


class Strategy(Protocol):
    """전략 프로토콜. ``on_start(ctx)``·``on_end(ctx)`` 는 선택 — 없으면 건너뛴다."""

    def on_event(self, ev: Event, ctx: StrategyContext) -> None:
        """시세 이벤트 1건에 반응한다(체결은 이미 장부에 반영돼 있다).

        Args:
            ev: 이번 이벤트.
            ctx: 전략 컨텍스트(주문 창구·시각·마지막 이벤트).
        """
        ...


class EngineCore:
    """이벤트 하나를 브로커 시세 → 체결 동기화 → 전략 순으로 흘린다.

    Attributes:
        strategy: 돌릴 전략.
        oms: 주문 관리자.
        ctx: 전략에 넘기는 컨텍스트.

    Args:
        strategy: 돌릴 전략.
        oms: 주문 관리자(브로커가 ``PaperBroker`` 면 시세도 먹인다).
    """

    def __init__(self, strategy: Strategy, oms: OrderManager) -> None:
        self.strategy = strategy
        self.oms = oms
        self.ctx = StrategyContext(oms=oms)
        #: 종목별 마지막 Quote. ``ctx.last`` 는 Trade·Bar 로 덮이므로 따로 든다 —
        #: Trade 를 페이퍼에 먹일 때 직전 호가가 필요하다.
        self._last_quote: dict[str, Quote] = {}

    def start(self) -> None:
        """전략에 ``on_start`` 가 있으면 부른다."""
        hook = getattr(self.strategy, "on_start", None)
        if hook is not None:
            hook(self.ctx)

    def feed(self, ev: Event) -> list[Fill]:
        """이벤트 1건을 처리하고, 이번에 동기화된 체결을 돌려준다.

        Args:
            ev: 처리할 시세 이벤트.

        Returns:
            이번 ``oms.sync()`` 로 장부에 반영된 체결.
        """
        self.ctx.now = ev.ts
        self.ctx.last[ev.code] = ev
        broker = self.oms.broker
        if isinstance(broker, PaperBroker):
            self._feed_paper(broker, ev)
        fills = self.oms.sync()
        self.strategy.on_event(ev, self.ctx)
        return fills

    def end(self) -> None:
        """전략에 ``on_end`` 가 있으면 부른다."""
        hook = getattr(self.strategy, "on_end", None)
        if hook is not None:
            hook(self.ctx)

    def _feed_paper(self, broker: PaperBroker, ev: Event) -> None:
        """이벤트를 페이퍼 브로커의 시세로 먹여 대기 주문을 판정하게 한다.

        Args:
            broker: 페이퍼 브로커.
            ev: 시세 이벤트.

        Raises:
            TypeError: ``Quote``·``Trade``·``Bar`` 가 아닌 이벤트일 때.
        """
        if isinstance(ev, Quote):
            self._last_quote[ev.code] = ev
            broker.on_quote(ev.code, ev.ts, ev.bid, ev.ask)
        elif isinstance(ev, Trade):
            # 체결 틱 자체에는 호가가 없다 — 직전 Quote 의 호가로 테이커 판정을 하고,
            # 체결가는 대기 주문의 through/touch 판정에만 쓴다. 호가를 본 적 없으면 NaN
            # (PaperBroker 가 "호가 없음"으로 취급한다).
            q = self._last_quote.get(ev.code)
            bid, ask = (q.bid, q.ask) if q is not None else (_NAN, _NAN)
            broker.on_quote(ev.code, ev.ts, bid, ask, last=ev.price)
        elif isinstance(ev, Bar):
            # 봉에는 호가가 없다. bid=ask=close 로 먹이면 종가 이상 매수 지정가가 전부
            # 종가에 테이커 체결돼 through/touch 구분이 사라진다(낙관적). 고가·저가로
            # 먹이면 봉 안의 순서를 모르는 채 가장 유리한 체결을 가정하게 된다. 그래서
            # 호가는 없음(NaN)으로 두고 종가 하나로만 대기 판정한다 — 보수적 체결.
            broker.on_quote(ev.code, ev.ts, _NAN, _NAN, last=ev.close)
        else:  # pragma: no cover — 타입 밖 입력
            raise TypeError(f"알 수 없는 이벤트: {type(ev).__name__}")
