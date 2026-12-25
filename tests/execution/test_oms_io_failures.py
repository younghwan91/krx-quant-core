"""주문 로그·장부 I/O 실패가 실주문 경로를 예외로 끊지 않는다 (AUDIT_MASTER H1·H2).

- H1: ``order_log`` 쓰기는 ``broker.submit`` 뒤에 일어난다. 여기서 예외가 나가면 이미 나간 주문이
  호출부에 실패로 보여 재시도 → 이중 주문이 된다. 로그 실패는 표준 로거로만 남는다.
- H2: ``sync`` 는 커서가 이미 넘어간 배치를 처리한다. ``book.apply`` 가 ``ValueError`` 가 아닌
  예외(journal I/O 등)를 내도 남은 fill 은 장부에 반영돼야 한다.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime

from krx_quant_core.execution.book import PositionBook
from krx_quant_core.execution.events import Fill, OrderStatus
from krx_quant_core.execution.guards import OrderGuard, OrderGuardConfig
from krx_quant_core.execution.oms import OrderManager
from krx_quant_core.execution.paper import PaperBroker

CODE = "005930"
OTHER = "000660"
T0 = datetime(2026, 9, 16, 9, 0, 0)


def _clock() -> datetime:
    return T0


def _om(broker: PaperBroker, *, book: PositionBook | None = None, order_log=None) -> OrderManager:
    guard = OrderGuard(OrderGuardConfig(max_qty=10, price_band_pct=0.03), clock=_clock)
    return OrderManager(
        broker,
        guard=guard,
        book=book if book is not None else PositionBook(),
        clock=_clock,
        order_log=order_log,
    )


def _unwritable_log(tmp_path):
    """부모 경로가 일반 파일이라 mkdir 이 FileExistsError(OSError)를 내는 로그 경로."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    return blocker / "orders.jsonl"


def test_order_log_failure_does_not_raise_after_submit(tmp_path, caplog):
    broker = PaperBroker()
    om = _om(broker, order_log=_unwritable_log(tmp_path))

    with caplog.at_level(logging.ERROR, logger="krx_quant_core.execution.oms"):
        mr = om.buy(CODE, 1, 10_000, ref_price=10_000)

    assert mr.status is OrderStatus.SUBMITTED
    assert len(om.own_orders) == 1
    assert len(broker.open_orders()) == 1
    assert any("order_log write failed" in r.getMessage() for r in caplog.records)


def test_order_log_failure_on_blocked_sell_returns_result(tmp_path):
    om = _om(PaperBroker(), order_log=_unwritable_log(tmp_path))
    mr = om.sell(CODE, 1, 10_000)  # 보유 없음 → 차단, 로그 쓰기 실패
    assert mr.status is OrderStatus.BLOCKED


class _ForeignBroker(PaperBroker):
    """같은 계좌 다른 데몬의 체결을 배치 앞에 섞는 브로커."""

    def __init__(self, extra: list[Fill]) -> None:
        super().__init__()
        self.extra = extra

    def poll_fills(self) -> list[Fill]:
        out = self.extra + super().poll_fills()
        self.extra = []
        return out


def test_sync_log_failure_on_foreign_fill_keeps_rest_of_batch(tmp_path):
    foreign = Fill("0000777", OTHER, "buy", 3, 50_000, T0)
    broker = _ForeignBroker([foreign])
    book = PositionBook()
    om = _om(broker, book=book, order_log=_unwritable_log(tmp_path))
    assert om.buy(CODE, 2, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    broker.on_quote(CODE, T0, bid=9_990, ask=10_000)

    fills = om.sync()

    assert [f.code for f in fills] == [CODE]
    assert om.foreign_fills == [foreign]
    assert book.position(CODE).qty == 2


class _FlakyBook(PositionBook):
    """한 종목의 fill 에서 journal 쓰기 실패처럼 OSError 를 내는 장부."""

    def __init__(self, fail_code: str) -> None:
        super().__init__()
        self.fail_code = fail_code

    def apply(self, fill: Fill) -> float:
        if fill.code == self.fail_code:
            raise OSError("disk full")
        return super().apply(fill)


def test_sync_book_io_error_does_not_drop_rest_of_batch(tmp_path):
    log = tmp_path / "orders.jsonl"
    broker = PaperBroker()
    book = _FlakyBook(CODE)
    om = _om(broker, book=book, order_log=log)
    assert om.buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    assert om.buy(OTHER, 1, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    broker.on_quote(CODE, T0, bid=9_990, ask=10_000)
    broker.on_quote(OTHER, T0, bid=9_990, ask=10_000)

    fills = om.sync()

    assert [f.code for f in fills] == [CODE, OTHER]
    assert om.unmatched_fills == [fills[0]]
    assert book.position(OTHER).qty == 1
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    failed = [r for r in rows if r.get("event") == "book_apply_failed"]
    assert len(failed) == 1
    assert failed[0]["code"] == CODE and failed[0]["error"] == "OSError: disk full"


# ---------------------------------------------------------------- 개행 없이 끝난 주문 로그


def _log_one_order(log) -> None:
    mr = _om(PaperBroker(), order_log=log).buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.SUBMITTED


def test_order_log_append_after_lost_newline_keeps_both_rows(tmp_path):
    """끝줄이 온전한데 개행만 빠졌으면 앞 행과 새 행이 둘 다 읽힌다."""
    log = tmp_path / "orders.jsonl"
    log.write_text('{"event": "before"}', encoding="utf-8")

    _log_one_order(log)

    first, second = log.read_text(encoding="utf-8").splitlines()
    assert json.loads(first) == {"event": "before"}
    assert json.loads(second)["status"] == "submitted"


def test_order_log_append_after_torn_line_keeps_fragment_apart(tmp_path):
    """쓰다 만 끝줄은 증거로 남기고, 새 행은 거기 붙지 않는다(한글 바이트 중간에서 잘린 경우)."""
    log = tmp_path / "orders.jsonl"
    torn = '{"event": "before"}\n{"blocked_reason": "청'.encode()[:-1]
    log.write_bytes(torn)

    _log_one_order(log)

    data = log.read_bytes()
    assert data.startswith(torn + b"\n")
    assert json.loads(data[len(torn) + 1 :])["status"] == "submitted"


def test_order_log_adds_no_blank_line_when_newline_is_present(tmp_path):
    log = tmp_path / "orders.jsonl"
    log.write_text('{"event": "before"}\n', encoding="utf-8")

    _log_one_order(log)

    assert len(log.read_text(encoding="utf-8").split("\n")) == 3  # 두 행 + 끝 개행


def test_order_log_still_appends_when_tail_cannot_be_read(tmp_path):
    """끝을 확인하지 못해도(쓰기 전용 로그) 행은 남긴다."""
    log = tmp_path / "orders.jsonl"
    log.write_text('{"event": "before"}\n', encoding="utf-8")
    log.chmod(0o200)
    try:
        _log_one_order(log)
    finally:
        log.chmod(0o600)
    assert json.loads(log.read_text(encoding="utf-8").splitlines()[1])["status"] == "submitted"
