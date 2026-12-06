"""주문 실행 층이 내보내는 dict 의 모양 — 키움 주문 바디와 주문 로그·장부 journal 한 줄.

여기 있는 것은 전부 :class:`~typing.TypedDict` 라 **런타임에는 평범한 dict** 다. 생산자
(:mod:`.orders`·:mod:`.oms`·:mod:`.book`)는 예전과 같은 dict 를 같은 키 순서로 만들고, 이
모듈은 그 모양을 타입으로 적어 둘 뿐이다. 소비 레포가 주문 로그 JSONL 을 파싱할 때 기대해도
되는 키가 여기다 — 키를 바꾸면 ``tests/test_schemas.py`` 가 실제 출력과 대조해 막는다.

이 모듈은 ``from __future__ import annotations`` 를 쓰지 않는다. 주석이 문자열로 미뤄지면
``NotRequired`` 를 런타임에 못 읽어 ``__required_keys__``·``__optional_keys__`` 가 틀린다
(파이썬 문서의 TypedDict 주의사항). 스키마 테스트가 그 두 속성으로 대조한다.
"""

from typing import Literal, NotRequired, TypedDict

__all__ = [
    "CancelBody",
    "FailureLogRow",
    "FillEventRow",
    "FillJournalRow",
    "FillLogRow",
    "KillStateRow",
    "ModifyBody",
    "OmsStateSnapshot",
    "OrderBody",
    "OrderLogLine",
    "OrderLogRow",
    "OrderRecord",
    "PollFailedLogRow",
    "StateRestoreLogRow",
]


# ── 키움 주문 바디(HTTP 요청) ─────────────────────────────────────────────────────


class OrderBody(TypedDict):
    """매수 ``kt10000``·매도 ``kt10001`` 바디(:meth:`.orders.OrderIntent.body`). 값은 문자열."""

    dmst_stex_tp: str
    stk_cd: str
    ord_qty: str
    ord_uv: str
    trde_tp: str


class CancelBody(TypedDict):
    """취소 ``kt10003`` 바디(:func:`.orders.cancel_body`). ``cncl_qty="0"`` = 잔량 전부."""

    dmst_stex_tp: str
    orig_ord_no: str
    stk_cd: str
    cncl_qty: str


class ModifyBody(TypedDict):
    """정정 ``kt10002`` 바디(:func:`.orders.modify_body`). 조건가는 줬을 때만 실린다."""

    dmst_stex_tp: str
    orig_ord_no: str
    stk_cd: str
    mdfy_qty: str
    mdfy_uv: str
    mdfy_cond_uv: NotRequired[str]


# ── 주문 로그(order_log JSONL) ────────────────────────────────────────────────────


class OrderRecord(TypedDict):
    """:meth:`.orders.OrderResult.to_record` — 주문 결과 한 줄. 비밀(토큰·계좌번호) 없음.

    ``return_msg`` 는 거부 사유가 있을 때만 실린다(없으면 키가 없다).
    """

    ts: str
    side: str
    code: str
    name: str
    qty: int
    price: int
    exchange: str
    dry_run: bool
    submitted: bool
    blocked: bool
    blocked_reason: str
    ord_no: str | None
    return_code: int | None
    return_msg: NotRequired[str]


class OrderLogRow(OrderRecord):
    """``OrderManager`` 가 주문·취소마다 쓰는 줄 = :class:`OrderRecord` + 매니저가 매긴 상태.

    ``status`` 는 :class:`.events.OrderStatus` 의 값 문자열(``"submitted"`` 등)이다.
    """

    status: str


class FillLogRow(TypedDict):
    """``OrderManager._fill_row`` — 체결 1건을 로그에 옮긴 모양(``event`` 는 호출부가 붙인다).

    ``ts`` 는 매니저 시계(초 단위, 공백 구분), ``fill_ts`` 는 체결 시각의 ISO 문자열이다.
    """

    ts: str
    ord_no: str
    code: str
    side: str
    qty: int
    price: int
    fill_ts: str


