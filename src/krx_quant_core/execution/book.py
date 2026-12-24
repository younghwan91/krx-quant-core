"""``PositionBook`` — 평단·실현손익(비용 차감)을 메모리 + journal 로 추적한다.

``OrderManager``(Task 6)가 체결마다 :meth:`PositionBook.apply` 를 호출해 장부를
갱신한다. 크래시 뒤 재시작해도 상태가 사라지지 않도록, ``journal`` 을 주면 모든
fill 을 JSONL 로 append(``fsync``)하고 :meth:`PositionBook.load` 로 재생해 복원한다.

비용 모델은 기본으로 **슬리피지 0** 인 :class:`KoreanCostModel` 을 쓴다 — 여기 오는
``price`` 는 이미 실제 체결가라 슬리피지를 또 반영하면 이중 계산이 된다(비용
모델 원래 용도는 백테스트에서 아직 안 일어난 체결가를 추정하는 것).
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, BinaryIO

import pandas as pd

from krx_quant_core.costs.model import CostModelConfig, KoreanCostModel

from .events import Fill, Holding, normalize_ord_no
from .schemas import FillJournalRow

__all__ = ["PositionBook"]

_log = logging.getLogger(__name__)

_TRADE_COLUMNS = ["code", "entry_ts", "exit_ts", "qty", "entry_price", "exit_price", "pnl"]


@dataclass
class _Position:
    """보유 1종목의 내부 상태.

    평단은 ``Decimal`` 로 들고 있다가 :class:`Holding` 으로 낼 때만 float 로 바꾼다.

    Attributes:
        qty: 보유 수량(주).
        avg_price: 가중평균 평단(원).
        entry_ts: 첫 매수 체결 시각.
    """

    qty: int
    avg_price: Decimal
    entry_ts: datetime


def _tail_fix(f: BinaryIO) -> bytes:
    """journal 이 개행 없이 끝났으면 다음 줄이 거기 붙지 않게 고친다.

    끝줄이 온전한 JSON 이면 개행만 빠진 것이라 먼저 쓸 개행을 돌려준다. 읽을 수 없으면 쓰다 만
    조각이라(전원·디스크 가득) 로그에 남기고 잘라낸다 — 두면 중간 줄이 깨져
    :meth:`PositionBook.load` 가 멈춘다.

    Args:
        f: ``a+b`` 로 연 journal.

    Returns:
        새 줄 앞에 붙일 바이트.
    """
    size = f.seek(0, os.SEEK_END)
    if size == 0:
        return b""
    f.seek(size - 1)
    if f.read(1) == b"\n":
        return b""
    f.seek(0)
    tail = f.read().rpartition(b"\n")[2]
    try:
        json.loads(tail)
    except ValueError:
        _log.error("journal 의 쓰다 만 끝줄을 잘라낸다(%s): %r", f.name, tail)
        f.truncate(size - len(tail))
        return b""
    return b"\n"


def _zero_slippage_cost_model() -> KoreanCostModel:
    """기본 비용 모델 — 슬리피지 0(체결가가 이미 실제 가격), 세율·수수료는 기본값.

    Returns:
        슬리피지 0 인 비용 모델.
    """
    return KoreanCostModel(
        CostModelConfig(kospi_slippage_pct=Decimal("0"), kosdaq_slippage_pct=Decimal("0"))
    )


class PositionBook:
    """체결로 갱신되는 포지션 장부. 매수는 평단 가중평균, 매도는 비용 차감 실현손익.

    ``n_round_trips`` 는 청산 체결(매도 fill) 수다 — 완전 청산된 포지션 수가 아니다.

    Attributes:
        realized_krw: 누적 실현 순손익(원, 비용 차감).
        n_round_trips: 청산 체결(매도 fill) 수.

    Args:
        journal: fill 을 append 할 JSONL 경로. ``None`` 이면 기록하지 않는다.
        market_of: 종목코드 → 시장(``"KOSPI"``/``"KOSDAQ"``) 함수.
        cost_model: 비용 모델. ``None`` 이면 슬리피지 0 기본 모델.
    """

    def __init__(
        self,
        *,
        journal: Path | str | None = None,
        market_of: Callable[[str], str] = lambda c: "KOSPI",
        cost_model: KoreanCostModel | None = None,
    ) -> None:
        self._journal_path = Path(journal) if journal is not None else None
        self._market_of = market_of
        self._cost_model = cost_model or _zero_slippage_cost_model()
        self._positions: dict[str, _Position] = {}
        self._trades: list[dict[str, Any]] = []
        #: (체결일, 정규화 주문번호) → 반영한 누적 수량. 재시작 뒤 체결 조회 기준선이 된다.
        self._filled: dict[tuple[date, str], int] = {}
        self.realized_krw: float = 0.0
        #: 청산 체결(매도 fill) 수 — 분할 청산은 여러 번 센다. "포지션이 완전히 0 으로
        #: 닫힌 횟수"가 아니다(부분 매도 두 번 = 2, 완전 청산 한 번이 아니라).
        self.n_round_trips: int = 0

    def apply(self, fill: Fill) -> float:
        """체결 1건을 반영한다. 이 체결로 실현된 순손익(원)을 돌려준다(매수는 0.0).

        Args:
            fill: 반영할 체결.

        Returns:
            이 체결로 실현된 순손익(원). 매수는 0.0.
        """
        realized = self._apply_no_journal(fill)
        if self._journal_path is not None:
            self._write_journal(fill)
        return realized

    def _apply_no_journal(self, fill: Fill) -> float:
        """journal 에 쓰지 않고 체결 1건을 장부에만 반영한다.

        Args:
            fill: 반영할 체결.

        Returns:
            이 체결로 실현된 순손익(원). 매수는 0.0.

        Raises:
            ValueError: ``fill.side`` 가 ``"buy"``·``"sell"`` 이 아닐 때.
        """
        if fill.side == "buy":
            realized = self._apply_buy(fill)
        elif fill.side == "sell":
            realized = self._apply_sell(fill)
        else:
            raise ValueError(f"알 수 없는 매매구분: {fill.side!r}")
        key = (fill.ts.date(), normalize_ord_no(fill.ord_no))
        self._filled[key] = self._filled.get(key, 0) + fill.qty
        return realized

    def filled_qty(self, on: date) -> dict[str, int]:
        """``on`` 에 이 장부가 반영한 주문별 누적 체결수량.

        journal 로 되살린 뒤 :meth:`.kiwoom_broker.KiwoomBroker.prime` 의 ``baseline`` 으로 넘기면
        프로세스가 내려가 있던 사이의 체결만 다시 나온다.

        Args:
            on: 체결일.

        Returns:
            정규화 주문번호 → 수량(주).
        """
        return {ord_no: qty for (day, ord_no), qty in self._filled.items() if day == on}

    def _apply_buy(self, fill: Fill) -> float:
        """매수 체결로 수량과 평단(가중평균)을 갱신한다.

        Args:
            fill: 매수 체결.

        Returns:
            항상 0.0(매수는 실현손익이 없다).
        """
        pos = self._positions.get(fill.code)
        price = Decimal(fill.price)
        if pos is None or pos.qty == 0:
            self._positions[fill.code] = _Position(
                qty=fill.qty, avg_price=price, entry_ts=fill.ts
            )
        else:
            new_qty = pos.qty + fill.qty
            new_avg = (pos.avg_price * pos.qty + price * fill.qty) / new_qty
            self._positions[fill.code] = _Position(
                qty=new_qty, avg_price=new_avg, entry_ts=pos.entry_ts
            )
        return 0.0

    def _apply_sell(self, fill: Fill) -> float:
        """매도 체결로 비용 차감 실현손익을 계산하고 청산 원장에 남긴다.

        Args:
            fill: 매도 체결.

        Returns:
            이 체결의 실현 순손익(원).

        Raises:
            ValueError: 매도 수량이 보유 수량보다 많을 때.
        """
        pos = self._positions.get(fill.code)
        held = pos.qty if pos is not None else 0
        if fill.qty > held:
            raise ValueError(
                f"보유 초과 매도: {fill.code} 매도수량={fill.qty} 보유수량={held}"
            )
        assert pos is not None  # held > 0 이면 pos 가 있어야 한다(held 는 pos.qty 에서 옴)

        market = self._market_of(fill.code)
        trade_date = fill.ts.date()
        avg = pos.avg_price
        qty = Decimal(fill.qty)
        sell_price = Decimal(fill.price)

        # 매수측 수수료는 cost_of_trade 를 거치지 않는다 — 그 경로는 apply_slippage 가
        # (슬리피지 0 이어도) round_to_tick 을 거쳐 가격을 호가단위로 스냅한다. 평단은
        # 가중평균이라 호가단위에 있으리라는 보장이 없고, 스냅되면 매수 대금(notional)이
        # 조용히 바뀌어 수수료가 달라진다. 매수는 실제로 낸 적 없는 가상의 청산이니
        # commission() 을 평단 그대로의 notional 에 직접 적용한다.
        buy_cost = self._cost_model.commission(avg * qty)
        # 매도측은 실제 체결가(항상 유효 호가)라 cost_of_trade 로 슬리피지 경로를 타도
        # 스냅으로 값이 바뀌지 않는다 — 세금까지 같이 나오는 이 경로를 그대로 쓴다.
        sell_cost = self._cost_model.cost_of_trade(sell_price, qty, "SELL", market, trade_date)
        gross = (sell_price - avg) * qty
        pnl = gross - buy_cost - sell_cost.commission - sell_cost.tax
        pnl_f = float(pnl)

        self._trades.append(
            {
                "code": fill.code,
                "entry_ts": pos.entry_ts,
                "exit_ts": fill.ts,
                "qty": fill.qty,
                "entry_price": float(avg),
                "exit_price": fill.price,
                "pnl": pnl_f,
            }
        )
        self.realized_krw += pnl_f
        self.n_round_trips += 1

        remaining = pos.qty - fill.qty
        if remaining == 0:
            del self._positions[fill.code]
        else:
            self._positions[fill.code] = replace(pos, qty=remaining)

        return pnl_f

    def position(self, code: str) -> Holding | None:
        """``code`` 의 현재 보유. 없으면 ``None``.

        Args:
            code: 종목코드.

        Returns:
            현재 보유. 없거나 0 주면 None.
        """
        pos = self._positions.get(code)
        if pos is None or pos.qty == 0:
            return None
        return Holding(code=code, qty=pos.qty, avg_price=float(pos.avg_price))

    def positions(self) -> dict[str, Holding]:
        """수량이 0 초과인 보유 전체.

        Returns:
            종목코드 → 보유.
        """
        return {
            code: Holding(code=code, qty=pos.qty, avg_price=float(pos.avg_price))
            for code, pos in self._positions.items()
            if pos.qty > 0
        }

    def to_frame(self) -> pd.DataFrame:
        """청산 원장: 매도 fill 하나당 한 행.

        Returns:
            ``code``·``entry_ts``·``exit_ts``·``qty``·``entry_price``·``exit_price``·``pnl``
            열의 DataFrame.
        """
        return pd.DataFrame(self._trades, columns=_TRADE_COLUMNS)

    def _write_journal(self, fill: Fill) -> None:
        """체결 1건을 journal 에 JSONL 로 append 하고 ``fsync`` 한다.

        Args:
            fill: 기록할 체결.
        """
        row: FillJournalRow = {
            "ord_no": fill.ord_no,
            "code": fill.code,
            "side": fill.side,
            "qty": fill.qty,
            "price": fill.price,
            "ts": fill.ts.isoformat(),
        }
        assert self._journal_path is not None
        self._journal_path.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
        with open(self._journal_path, "a+b") as f:
            f.write(_tail_fix(f) + line)
            f.flush()
            os.fsync(f.fileno())

    @classmethod
    def load(cls, journal: Path | str, **kw: Any) -> PositionBook:
        """journal 을 재생해 상태를 복원한다(재기록 안 함). 이후 ``apply`` 는 이어서 append.

        Args:
            journal: 재생할 JSONL 경로. 없으면 빈 장부.
            **kw: :class:`PositionBook` 생성자의 나머지 키워드 인자.

        Returns:
            복원된 장부(journal 경로가 걸려 있다). 개행 없이 끊긴 마지막 줄(쓰다 만 fill)은
            건너뛰고 ``logging.error`` 로 남긴다 — 그 fill 은 대사로 확인한다. 그 밖의 읽을 수
            없는 줄은 예외다.
        """
        path = Path(journal)
        book = cls(journal=None, **kw)
        if path.exists():
            with open(path, encoding="utf-8") as f:
                for raw in f:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        if raw.endswith("\n"):
                            raise
                        _log.error("journal 끝줄이 쓰다 말았다 — 건너뛴다(%s): %r", path, line)
                        continue
                    fill = Fill(
                        ord_no=row["ord_no"],
                        code=row["code"],
                        side=row["side"],
                        qty=int(row["qty"]),
                        price=int(row["price"]),
                        ts=datetime.fromisoformat(row["ts"]),
                    )
                    book._apply_no_journal(fill)
        book._journal_path = path
        return book
