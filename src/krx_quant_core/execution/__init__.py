"""주문 실행 — 주문 관리 계층(``OrderManager``)과 그 아래 브로커·장부·엔진, 키움 REST
프로토콜 상수, 주문 값 객체, 주문 안전 가드.

실계좌 HTTP 호출은 :mod:`.kiwoom_broker` 하나에만 있다. 전략 코드는 :class:`Broker`
프로토콜(:class:`PaperBroker`·:class:`KiwoomBroker`)과 :class:`EngineCore` 위에서
실매매·리플레이 어느 쪽이든 같은 모양으로 돈다(``backtest.replay.run_replay`` 참고).

주문 바디·주문 로그·장부 journal 한 줄의 모양은 :mod:`.schemas` 의 ``TypedDict`` 다.
"""

from .book import PositionBook
from .broker import Broker
from .engine import Bar, EngineCore, Event, Quote, Strategy, StrategyContext, Trade
from .events import Fill, Holding, OpenOrder, OrderStatus, normalize_ord_no
from .guards import (
    OrderGuard,
    OrderGuardConfig,
    count_limit_reason,
    evaluate_order,
    holdings_block_reason,
)
from .kiwoom_broker import KiwoomBroker
from .kiwoom_spec import InvalidOrderBody, strip_sign, validate_order_body
from .oms import (
    AlreadyRunning,
    InstanceLock,
    ManagedResult,
    OrderManager,
    ReconcileReport,
    RestoreReport,
)
from .orders import OrderBlocked, OrderIntent, OrderResult, cancel_body, modify_body
from .paper import PaperBroker
from .schemas import (
    CancelBody,
    FailureLogRow,
    FillEventRow,
    FillJournalRow,
    FillLogRow,
    KillStateRow,
    ModifyBody,
    OmsStateSnapshot,
    OrderBody,
    OrderLogLine,
    OrderLogRow,
    OrderRecord,
    PollFailedLogRow,
    StateRestoreLogRow,
)

__all__ = [
    "AlreadyRunning",
    "Bar",
    "Broker",
    "CancelBody",
    "EngineCore",
    "Event",
    "FailureLogRow",
    "Fill",
    "FillEventRow",
    "FillJournalRow",
    "FillLogRow",
    "Holding",
    "InstanceLock",
    "InvalidOrderBody",
    "KillStateRow",
    "KiwoomBroker",
    "ManagedResult",
    "ModifyBody",
    "OmsStateSnapshot",
    "OpenOrder",
    "OrderBlocked",
    "OrderBody",
    "OrderGuard",
    "OrderGuardConfig",
    "OrderIntent",
    "OrderLogLine",
    "OrderLogRow",
    "OrderManager",
    "OrderRecord",
    "OrderResult",
    "OrderStatus",
    "PaperBroker",
    "PollFailedLogRow",
    "PositionBook",
    "Quote",
    "ReconcileReport",
    "RestoreReport",
    "StateRestoreLogRow",
    "Strategy",
    "StrategyContext",
    "Trade",
    "cancel_body",
    "count_limit_reason",
    "evaluate_order",
    "holdings_block_reason",
    "modify_body",
    "normalize_ord_no",
    "strip_sign",
    "validate_order_body",
]