class FillEventRow(FillLogRow):
    """장부에 반영하지 않은 체결 — 남의 주문(``foreign_fill``)·장부가 거부(``unmatched_fill``)·
    장부 반영 중 다른 예외(``book_apply_failed``, journal I/O 등).

    ``error`` 는 ``unmatched_fill``(``PositionBook.apply`` 의 ``ValueError`` 문구)과
    ``book_apply_failed``(``"<예외 타입>: <문구>"``)에만 있다.
    """

    event: Literal["foreign_fill", "unmatched_fill", "book_apply_failed"]
    error: NotRequired[str]


class FailureLogRow(TypedDict):
    """청산 경로의 조회 실패(``holdings_failed``·``open_orders_failed``). 청산은 계속 돈다."""

    ts: str
    event: Literal["holdings_failed", "open_orders_failed"]
    code: str
    error: str


class PollFailedLogRow(TypedDict):
    """``sync`` 의 체결 조회 실패. 종목이 정해지지 않아 ``code`` 가 없다."""

    ts: str
    event: Literal["poll_fills_failed"]
    error: str


class StateRestoreLogRow(TypedDict):
    """``OrderManager(state_path=...)`` 가 생성 때 남기는 재시작 복원 결과 한 줄(옵트인).

    값은 :class:`~.oms_state.RestoreReport` 와 같다. ``state_day`` 는 파일이 저장된 날(ISO,
    읽지 못했으면 null), ``own_orders``·``open_realized`` 는 되살린 **개수**다. ``error`` 는
    ``status == "corrupt"`` 일 때만 실린다.
    """

    ts: str
    event: Literal["state_restore"]
    status: Literal["restored", "stale", "missing", "corrupt"]
    state_day: str | None
    own_orders: int
    open_realized: int
    kill: Literal["none", "restored", "escalated", "kept"]
    error: NotRequired[str]


#: order_log JSONL 한 줄이 될 수 있는 모양 전부. ``event`` 키가 있으면 이벤트 줄, 없으면
#: 주문 줄(:class:`OrderLogRow`)이다.
OrderLogLine = (
    OrderLogRow | FillEventRow | FailureLogRow | PollFailedLogRow | StateRestoreLogRow
)


# ── 장부 journal(PositionBook journal JSONL) ─────────────────────────────────────


class FillJournalRow(TypedDict):
    """``PositionBook`` journal 한 줄 — 재시작 때 :meth:`.book.PositionBook.load` 가 재생한다.

    ``ts`` 는 체결 시각의 ISO 문자열이다(주문 로그의 ``fill_ts`` 와 같은 값).
    """

    ord_no: str
    code: str
    side: str
    qty: int
    price: int
    ts: str


# ── OMS 상태 파일(OrderManager state_path, 재시작 복원) ─────────────────────────────


class KillStateRow(TypedDict):
    """상태 파일의 ``kill`` 값 — :class:`~krx_quant_core.risk.killswitch.KillSwitch` 공개 필드.

    ``day`` 는 킬스위치가 마지막으로 관측한 날(ISO, 관측 전이면 null)이다.
    """

    day: str | None
    realized_krw: float
    peak_realized_krw: float
    consecutive_losses: int
    wins: int
    losses: int
    killed: bool
    kill_reason: str


class OmsStateSnapshot(TypedDict):
    """``OrderManager(state_path=...)`` 상태 파일 한 개(JSON). 재시작 복원의 정본이다.

    ``day`` 는 저장한 날(매니저 시계 날짜, ISO). ``own_orders`` 는 정규화한 주문번호(정렬),
    ``open_realized`` 는 종목 → 분할 청산 누적 손익(원), ``kill`` 은 킬스위치가 없으면 null.
    키·타입을 바꾸면 :data:`~.oms_state.STATE_VERSION` 을 올린다 — 모르는 버전은 손상으로 본다.
    """

    version: int
    day: str
    own_orders: list[str]
    open_realized: dict[str, float]
    kill: KillStateRow | None
