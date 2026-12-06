# `src/krx_quant_core/execution/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 61줄 · `execution` 패키지의 공개 표면(재수출만, 로직 없음)

## 1. 역할과 위치

- 계층: 패키지 진입점. 실계좌 HTTP 호출은 `kiwoom_broker` 하나에만 있다는 것과, 전략 코드가 `Broker` 프로토콜과 `EngineCore` 위에서 실매매·리플레이 어느 쪽이든 같은 모양으로 돈다는 것을 패키지 docstring 이 선언한다(`__init__.py:1-7`).
- 재수출 출처(`:9-24`): `book`, `broker`, `engine`, `events`, `guards`, `kiwoom_broker`, `kiwoom_spec`(일부), `oms`, `orders`, `paper`.
- 이 패키지를 `from krx_quant_core.execution import …` 로 쓰는 곳:
  - 테스트: `tests/execution/test_kiwoom_spec.py:7-8`(`kiwoom_spec as spec`, `strip_sign`), `test_kiwoom_order_bodies.py:18-27`, `test_order_guards.py:14`.
  - `src/` 내부는 하위 모듈을 직접 임포트한다(`backtest/replay.py:29-34`). 최상위 `krx_quant_core/__init__.py` 는 `execution` 을 재수출하지 않는다.
  - 소비 레포(scalp-it·daytrade-it)는 guide 예시처럼 이 패키지에서 임포트한다.
- 임포트 부작용: 하위 모듈 전부를 즉시 로드한다. `book` → `pandas`·`costs.model`, `paper` → `backtest.fills`(→ `backtest/__init__` 전체 로드), `oms` → `fcntl`(POSIX 전용). 네트워크·파일 I/O 는 없다(`KiwoomBroker` 정의만 로드되고 `kiwoom_client` 는 임포트하지 않는다).

## 2. 공개 API 표

`__all__`(`:26-61`, 34개) — 출처별:

| 출처 | 이름 |
|---|---|
| `book` | `PositionBook` |
| `broker` | `Broker` |
| `engine` | `Bar`, `EngineCore`, `Event`, `Quote`, `Strategy`, `StrategyContext`, `Trade` |
| `events` | `Fill`, `Holding`, `OpenOrder`, `OrderStatus`, `normalize_ord_no` |
| `guards` | `OrderGuard`, `OrderGuardConfig`, `count_limit_reason`, `evaluate_order`, `holdings_block_reason` |
| `kiwoom_broker` | `KiwoomBroker` |
| `kiwoom_spec` | `InvalidOrderBody`, `strip_sign`, `validate_order_body` |
| `oms` | `AlreadyRunning`, `InstanceLock`, `ManagedResult`, `OrderManager`, `ReconcileReport` |
| `orders` | `OrderBlocked`, `OrderIntent`, `OrderResult`, `cancel_body`, `modify_body` |
| `paper` | `PaperBroker` |

`__all__` 과 임포트 목록은 정확히 일치한다(임포트한 34개 이름이 모두 `__all__` 에 있고, `__all__` 의 이름이 모두 임포트돼 있다 — `:9-24` 와 `:27-60` 대조).

재수출하지 않는 것: `kiwoom_spec` 의 상수 전부(`BUY_API_ID`, `ORDER_BODY_FIELDS`, `TRDE_TP_*`, `TOKEN_SHARING_WARNING` 등 — `execution.kiwoom_spec` 로 접근), `kiwoom_broker.FILLED_ROWS_KEY`.

## 3. 함수·클래스별 상세

함수·클래스 정의가 없다. 임포트 순서(`:9-24`)는 알파벳 순이며, 실제 로드 순서는 의존 그래프가 정한다:

1. `.book`(`:9`) → `.events`, `costs.model`, `pandas`.
2. `.broker`(`:10`) → `.events`, `.orders` → `.kiwoom_spec`.
3. `.engine`(`:11`) → `.oms` → `market.session`, `risk.killswitch`, `.book`, `.broker`, `.guards`(→ `market.codes`), …; `.paper` → `backtest.fills`.
4. 나머지는 이미 로드된 모듈을 재사용.

