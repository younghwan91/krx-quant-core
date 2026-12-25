"""``run_replay`` — 과거 이벤트를 ``PaperBroker`` 위 :class:`EngineCore` 로 다시 흘린다.

실매매와 **같은 전략 객체**를 그대로 받는다. 주문은 실매매와 같은 ``OrderManager``
(킬·가드·장부)를 거치고, 체결만 ``PaperBroker`` 가 시세로 판정한다. 비용은 장부
(``PositionBook``)가 청산 때 뺀다 — 백테스트 회계와 실매매 장부가 같은 코드다.

시계는 벽시계가 아니라 **이벤트 시각**이다. 벽시계를 쓰면 가드의 일일 카운터·킬스위치
날짜·주문 로그 시각이 리플레이하는 날과 어긋나고, 같은 입력을 두 번 돌려도 결과가
달라진다(결정론이 깨진다). 첫 이벤트 전에는 1970-01-01 KST 를 쓴다.

한 번의 ``run_replay`` 는 한 거래일·한 계좌다. 여러 날은 호출부가 나눠 병렬로 돌린다.
끝나도 미청산 포지션을 강제로 닫지 않는다 — 청산 규칙은 전략 몫이고, 남은 포지션은
``book`` 에 그대로 보인다.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd

from krx_quant_core.costs.model import KoreanCostModel
from krx_quant_core.execution.book import PositionBook
from krx_quant_core.execution.engine import Bar, EngineCore, Event, Quote, Strategy, Trade
from krx_quant_core.execution.events import Fill
from krx_quant_core.execution.guards import OrderGuard, OrderGuardConfig
from krx_quant_core.execution.oms import OrderManager
from krx_quant_core.execution.paper import PaperBroker
from krx_quant_core.market.session import KST
from krx_quant_core.risk.killswitch import KillSwitch, KillSwitchConfig

from .fills import FillBasis

__all__ = ["ReplayResult", "merge_events", "run_replay"]

_EPOCH = datetime(1970, 1, 1, tzinfo=KST)
_FILL_COLUMNS = [f.name for f in fields(Fill)]
#: 같은 시각이면 호가 → 체결 → 봉. 봉은 구간이 닫힌 뒤의 요약이라 가장 늦게 안다.
_KIND_ORDER: dict[type, int] = {Quote: 0, Trade: 1, Bar: 2}


def _default_guard_config() -> OrderGuardConfig:
    """리플레이 기본 가드 설정을 만든다.

    Returns:
        수량 상한만 둔 :class:`OrderGuardConfig`.
    """
    # 리플레이 기본값: 수량 상한만 두고 가격 밴드·횟수 상한은 끈다(전략 검증이 목적).
    return OrderGuardConfig(
        max_qty=10, price_band_pct=0.0, max_orders_per_code=0, max_orders_total=0
    )


@dataclass
class ReplayResult:
    """리플레이 결과.

    ``orders`` 는 주문 로그 중 주문 행만(차단·제출·거부·취소), ``events`` 는 그 밖의
    기록 행(``"event"`` 키가 있는 행 — 예: 장부가 적용 못 한 ``unmatched_fill``)이다.
    둘을 섞으면 주문 수를 세는 쪽이 조용히 틀린다. ``trades`` 는 장부의 청산 원장
    (매도 fill 한 건당 한 행).

    Attributes:
        fills: 체결 프레임(열 = :class:`Fill` 필드).
        orders: 주문 로그 중 주문 행.
        book: 리플레이가 끝난 뒤의 장부.
        trades: 장부의 청산 원장 프레임.
        events: 주문 행이 아닌 기록 행.
    """

    fills: pd.DataFrame
    orders: list[dict]
    book: PositionBook
    trades: pd.DataFrame
    events: list[dict] = field(default_factory=list)


def _frame_events(df: pd.DataFrame | None, cls: type) -> list[Event]:
    """DataFrame 행들을 ``cls`` 이벤트 객체 목록으로 바꾼다.

    Args:
        df: 열 이름이 이벤트 필드명인 프레임. None 이면 빈 목록.
        cls: 이벤트 클래스(:class:`Quote`·:class:`Trade`·:class:`Bar`).

    Returns:
        입력 행 순서대로의 이벤트 목록.

    Raises:
        ValueError: ``ts`` 에 NaT/빈 값이 있거나 ``code`` 열이 문자열이 아닐 때.
    """
    if df is None:
        return []
    kind = cls.__name__
    if "ts" in df.columns:
        n_bad = int(df["ts"].isna().sum())
        if n_bad:
            # NaT 는 정렬 키로 비교가 안 돼 순서가 임의가 된다 — 결정론이 조용히 깨진다.
            raise ValueError(f"{kind} ts 에 NaT/빈 값: {n_bad}행")
    if "code" in df.columns:
        dtype = df["code"].dtype
        if not (pd.api.types.is_object_dtype(dtype) or isinstance(dtype, pd.StringDtype)):
            # 숫자로 읽힌 종목코드는 앞자리 0 이 이미 사라졌다(005930 → 5930).
            raise ValueError(f"{kind} code 열이 문자열이 아니다({dtype}) — 앞자리 0 유실")
    if df.empty:
        return []
    all_fields = [f.name for f in fields(cls)]
    names = [name for name in all_fields if name in df.columns]
    numeric = [n for n in names if n not in ("ts", "code")]
    # 빠른 길은 원래 행 단위 변환과 결과가 같다고 증명된 입력에만 쓴다: 열 이름이 겹치지 않고
    # 숫자 열이 numpy 정수/실수형일 때. object·nullable 열(None/pd.NA)은 원래대로 float() 가
    # 예외를 내야 하므로 행 단위 경로로 보낸다.
    if df.columns.duplicated().any() or not all(
        isinstance(df[n].dtype, np.dtype) and df[n].dtype.kind in "iuf" for n in numeric
    ):
        return _frame_events_rows(df, cls, names)
    cols = []
    for name in names:
        s = df[name]
        if name == "ts":
            if pd.api.types.is_datetime64_any_dtype(s.dtype):
                if s.dt.tz is None:
                    s = s.dt.tz_localize(KST)
                cols.append([t.to_pydatetime() for t in s])
            else:
                cols.append(
                    [
                        (t if t.tzinfo is not None else t.tz_localize(KST)).to_pydatetime()
                        for t in (pd.Timestamp(v) for v in s)
                    ]
                )
        elif name == "code":
            cols.append([str(v) for v in s])
        else:
            cols.append(s.to_numpy(dtype=float, copy=False).tolist())
    if names == all_fields:
        return [cls(*row) for row in zip(*cols, strict=True)]
    return [cls(**dict(zip(names, row, strict=True))) for row in zip(*cols, strict=True)]


def _frame_events_rows(df: pd.DataFrame, cls: type, names: list[str]) -> list[Event]:
    """행 단위 원래 변환. 빠른 길이 같은 결과를 보장하지 못하는 입력용.

    Args:
        df: 이벤트 프레임.
        cls: 이벤트 클래스.
        names: ``cls`` 필드 중 ``df`` 에 있는 열 이름.

    Returns:
        입력 행 순서대로의 이벤트 목록.
    """
    out: list[Event] = []
    for row in df[names].to_dict("records"):
        kw = {}
        for name, value in row.items():
            if name == "ts":
                ts = pd.Timestamp(value)
                if ts.tzinfo is None:
                    ts = ts.tz_localize(KST)
                kw[name] = ts.to_pydatetime()
            elif name == "code":
                kw[name] = str(value)
            else:
                kw[name] = float(value)
        out.append(cls(**kw))
    return out


def merge_events(
    *,
    quotes: pd.DataFrame | None = None,
    trades: pd.DataFrame | None = None,
    bars: pd.DataFrame | None = None,
) -> list[Event]:
    """DataFrame(열 이름 = 이벤트 필드명)을 시각순 이벤트 목록으로 합친다.

    정렬 키는 ``(ts, 종류 순서, 입력 순서)`` — 안정 정렬이라 같은 시각·같은 종류는
    입력 순서를 지킨다. 같은 입력이면 언제나 같은 순서(리플레이 결정론의 전제).

    ``ts`` 가 tz-naive 면 **KST 로 붙인다**(KRX 데이터는 KST 벽시계로 저장된다). naive 와
    aware 가 섞이면 정렬 비교가 ``TypeError`` 로 터지고, 전략이 ``now_kst()``(aware)와
    비교할 때도 터진다. 이미 aware 인 값은 그 시간대 그대로 둔다(같은 순간이면 비교 동일).

    Args:
        quotes: 호가 프레임(:class:`Quote` 필드).
        trades: 체결 프레임(:class:`Trade` 필드).
        bars: 봉 프레임(:class:`Bar` 필드).

    Returns:
        시각순으로 정렬된 이벤트 목록.
    """
    evs = _frame_events(quotes, Quote) + _frame_events(trades, Trade) + _frame_events(bars, Bar)
    return sorted(evs, key=lambda e: (e.ts, _KIND_ORDER[type(e)]))


def _liquidate(book: PositionBook, events: list[Event]) -> list[Fill]:
    """남은 보유를 종목별 마지막 관측가로 장부에서 청산한다.

    Args:
        book: 청산을 적용할 장부.
        events: 리플레이한 이벤트 목록.

    Returns:
        장부에 적용한 ``ord_no="END"`` 매도 체결 목록.

    Raises:
        ValueError: 보유 종목의 관측 가격이 하나도 없을 때.
    """
    last: dict[str, tuple[float, datetime]] = {}
    for ev in events:
        if isinstance(ev, Bar):
            last[ev.code] = (ev.close, ev.ts)
        elif isinstance(ev, Trade):
            last[ev.code] = (ev.price, ev.ts)
        elif isinstance(ev, Quote) and ev.bid > 0:
            last[ev.code] = (ev.bid, ev.ts)
    out: list[Fill] = []
    for code, holding in book.positions().items():
        if code not in last:
            raise ValueError(f"liquidate_at_end: no price observed for held {code}")
        price, ts = last[code]
        fill = Fill(
            ord_no="END", code=code, side="sell", qty=holding.qty, price=int(round(price)), ts=ts
        )
        book.apply(fill)
        out.append(fill)
    return out


def run_replay(
    strategy: Strategy,
    events: Iterable[Event],
    *,
    guard_config: OrderGuardConfig | None = None,
    kill_config: KillSwitchConfig | None = None,
    fill_basis: FillBasis = "through",
    latency_sec: float = 0.0,
    market_of: Callable[[str], str] = lambda c: "KOSPI",
    cost_model: KoreanCostModel | None = None,
    latency_from: Literal["code", "market"] = "code",
    liquidate_at_end: bool = False,
) -> ReplayResult:
    """``events`` 를 순서대로 ``PaperBroker`` 위 엔진에 먹이고 결과를 모은다.

    Args:
        strategy: 실매매와 같은 전략 객체.
        events: 시각순 이벤트(:func:`merge_events` 결과 등).
        guard_config: 주문 가드 설정. None 이면 리플레이 기본값.
        kill_config: 킬스위치 설정. None 이면 킬스위치 없음.
        fill_basis: ``PaperBroker`` 지정가 체결 판정 기준.
        latency_sec: ``PaperBroker`` 체결 지연(초).
        latency_from: 지연 기준 시각(:class:`~..execution.paper.PaperBroker`). 여러 종목을 함께
            재생하며 ``latency_sec`` 를 쓰면 ``"market"`` 이 맞다. 기본은 기존 수치 그대로다.
        market_of: 종목 코드 → 시장 구분 함수(장부 비용용).
        cost_model: 장부(:class:`PositionBook`)가 청산 때 뺄 비용 모델. 기본은 장부 기본값
            (슬리피지 0 — 체결가에 이미 들어 있다). daytrade-it 처럼 자기 비용 모델이 있으면
            넘긴다(전엔 체결을 두 번째 장부에 다시 적어야 했다).
        liquidate_at_end: 끝에 남은 보유를 종목별 **마지막 관측가**(봉 종가·체결가·매수1호가)로
            장부에서 청산한다(``ord_no="END"`` 체결로 ``fills``·``trades`` 에 남는다). 주문·가드·
            ``fill_basis`` 를 거치지 않는 회계상 청산이다 — 가격은 매수1호가가 아니라 마지막
            체결가/종가일 수 있고(원 단위 반올림), 시각은 그 관측 시각이다(지연 체결보다
            이를 수 있다).

    Returns:
        체결·주문·장부·청산 원장을 담은 :class:`ReplayResult`.
    """
    engine: EngineCore | None = None

    def clock() -> datetime:
        """이벤트 시계. 엔진 시각이 없으면 1970-01-01 KST."""
        return (engine.ctx.now if engine is not None else None) or _EPOCH

    broker = PaperBroker(fill_basis=fill_basis, latency_sec=latency_sec, latency_from=latency_from)
    guard = OrderGuard(guard_config or _default_guard_config(), clock=clock)
    book = PositionBook(market_of=market_of, cost_model=cost_model)
    kill = KillSwitch(kill_config) if kill_config is not None else None

    # 이벤트를 먼저 목록으로 굳혀 첫 시각을 안다 — on_start 에서 낸 주문도 1970 시계가
    # 아니라 그날 시계로 가드 카운터·킬 날짜·로그 시각에 잡혀야 한다(1970 날짜로 센 주문은
    # 첫 이벤트에서 일일 카운터가 리셋되며 사라져 상한을 우회한다).
    events = list(events)
    fills: list[Fill] = []
    # 주문 로그는 OrderManager 의 공개 경로(order_log jsonl)를 그대로 쓰고 끝에 읽는다 —
    # 실매매 주문 로그와 같은 행 모양이 리플레이 결과에도 남는다.
    with tempfile.TemporaryDirectory(prefix="kqc-replay-") as tmp:
        log_path = Path(tmp) / "orders.jsonl"
        oms = OrderManager(
            broker, guard=guard, book=book, kill=kill, clock=clock, order_log=log_path
        )
        engine = EngineCore(strategy, oms)
        if events:
            engine.ctx.now = events[0].ts
        engine.start()
        for ev in events:
            fills.extend(engine.feed(ev))
        engine.end()
        if liquidate_at_end:
            fills.extend(_liquidate(book, events))
        rows: list[dict] = []
        if log_path.exists():
            with open(log_path, encoding="utf-8") as f:
                rows = [json.loads(line) for line in f if line.strip()]

    fills_df = pd.DataFrame([asdict(f) for f in fills], columns=_FILL_COLUMNS)
    return ReplayResult(
        fills=fills_df,
        orders=[r for r in rows if "event" not in r],
        book=book,
        trades=book.to_frame(),
        events=[r for r in rows if "event" in r],
    )