`backtest.replay` 는 `execution.engine`·`execution.paper` 를 쓰고 `execution.paper` 는 `backtest.fills` 를 쓰므로 양방향 의존이다. `backtest/__init__` 이 `replay` 를 재수출하지 않아 순환이 끊긴다(`backtest/__init__.py:7-10`). 이 패키지도 `backtest.replay` 를 임포트하지 않는다 — 이 조건이 깨지면 순환 임포트가 난다.

## 4. 데이터 흐름 명세

데이터를 다루지 않는다. 공개 표면 기준의 사용 흐름(guide "같은 전략, 실매매와 리플레이"):

```
from krx_quant_core.execution import EngineCore, KiwoomBroker, OrderGuard, OrderGuardConfig, OrderManager, PositionBook, Quote
broker = KiwoomBroker(api, dry_run=True)                       # 기본 dry-run, fills_verified=False
guard  = OrderGuard(OrderGuardConfig(max_qty=10, price_band_pct=0.05))
oms    = OrderManager(broker, guard=guard, book=PositionBook(journal=…), order_log=…)
engine = EngineCore(strategy, oms)
engine.feed(Quote(...))   → [PaperBroker 판정] → oms.sync() → strategy.on_event → oms.buy/sell
```

## 5. 상태·동시성·I/O

- 모듈 수준 상태 없음. 임포트 시 I/O 없음. `fcntl` 임포트 때문에 Windows 에서 패키지 임포트가 실패한다(실행 호스트는 Linux 라는 전제).

## 6. 불변 조건과 계약

| 규칙 | 이 파일에서 |
|---|---|
| 실계좌 HTTP 는 `kiwoom_broker` 한 곳 | docstring `:4`. 실제로 `api.order.*`·`api.account.*` 호출은 `kiwoom_broker.py` 에만 있다. |
| `KiwoomBroker` 기본값은 `dry_run=True`, `fills_verified=False` | 재수출만 — 기본값은 `kiwoom_broker.py:162` |
| 재시도 금지·킬 비차단·토큰 | 하위 모듈 몫 |

## 7. 리뷰 소견

1. **[Info] 이름 충돌 주의가 공개 표면에 그대로 노출된다** — `__init__.py:11`, `:52`. `execution.Trade`(시세 체결 틱)와 `backtest.Trade`(청산 원장 행)가 같은 이름이다. guide 와 `engine.py:24-25` 가 별칭 임포트를 권하지만 패키지 차원의 별칭(예: `TradeTick`)은 없다. 깨지는 변경 없이 `TradeTick = Trade` 를 추가 재수출하는 방법이 있다.

2. **[Info] `kiwoom_spec` 의 검증 상태 상수가 재수출되지 않는다** — `__init__.py:21`. `TRDE_TP_MARKET_VERIFIED`·`TOKEN_SHARING_WARNING` 같은 안전 표식은 `execution.kiwoom_spec` 을 직접 열어야 보인다. 의도적 선택(상수 노출 최소화)이라면 그대로 두되, 소비 레포가 시장가 상수를 쓸 때 `TRDE_TP_MARKET_VERIFIED` 를 함께 보도록 `kiwoom_spec` docstring 이 이미 안내한다.

3. **[Info] 패키지 임포트만으로 `pandas`·`backtest` 전체가 로드된다** — `:9`, `:11`, `:24`. 실매매 데몬의 기동 시간·메모리에 영향이 있으나 안전 문제는 아니다.

## 8. 테스트 커버리지

- `tests/execution/test_order_guards.py:14`, `test_kiwoom_order_bodies.py:18-27`, `test_kiwoom_spec.py:7-8` 이 패키지 경로로 임포트해 재수출을 간접 확인한다.
- `__all__` 과 임포트 목록의 일치를 검사하는 테스트는 없다.
