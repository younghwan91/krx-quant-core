# `src/krx_quant_core/execution/oms.py` — 심층 리뷰

> 기준 커밋 c25c58d · 514줄 · 브로커 위 주문관리 계층(`OrderManager`)·단일 인스턴스 잠금(`InstanceLock`)·대사 보고(`ReconcileReport`)

## 1. 역할과 위치

- 계층: `execution` 패키지의 최상위 조립층이다. 전략(`engine.StrategyContext.oms`)이 직접 부르는 유일한 주문 창구이고, 아래로 `Broker` 프로토콜(`broker.py`), `OrderGuard`(`guards.py`), `PositionBook`(`book.py`), `KillSwitch`(`risk/killswitch.py`)를 묶는다.
- 의존(임포트): `fcntl`·`json`·`os`(`oms.py:35-37`), `market.session.now_kst`(`oms.py:44`), `risk.killswitch.KillSwitch`(`oms.py:45`), `.book.PositionBook`·`.broker.Broker`·`.events.{Fill, OrderStatus, normalize_ord_no}`·`.guards.OrderGuard`·`.orders.{OrderIntent, OrderResult}`(`oms.py:46-50`).
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:22` — `AlreadyRunning, InstanceLock, ManagedResult, OrderManager, ReconcileReport` 재수출.
  - `src/krx_quant_core/execution/engine.py:35` — `EngineCore` 가 `OrderManager` 를 받는다.
  - `src/krx_quant_core/backtest/replay.py:33` — `run_replay` 가 `PaperBroker` 위에 `OrderManager` 를 만든다(`replay.py:225-227`).
  - `tests/execution/test_oms.py`(37개 테스트), `tests/execution/test_engine.py`, `tests/backtest/test_replay.py`(간접).
  - `scripts/` 에서는 임포트하지 않는다.
- `fcntl` 을 쓰므로 POSIX 전용이다(Windows 에서는 임포트 자체가 실패한다).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `AlreadyRunning` | `class AlreadyRunning(RuntimeError)` | — | — | 잠금 충돌 신호. 데몬은 정상 종료로 다뤄야 한다(guide "안전 규칙"). |
| `InstanceLock` | `InstanceLock(path: Path \| str)` | 인스턴스 | — | 생성 시 아무 I/O 도 하지 않는다(`oms.py:74-76`). |
| `InstanceLock.acquire` | `() -> InstanceLock` | `self` | `AlreadyRunning`, `OSError` | 이미 잡았으면 무동작(`oms.py:79-80`). |
| `InstanceLock.release` | `() -> None` | `None` | `OSError`(close 실패 시) | 두 번 불러도 안전(`oms.py:99-100`). |
| `InstanceLock.__enter__/__exit__` | 컨텍스트 매니저 | `InstanceLock` / `None` | `acquire` 와 같다 | 예외를 삼키지 않는다(`__exit__` 가 `None` 반환). |
| `ReconcileReport` | `@dataclass(frozen=True)` `(only_book, only_broker, qty_mismatch)` | — | — | `qty_mismatch` 값은 `(장부, 브로커)`(`oms.py:121`). |
| `ReconcileReport.ok` | property | `bool` | — | 세 dict 가 모두 비었을 때 `True`(`oms.py:127-129`). |
| `ManagedResult` | `@dataclass` `(result: OrderResult, status: OrderStatus)` | — | — | 가변 dataclass. |
| `OrderManager` | `OrderManager(broker, *, guard, book, kill=None, clock=now_kst, order_log=None, own_orders_only=True, preorder_holdings_check=False, guard_sells=False, count_rejected=False, loss_eps=0.0)` | 인스턴스 | — | 생성자는 I/O 를 하지 않는다. |
| `OrderManager.buy` | `(code: str, qty: int, price: int, *, ref_price: float \| None) -> ManagedResult` | `ManagedResult` | 브로커 예외는 삼킨다. `_log_row` 의 `OSError` 는 샌다(소견 3) | `ref_price` 는 키워드 전용·필수. |
| `OrderManager.sell` | `(code, qty, price, *, ref_price=None) -> ManagedResult` | `ManagedResult` | 위와 같다 | 기본 `guard_sells=False` 면 `ref_price` 를 쓰지 않는다. |
| `OrderManager.cancel` | `(ord_no: str, intent: OrderIntent) -> ManagedResult` | `ManagedResult` | 위와 같다 | `own_orders` 에 넣지 않는다. |
| `OrderManager.sync` | `() -> list[Fill]` | 장부에 반영 시도한 **자기** 체결 목록 | `poll_fills` 예외는 삼킨다. 장부 journal·주문로그 `OSError`, 장부 `AssertionError` 는 샌다 | 반환 목록에는 `unmatched_fills` 로 빠진 것도 포함된다(`oms.py:385` 에서 넣은 뒤 `386-392` 에서 실패). |
| `OrderManager.reconcile` | `() -> ReconcileReport` | 보고서 | `broker.holdings()` 예외를 그대로 올린다 | 주문을 절대 내지 않는다. |
| 속성 `own_orders` | `set[str]` | — | — | 정규화된 주문번호. |
| 속성 `foreign_fills` | `list[Fill]` | — | — | 남의 체결. 무한히 쌓인다(비우지 않는다). |
| 속성 `unmatched_fills` | `list[Fill]` | — | — | 장부가 `ValueError` 로 거부한 체결. |

비공개: `_is_unknown`, `_status_of`, `OrderManager._dry_run`, `_holdings_reason`, `_held_for_exit`, `_pending_sell_qty`, `_fill_row`, `_log_failure`, `_blocked`, `_errored`, `_finish`, `_log_row`.

## 3. 함수·클래스별 상세

### 3.1 `AlreadyRunning` (`oms.py:61-62`)

- 목적: 같은 잠금 파일을 다른 열린 파일 기술이 이미 잡고 있음을 알린다.
- `RuntimeError` 하위라 일반 `except Exception` 에 잡힌다. 데몬 재시작 루프가 이것을 실패로 세면 두 번째 인스턴스가 계속 죽고 다시 뜨는 루프가 된다(guide 가 경고하는 부분). 코드 측 방어는 없고 호출부 규약이다.

### 3.2 `InstanceLock` (`oms.py:65-116`)

#### `__init__` (`oms.py:74-76`)
- 입력: 경로. `Path` 로 바꿔 두고 `_fd=None`. I/O 없음.

#### `acquire` (`oms.py:78-95`)
- 목적: `flock(LOCK_EX|LOCK_NB)` 로 배타 잠금을 잡고 파일에 pid 를 적는다.
- 알고리즘:
  1. 이미 fd 를 들고 있으면 `self` 반환(`oms.py:79-80`) — 같은 객체로 재진입은 무동작이다.
  2. 부모 디렉터리 생성(`oms.py:81`).
  3. `os.open(path, O_RDWR|O_CREAT, 0o644)`(`oms.py:82`). 파일을 **비우지 않고** 연다 — 실행 중인 쪽의 pid 를 보존하기 위해서다.
  4. `fcntl.flock(fd, LOCK_EX|LOCK_NB)`(`oms.py:84`). `BlockingIOError` 면 fd 를 닫고 `AlreadyRunning` 을 `from None` 으로 올린다(`oms.py:85-87`). 그 밖의 예외(`KeyboardInterrupt` 포함 `BaseException`)도 fd 를 닫고 다시 올린다(`oms.py:88-90`).
  5. 잠금을 잡은 뒤에만 `ftruncate(fd, 0)` → `write(pid)`(`oms.py:92-93`).
  6. `_fd` 저장 후 `self` 반환(`oms.py:94-95`).
- 엣지 케이스:
  - **같은 프로세스·다른 객체**: flock 은 열린 파일 기술 단위라 두 번째 객체는 `AlreadyRunning` 이다(docstring `oms.py:68-70`, 테스트 `test_oms.py:301`).
  - **프로세스 사망**: 커널이 잠금을 풀어 낡은 파일이 재기동을 막지 않는다.
  - **NFS 등 원격 파일시스템**: flock 의미가 보장되지 않는다(코드 측 검사 없음). 소비 데몬이 로컬 디스크에 둔다는 전제다.
  - **`ftruncate`/`write` 실패**(디스크 가득 등): `oms.py:92-93` 은 try 밖이라 `OSError` 가 새고, fd 는 닫히지 않은 채 잠금을 계속 쥔다. `_fd` 는 `None` 이라 `release()` 가 풀 수 없다(소견 6).
  - fd 상속: `os.open` 은 PEP 446 에 따라 기본 non-inheritable 이라 `subprocess` 자식에게 잠금이 새지 않는다.
- 부수효과: 파일 생성, 잠금 획득, pid 기록.

#### `release` (`oms.py:97-105`)
- `_fd` 가 없으면 반환. 있으면 먼저 `_fd=None` 으로 바꾼 뒤(`oms.py:101`) `LOCK_UN` → `finally: os.close`(`oms.py:102-105`). 상태를 먼저 비우므로 `LOCK_UN` 이 실패해도 두 번째 `release` 는 무동작이다. 파일은 지우지 않는다.

#### `__enter__`/`__exit__` (`oms.py:107-116`)
- `acquire()` / `release()` 위임. 예외 전파를 막지 않는다.

### 3.3 `ReconcileReport` (`oms.py:119-129`)
- 불변 dataclass. `ok` 는 세 dict 가 모두 비었는지(`oms.py:129`). dict 자체는 가변이라 frozen 이어도 내용은 바꿀 수 있다(보고용이라 무해).

### 3.4 `ManagedResult` (`oms.py:132-137`)
- 브로커 원결과 + 매니저 판정 상태. 상태는 `_finish` 가 정한다.

### 3.5 `_is_unknown(result)` (`oms.py:140-152`)
- 목적: "실제 제출을 시도했는데 rc 가 없다" 를 식별한다.
- 조건: `not blocked and not dry_run and submitted and return_code is None`.
- 근거: `KiwoomBroker` 는 예외를 던지지 않고 타임아웃·파싱 실패를 `submitted=True, return_code=None` 으로 돌려준다(`kiwoom_broker.py:226-234`, `271-278`). 이 모양을 거부로 읽으면 "안 나갔다"로 오인해 재시도·한도 미차감 사고가 난다.
- 엣지: `PaperBroker.cancel` 실패는 `submitted=False, return_code=-1`(`paper.py:122-128`)이라 UNKNOWN 이 아니라 REJECTED 다.

### 3.6 `_status_of(result)` (`oms.py:155-162`)
- 우선순위: `blocked` → BLOCKED, `_is_unknown` → UNKNOWN, `result.ok` → SUBMITTED, 나머지 → REJECTED.
- `result.ok`(`orders.py:156-162`)는 dry-run 이면 무조건 `True` 라 dry-run 통과는 SUBMITTED 로 기록된다(주문 로그 행의 `dry_run: true` 로 구분).

### 3.7 `OrderManager.__init__` (`oms.py:197-234`)
- 입력을 그대로 필드에 둔다. `order_log` 만 `Path` 변환(`oms.py:217`), `loss_eps` 는 `float` 변환(`oms.py:222`).
- 상태 필드: `own_orders: set[str]`(`oms.py:224`), `foreign_fills`(`oms.py:226`), `unmatched_fills`(`oms.py:230`), `_open_realized: dict[str, float]`(`oms.py:234`).
- `clock` 과 `guard._clock` 이 같은 시계인지 검사하지 않는다 — docstring(`oms.py:176-177`)의 규약일 뿐이다.

### 3.8 `_dry_run` property (`oms.py:236-238`)
- `getattr(broker, "dry_run", False)`. `Broker` 프로토콜에 `dry_run` 이 없어서(`broker.py`) 덕타이핑으로 읽는다. `PaperBroker` 에는 속성이 없으므로 `False`. 차단 결과(`_blocked`)의 `dry_run` 표기에만 쓴다(`oms.py:473`).

### 3.9 `OrderManager.buy` (`oms.py:242-271`)
- 목적: 신규 진입. 킬 → 가드 → (옵션) 주문 직전 잔고 → 제출.
- 입력: `code`(정규화하지 않는다), `qty`, `price`, `ref_price`(키워드 필수).
- 출력: `ManagedResult`.
- 알고리즘:
  1. `OrderIntent(side="buy", ...)` 생성(`oms.py:249`). 거래소는 기본 `"KRX"`.
  2. `kill` 이 있으면 `kill.check(clock().date())`(`oms.py:250-253`). 사유가 있으면 `blocked_reason="kill:<사유>"` 로 BLOCKED. `check` 는 `observe(on)` 로 날짜 리셋까지 한다(`killswitch.py:149-152`).
  3. `guard.reason(intent, ref_price)`(`oms.py:254-256`) — 정적 판정 + 일일 횟수(`guards.py:256-261`). 사유 문자열을 그대로 `blocked_reason` 에 넣는다(로그 추적용으로 글자 불변).
  4. `preorder_holdings_check` 면 `_holdings_reason`(`oms.py:257-260`).
  5. `count_rejected` 면 POST 전에 `guard.record_order(code)`(`oms.py:261-262`).
  6. `broker.submit(intent)` **한 번**(`oms.py:263-264`).
  7. 예외면: `count_rejected` 가 아니면 횟수를 센 뒤(`oms.py:266-267`), `_errored` 결과로 `UNKNOWN` 강제, `track=True`(`oms.py:268`).
  8. 정상 반환이면: `count_rejected` 가 아니고 `result.ok or _is_unknown(result)` 일 때 센다(`oms.py:269-270`).
  9. `_finish(result, track=True)`(`oms.py:271`).
- 엣지 케이스:
  - **네트워크 타임아웃**: `KiwoomBroker` 는 예외를 결과로 감싸 `return_code=None` 이므로 8단계에서 UNKNOWN 으로 세고(`test_oms.py:523`), 재시도하지 않는다.
  - **브로커 거부(rc≠0)**: REJECTED, 기본 규약에선 세지 않는다(`test_oms.py:141`).
  - **`InvalidOrderBody`**: `KiwoomBroker.submit` 은 POST 전에 바디 검사(`kiwoom_broker.py:191-192`) 예외를 올린다. 7단계의 범용 `except` 가 받아 UNKNOWN·횟수 차감으로 처리한다 — 확실히 안 나간 주문이 "나갔는지 모름"이 된다(소견 5).
  - **잠금 경쟁**: 매니저에 잠금이 없다. 두 스레드가 동시에 `buy` 를 부르면 `guard.count_*` 갱신과 판정 사이 경쟁으로 일일 한도를 1건 넘길 수 있다(소견 1 의 일부).
  - **재시작**: 가드 카운터·킬 상태는 메모리에만 있다. 재시작하면 일일 한도가 0 부터 다시 센다(모듈 docstring `oms.py:25-27`).
- 부수효과: 가드 카운터, 브로커 제출, `own_orders`, 주문 로그 한 줄.

### 3.10 `_holdings_reason` (`oms.py:273-279`)
- `broker.holdings().keys()` 를 목록으로 받아 `guard.holdings_reason` 으로 판정한다. 조회 예외는 `"주문 직전 잔고조회 실패 → fail-closed 로 주문 거부: {e}"` 사유를 돌려 BLOCKED(fail-closed). `KiwoomBroker.holdings` 는 내부에서 1회 재시도한다(`kiwoom_broker.py:290-295`).
- 부수효과: `guard.dynamic_buy_block` 에 보유를 병합한다(`guards.py:268-269`). 이 집합은 줄지 않는다(`guards.py` 리뷰 소견 참고).

### 3.11 `OrderManager.sell` (`oms.py:281-326`)
- 목적: 청산. 기본값에선 킬·가드·횟수와 무관하다.
- 알고리즘:
  1. `OrderIntent(side="sell")`(`oms.py:299`).
  2. `guard_sells` 일 때만 `guard.reason`(`oms.py:300-303`) — 이 경로는 횟수 상한도 포함한다.
  3. `del ref_price`(`oms.py:304`) — 이후 판정에 쓰지 않음을 코드로 못 박는다.
  4. `qty < 1` → BLOCKED `"청산 수량이 1주 미만: {qty}"`(`oms.py:305-306`).
  5. `held = _held_for_exit(code)`(`oms.py:307`). `None` 이 아니면 `available = held - _pending_sell_qty(code)` 와 비교해 초과면 BLOCKED `"청산 수량이 보유 초과: {qty} > {available}"`(`oms.py:308-313`).
  6. `price <= 0` → BLOCKED `"지정가가 0 이하: {price}"`(`oms.py:314-315`).
  7. `guard_sells and count_rejected` 면 POST 전 계수(`oms.py:316-317`).
  8. `broker.submit` 한 번(`oms.py:318-319`). 예외면 `guard_sells and not count_rejected` 일 때만 계수, UNKNOWN(`oms.py:320-323`).
  9. 정상이면 `guard_sells and not count_rejected and (ok or unknown)` 일 때 계수(`oms.py:324-325`). `_finish(track=True)`(`oms.py:326`).
- 엣지 케이스:
  - **킬이 걸린 날**: `self.kill` 을 참조하지 않는다 — 청산은 그대로 나간다.
  - **잔고 조회 실패**: `_held_for_exit` 가 `None` → 보유·예약 검사 둘 다 건너뛴다. 초과 매도는 증권사가 거부한다는 전제(`oms.py:425`).
  - **미체결 조회 실패**: 예약 0 으로 계산(`oms.py:445-447`) — 같은 포지션을 두 번 청산 주문할 수 있다. 의도된 선택(청산 경로가 죽지 않게)이다.
  - **공유 계좌의 남의 매도 잔량**: `_pending_sell_qty` 는 계좌 전체 미체결을 본다. 장부 보유(내 것)에서 남의 매도 잔량까지 빼면 내 청산이 막힌다(소견 2).
  - **부분 체결**: 장부는 `sync` 로 반영된 체결만 안다. 매수 3주 중 2주만 체결·동기화된 상태에서 `sell(3)` 은 `held=2` 라 막힌다(정상).
  - **재시작 직후**: 장부가 비어 있으면 브로커 보유(계좌 전체)를 한도로 쓴다. 공유 계좌에서 다른 데몬의 주식까지 청산 한도에 잡힌다(docstring `oms.py:290-294` 가 인정한 설계).
  - **코드 형식**: `guard_sells=False` 면 코드 형식 검사가 없다. `"A005930"` 처럼 접두가 붙으면 장부·브로커 보유(정규화 키)에서 못 찾아 `held=0` → BLOCKED 로 안전하게 실패한다.
- 부수효과: 브로커 조회 최대 2회(holdings 는 장부에 없을 때만, open_orders 는 held 가 정해졌을 때), 제출, 로그.

### 3.12 `OrderManager.cancel` (`oms.py:328-345`)
- 브로커 `cancel` 한 번. 예외면 UNKNOWN(`oms.py:333-336`). 결과가 `blocked` → BLOCKED, `_is_unknown` → UNKNOWN, `ok` → CANCELED, 나머지 → REJECTED(`oms.py:337-344`). `track` 을 주지 않아 `own_orders` 에 넣지 않는다(`oms.py:495` 주석: 남의 주문을 취소한 기록이 그 주문을 내 것으로 만들면 안 된다).
- 엣지 케이스:
  - **취소 경쟁(cancel race)**: 취소 직전에 전량 체결되면 키움은 rc≠0 으로 거부(→ REJECTED)할 것으로 보이나 실서버 미확인이다. 체결은 `sync` 로 들어온다. `PaperBroker` 는 이미 체결돼 큐에 없으면 `rc=-1`(`paper.py:122-128`) → REJECTED.
  - **dry-run**: `OrderResult.ok` 가 `True` 라 CANCELED 로 기록된다(아무 일도 안 일어났지만). 행의 `dry_run: true` 로만 구분된다.
  - **부분 체결 뒤 취소 수량**: `intent.qty` 를 그대로 보낸다(`kiwoom_broker.py:28-30`) — `kiwoom_broker.py` 리뷰 참고.

### 3.13 `OrderManager.sync` (`oms.py:349-405`)
- 목적: 새 체결을 장부에 반영하고 청산 손익을 킬스위치에 기록한다.
- 알고리즘:
  1. `broker.poll_fills()`(`oms.py:368-369`). 예외면 `{"event": "poll_fills_failed", ...}` 로그 후 `[]`(`oms.py:370-378`).
  2. 필터(`oms.py:379-385`): `own_orders_only` 이고 `normalize_ord_no(fill.ord_no)` 가 `own_orders` 에 없으면 `foreign_fills` 에 넣고 `foreign_fill` 로그 행을 남긴 뒤 건너뛴다.
  3. 각 자기 체결마다(`oms.py:386-404`):
     1. `book.apply(fill)`. `ValueError` 면 `unmatched_fills` 에 쌓고 `unmatched_fill` 로그, 다음으로(`oms.py:387-392`).
     2. 매수면 끝(`oms.py:393-394`).
     3. 매도면 `cum = _open_realized[code] + realized`, `on = fill.ts.date()`(`oms.py:395-396`).
     4. 장부에 포지션이 남아 있으면(분할 중간 조각) `_open_realized` 갱신, `kill.record_realized(realized, on=on)`(`oms.py:397-400`).
     5. 포지션이 닫혔으면 `_open_realized` 제거, `kill.record_trade(realized, on=on, is_loss=cum < -loss_eps)`(`oms.py:401-404`) — 승패는 합계, 손익은 마지막 조각만 더한다(이중 합산 방지).
  4. 자기 체결 목록 반환(`oms.py:405`). `unmatched` 로 빠진 것도 이 목록에 남아 있다.
- 엣지 케이스:
  - **중복 체결**: 매니저는 중복 제거를 하지 않는다. `KiwoomBroker` 는 누적 차분(`kiwoom_broker.py:428-448`)으로, `PaperBroker` 는 버퍼 비우기(`paper.py:148-152`)로 한 번만 낸다는 브로커 측 계약에 기댄다. 같은 매수 체결이 두 번 오면 장부 수량이 두 배가 되고, 매도 중복은 두 번째가 `ValueError` → `unmatched_fills` 다.
  - **부분 체결**: 매수 부분 체결은 평단 가중평균으로 누적된다. 매도 부분 체결은 4단계로 `record_realized` 만 한다.
  - **알 수 없는 주문번호**: `foreign_fills`(공유 계좌 보호). 주문번호 없이 UNKNOWN 이 된 주문의 체결도 여기로 빠진다(`oms.py:28-30`).
  - **장부 밖 보유 청산**: 브로커 보유로 낸 매도의 체결은 `PositionBook._apply_sell` 이 `ValueError`(`book.py:108-111`) → `unmatched_fills`. 킬스위치는 그 손익을 모른다.
  - **journal 쓰기 실패**: `book.apply` 는 메모리 반영 **뒤에** journal 을 쓴다(`book.py:78-80`). `OSError` 는 `except ValueError`(`oms.py:389`)에 안 잡혀 `sync` 밖으로 새고, 같은 `polled` 의 나머지 체결은 처리되지 않는다. 브로커는 이미 커서를 넘겼으므로(키움 `_cum_filled` 갱신 `kiwoom_broker.py:448`, 페이퍼 버퍼 비움 `paper.py:150-151`) 그 체결들은 다시 오지 않는다(소견 3).
  - **주문로그 쓰기 실패**: `foreign_fill`·`unmatched_fill` 로그(`oms.py:383`, `391`)가 `OSError` 를 내도 같은 결과다.
  - **동시 호출**: 잠금이 없다. 엔진 `feed` 가 이벤트마다 `sync` 를 부르고(`engine.py:119`), 가이드는 타이머 스레드로 `sync` 를 따로 돌리라고 한다(`engine.py:19-23`). 두 스레드가 겹치면 같은 누적 증분이 두 번 나갈 수 있다(소견 1).
  - **재시작**: `own_orders` 가 비어 재시작 전 주문의 체결은 전부 foreign 으로 빠진다. `KiwoomBroker.prime` 을 안 부르면 그날 누적 체결 전체가 "새 체결"로 와서 foreign 으로 쌓인다(장부 이중 반영은 막히지만 노이즈다).
  - **날짜**: 킬 기록 날짜는 `fill.ts.date()` 다. 키움 체결의 `ts` 는 조회 시각 `now_kst()`(`kiwoom_broker.py:389`, `445`)라 실제 체결 시각이 아니다. 자정 넘어 처음 조회되는 전날 체결은 다음 날로 기록된다(장중 데몬에선 사실상 무관).
- 부수효과: 장부(메모리+journal), 킬스위치, `foreign_fills`/`unmatched_fills`/`_open_realized`, 주문 로그.

### 3.14 `OrderManager.reconcile` (`oms.py:407-417`)
- 장부 `{code: qty}` 와 브로커 `{code: qty>0}` 을 비교해 `only_book`·`only_broker`·`qty_mismatch` 를 만든다. 주문·장부 수정 없음. `broker.holdings()` 예외는 그대로 올린다(보고 실패가 조용히 "ok" 가 되지 않으므로 맞는 선택이다).
- 공유 계좌에서 `only_broker` 에는 다른 데몬 보유가 항상 섞인다 — 해석은 사람 몫이다.

### 3.15 `_held_for_exit` (`oms.py:421-435`)
- 장부 포지션이 있으면 그 수량(`oms.py:427-429`). 없으면 `broker.holdings().get(code)`; 예외면 `holdings_failed` 로그 후 `None`(`oms.py:430-434`); 브로커에도 없으면 `0`(`oms.py:435`).
- 장부가 있으면 브로커를 보지 않는다 — 장부 밖 보유는 `reconcile` 의 `qty_mismatch` 로 드러난다.

### 3.16 `_pending_sell_qty` (`oms.py:437-447`)
- `broker.open_orders()` 중 `o.code == code and o.side == "sell"` 의 `remaining` 합. 예외면 `open_orders_failed` 로그 후 `0`.
- 주문번호로 거르지 않는다 — 공유 계좌에서 남의 매도도 더한다(소견 2).
- `KiwoomBroker.open_orders` 는 매수/매도 판별 실패 행을 버리고(`kiwoom_broker.py:335-339`), 잔량 필드가 없으면 `remaining=0`(`kiwoom_broker.py:346`)이라 실제보다 작게 나올 수 있다.

### 3.17 `_fill_row` (`oms.py:449-458`)
- 로그용 dict. `ts` 는 매니저 시계, `fill_ts` 는 체결 객체 시각.

### 3.18 `_log_failure` (`oms.py:460-468`)
- `{"ts", "event", "code", "error"}` 행.

### 3.19 `_blocked` (`oms.py:470-477`)
- `submitted=False, blocked=True`, `dry_run=self._dry_run`. `ord_no` 없음.

### 3.20 `_errored` (`oms.py:479-489`)
- `dry_run=False, submitted=True, return_code=None`, `return_msg="{Type}: {exc}"`. `dry_run=False` 로 두는 이유: `True` 면 `OrderResult.ok` 가 `True` 가 되어 실패가 통과로 읽힌다(`oms.py:481-482`, 테스트 `test_oms.py:465`). `ord_no` 가 없으므로 이 결과는 `own_orders` 에 절대 들어가지 않는다.

### 3.21 `_finish` (`oms.py:491-506`)
- 상태 결정(`status or _status_of(result)`) → `track` 이고 상태가 SUBMITTED/UNKNOWN 이며 `ord_no` 가 있으면 `own_orders.add(normalize_ord_no(ord_no))`(`oms.py:496-501`) → `result.to_record(ts=clock())` + `status` 행 기록(`oms.py:502-505`).
- `oms.py:503-504` 의 `return_msg` 추가는 `to_record` 가 이미 같은 조건으로 넣으므로(`orders.py:184`) 중복이다(값이 같아 무해).
- `own_orders` 추가가 로그 쓰기보다 먼저라, 로그가 실패해도 체결 귀속은 유지된다. 하지만 호출부는 `ManagedResult` 를 받지 못한다(소견 4).
- rc=0 인데 `ord_no` 가 없는 응답은 SUBMITTED 이지만 `own_orders` 에 안 들어가고 경고도 없다(소견 7).

### 3.22 `_log_row` (`oms.py:508-514`)
- 매 행마다 디렉터리 생성 → append 오픈 → `json.dumps(ensure_ascii=False)` → `flush`. `fsync` 는 하지 않는다(장부 journal 은 `fsync` 한다, `book.py:188`). 예외 처리 없음.
- 직렬화: `to_record` 값은 전부 JSON 기본형이다. `_fill_row` 의 `fill_ts` 는 `isoformat()` 문자열.

## 4. 데이터 흐름 명세

### 4.1 신호 → 가드 → 제출

```
Strategy.on_event(ev, ctx)
  └─ ctx.oms.buy(code, qty, price, ref_price=…)          oms.py:242
       ├─ OrderIntent(side="buy", code, qty, price, exchange="KRX")   oms.py:249
       ├─ kill.check(clock().date())  → "kill:<사유>" BLOCKED          oms.py:250-253
       ├─ guard.reason(intent, ref_price)                              oms.py:254-256
       │    ├─ _static_reason: 코드형식→블록리스트→동적매수차단→화이트리스트→수량→가격밴드  guards.py:97-135
       │    └─ count_reason: 총량→종목당                                guards.py:229-232
       ├─ [preorder_holdings_check] broker.holdings() → guard.holdings_reason   oms.py:257-260
       ├─ [count_rejected] guard.record_order(code)                     oms.py:261-262
       ├─ broker.submit(intent)  (1회, 재시도 없음)                       oms.py:264
       │    └─ KiwoomBroker: intent.body() → validate_order_body → api.order.buy_order(**body)
       ├─ 계수 규칙 적용                                                  oms.py:266-270
       └─ _finish → own_orders, order_log                               oms.py:491-506
```

`sell` 은 킬·가드를 건너뛰고(기본) 수량·가용 보유·가격만 본다(`oms.py:305-315`).

### 4.2 매니저 상태 판정 표

`OrderManager` 는 **주문별 상태 저장소가 없다**. 아래는 호출 한 번이 돌려주는 `ManagedResult.status` 의 판정 표다. 제출 이후 생애주기(부분 체결·전량 체결)는 `own_orders` 소속 + `sync` 의 체결 반영으로만 암묵적으로 표현되고, `OrderStatus.PARTIAL`/`FILLED`(`events.py:22-23`)는 이 모듈에서 한 번도 쓰지 않는다.

| 상태(호출 전) | 이벤트 | 다음 상태 | 근거 |
|---|---|---|---|
| (없음) | `buy`: 킬 사유 있음 | BLOCKED | `oms.py:250-253` |
| (없음) | `buy`/`sell(guard_sells)`: 가드 사유 있음 | BLOCKED | `oms.py:254-256`, `300-303` |
| (없음) | `buy`: 주문 직전 잔고 차단 또는 조회 실패 | BLOCKED | `oms.py:257-260`, `278` |
| (없음) | `sell`: qty<1 / 가용 초과 / 가격≤0 | BLOCKED | `oms.py:305-315` |
| (없음) | 브로커 `submit` 예외 | UNKNOWN(번호 없음 → 미추적) | `oms.py:265-268`, `320-323` |
| (없음) | 브로커 결과 `blocked=True`(페이퍼 보유 부족) | BLOCKED | `oms.py:156-157` |
| (없음) | 결과 `submitted and rc is None and not dry_run` | UNKNOWN(번호 있으면 `own_orders`) | `oms.py:158-159`, `496-501` |
| (없음) | 결과 `dry_run` 또는 `rc==0` | SUBMITTED(번호 있으면 `own_orders`) | `oms.py:160-161` |
| (없음) | 그 밖(rc≠0, 페이퍼 cancel 실패) | REJECTED | `oms.py:162` |
| SUBMITTED/UNKNOWN(`own_orders` 소속) | `sync`: 자기 체결 도착 | 장부 반영(상태 객체 갱신 없음) | `oms.py:386-404` |
| SUBMITTED/UNKNOWN | `cancel`: 예외 | UNKNOWN | `oms.py:335-336` |
| SUBMITTED/UNKNOWN | `cancel`: `blocked` / unknown / ok / 그 밖 | BLOCKED / UNKNOWN / CANCELED / REJECTED | `oms.py:337-344` |
| `own_orders` 비소속 | `sync`: 체결 도착 | `foreign_fills` | `oms.py:381-384` |
| 소속 | `sync`: 장부 `ValueError` | `unmatched_fills` | `oms.py:389-392` |

`own_orders` 에서 번호를 빼는 코드는 없다 — 취소·전량 체결 뒤에도 남는다(무해하지만 단조 증가).

### 4.3 브로커 요청 바디(코드 그대로)

- 매수/매도(`orders.py:117-125`): `{"dmst_stex_tp": "KRX", "stk_cd": code, "ord_qty": str(qty), "ord_uv": str(price), "trde_tp": "0"}` → `kt10000`/`kt10001`.
- 취소(`orders.py:60-65`): `{"dmst_stex_tp", "orig_ord_no", "stk_cd", "cncl_qty": str(intent.qty)}` → `kt10003`.
- 조회: `kt00018` `qry_tp="1", dmst_stex_tp="KRX"`(`kiwoom_broker.py:302-304`), `ka10075` `all_stk_tp="0", trde_tp="0", stex_tp="0"`(`kiwoom_broker.py:323-325`), `ka10076` `_FILLED_QUERY_BODY`(`kiwoom_broker.py:107-113`).

### 4.4 응답 파싱 → 체결 → 장부

```
oms.sync()
  └─ broker.poll_fills()                               oms.py:369
       KiwoomBroker: fills_verified=False → []          kiwoom_broker.py:387-388
                     True → ka10076 → _diff_fills(누적 차분) → [Fill]
       PaperBroker:  _fills_buffer 비우기               paper.py:148-152
  ├─ own_orders 필터 → foreign_fills                     oms.py:380-385
  └─ for fill:
       book.apply(fill) → realized                      book.py:76-81
         ├─ buy: 평단 가중평균(Decimal)                  book.py:90-103
         └─ sell: 비용 차감 실현손익, 원장 한 행           book.py:105-153
       sell 이면 _open_realized 누적 → kill.record_realized | record_trade(is_loss=cum<-eps)
```

### 4.5 텍스트 시퀀스 다이어그램(실매매 한 사이클)

```
Strategy        OrderManager        OrderGuard     KiwoomBroker            kiwoom_client       KillSwitch   PositionBook
   |  buy() ------->|                    |               |                        |                  |             |
   |                |-- check(date) -------------------------------------------------------------->|             |
   |                |<------------------------------------------------------------- None ----------|             |
   |                |-- reason() ------->|               |                        |                  |             |
   |                |<---- None ---------|               |                        |                  |             |
   |                |-- submit(intent) ----------------->|                        |                  |             |
   |                |                    |               |-- validate_order_body  |                  |             |
   |                |                    |               |-- buy_order(**body) -->| (1회)            |             |
   |                |                    |               |<-- {return_code, ord_no} 또는 예외        |             |
   |                |<--- OrderResult(rc / None) --------|                        |                  |             |
   |                |-- record_order() ->|  (ok 또는 unknown)                      |                  |             |
   |                |-- own_orders.add, order_log         |                        |                  |             |
   |<-- ManagedResult                    |               |                        |                  |             |
 (타이머/feed)
   |  sync() ------>|-- poll_fills() ------------------->|-- filled_orders(…) -->| (조회, 실패 시 1회 재시도)
   |                |<-- [Fill] (누적 차분) -------------|                        |                  |             |
   |                |-- 소유 필터                          |                        |                  |             |
   |                |-- apply(fill) --------------------------------------------------------------------------------->|
   |                |-- record_realized / record_trade --------------------------------------------->|             |
```

## 5. 상태·동시성·I/O

- **잠금**: `InstanceLock` 은 프로세스 간 이중 기동만 막는다. `OrderManager` 내부에는 `threading.Lock` 이 없다(`grep -n "Lock\|thread"` 결과 `InstanceLock` 외 없음). `buy`/`sell`/`sync` 를 여러 스레드에서 부르면 `guard.count_*`, `own_orders`, `_open_realized`, 장부, 브로커 `_cum_filled` 가 보호되지 않는다.
- **스레드·타이머**: 모듈이 만들지 않는다. 타이머 `sync` 배선은 소비 레포 몫이다(`engine.py:22-23`, guide 117-118).
- **파일**: 잠금 파일(pid), 주문 로그 JSONL(append·flush, fsync 없음, `oms.py:512-514`), 장부 journal(`book.py`, fsync).
- **네트워크**: 이 모듈은 직접 하지 않는다. 브로커 호출의 타임아웃은 `kiwoom_client` 몫이다 — 코어는 타임아웃 값을 넘기지 않는다.
- **멱등성**: 제출은 멱등이 아니다(재시도 금지가 그 결과). `sync` 는 브로커가 at-most-once 로 체결을 내는 데 기댄다. `reconcile` 은 읽기 전용이라 멱등. `InstanceLock.acquire/release` 는 같은 객체에서 멱등.
- **재시작 복구**: 장부는 `PositionBook.load` 로 복원되지만 매니저는 이를 직접 하지 않는다. `own_orders`·`_open_realized`·가드 카운터·킬 상태는 복원되지 않는다(`oms.py:25-27`).

## 6. 불변 조건과 계약

| 안전 규칙 | 코드 위치 | 비고 |
|---|---|---|
| 주문 제출은 재시도하지 않는다 | `oms.py:263-268`(매수), `318-323`(매도), `333-336`(취소) — `submit`/`cancel` 각 1회, 예외는 `_errored` 로 감싸 UNKNOWN | 재시도 루프가 없다. UNKNOWN 은 미체결·잔고로 사람이 확인. |
| UNKNOWN 매수는 일일 한도에 센다 | `oms.py:266-267`, `269-270` | 테스트 `test_oms.py:395`, `523`. |
| 거부(rc≠0)·차단은 세지 않는다(기본) | `oms.py:269` 조건 | `count_rejected=True` 면 POST 전 계수(`oms.py:261-262`). |
| 킬스위치는 청산을 막지 않는다 | `sell` 본문(`oms.py:281-326`)에 `self.kill` 참조 없음. 킬은 `buy` 에만(`oms.py:250-253`) | 테스트 `test_oms.py:73`. |
| 청산은 가드·블록리스트·횟수로 막지 않는다(기본) | `guard_sells=False` 기본(`oms.py:208`), `oms.py:300` 분기 | 옵션으로만 연다. |
| 청산이 막는 것은 셋뿐 | `oms.py:305-315` | 가용 보유 계산은 소견 2 참고. |
| 조회 실패가 청산을 막지 않는다 | `_held_for_exit` → `None`(`oms.py:432-434`), `_pending_sell_qty` → 0(`oms.py:445-447`) | |
| `reconcile` 은 주문을 내지 않는다 | `oms.py:407-417` — `holdings()` 읽기만 | |
| 공유 계좌: 내 주문 체결만 반영 | `oms.py:381-384`, `own_orders` 등록 `496-501` | 정규화 `normalize_ord_no`. |
| 취소는 주문을 "내 것"으로 만들지 않는다 | `cancel` 이 `track` 없이 `_finish`(`oms.py:345`), 주석 `495` | |
| 예외 결과는 dry-run 이어도 통과로 읽히지 않는다 | `_errored` 의 `dry_run=False`(`oms.py:483-486`) | |
| `fills_verified=False` 기본 | 이 파일 밖(`kiwoom_broker.py:162`). `sync` 는 `[]` 를 받아도 정상 동작 | |
| 토큰 revoke 금지 | 이 파일은 토큰을 다루지 않는다 | |

## 7. 리뷰 소견

1. **[High] `sync()`·주문 메서드에 스레드 잠금이 없어, 문서가 권하는 타이머 배선에서 같은 체결이 두 번 반영될 수 있다** — `oms.py:349-405`, `kiwoom_broker.py:425-448`, `engine.py:119`.
   - 문제: `engine.py:19-23` 과 guide(117-118행)는 `fills_verified=True` 일 때 "체결 동기화는 타이머(예: 2초마다 `oms.sync()`)로 따로" 돌리라고 한다. 그런데 `EngineCore.feed` 는 이벤트마다 `self.oms.sync()` 를 **무조건** 부른다(`engine.py:119`). 웹소켓 스레드의 `feed` 와 타이머 스레드의 `sync` 가 겹치면 두 `poll_fills` 가 같은 누적 응답을 받고, `_diff_fills` 가 `prev_qty = self._cum_filled.get(key, 0)`(`kiwoom_broker.py:429`)를 읽은 뒤 `self._cum_filled[key] = …`(`kiwoom_broker.py:448`)를 쓰기 전에 다른 스레드가 같은 키를 읽으면 양쪽 모두 `delta>0` 체결을 낸다. 두 체결 모두 `own_orders` 소속이라 `book.apply` 가 두 번 돈다 — 매수면 장부 수량이 두 배가 되고, 이후 실제 수량 청산 뒤에도 유령 포지션이 남는다. 창은 순수 파이썬 구간(GIL 전환 간격)이라 좁지만, 결과는 실매매 장부 오염이다. `guard.count_*`(`guards.py:236-238`)와 `own_orders` 도 같은 이유로 보호되지 않는다.
   - 제안: `OrderManager` 에 `threading.Lock`(재진입 불필요)을 두고 `buy`/`sell`/`cancel`/`sync`/`reconcile` 본문을 감싼다. 또는 단일 스레드 계약을 docstring 에 명시하고 `EngineCore` 에 `sync_on_feed` 스위치(기본 `True`, 동작 불변)를 둬서 타이머 배선 때 `feed` 쪽 `sync` 를 끌 수 있게 한다(`engine.py.md` 소견 1). 제출 재시도와는 무관한 수정이다.

2. **[High] 공유 계좌에서 남의 매도 잔량이 내 청산 가용 보유를 깎아 청산이 막힌다** — `oms.py:307-313`, `oms.py:437-447`.
   - 문제: `held` 는 장부가 있으면 **이 매니저의** 보유(`oms.py:427-429`)인데, `_pending_sell_qty` 는 계좌 전체 미체결에서 코드·방향만 맞으면 더한다(`oms.py:440-444`). scalp-it·daytrade-it 이 같은 계좌로 005930 을 각각 5주·10주 들고 있고 daytrade-it 이 10주 매도를 걸어 둔 상태에서 scalp-it 이 `sell("005930", 5, …)` 을 부르면 `available = 5 - 10 = -5` → `"청산 수량이 보유 초과: 5 > -5"` BLOCKED 다. 킬이 걸린 날에도 청산은 나가야 한다는 원칙(`oms.py:8-11`)과 정면으로 어긋난다. 테스트 `test_oms.py:347` 은 단일 주체만 본다.
   - 제안: `held` 의 출처에 맞춰 예약을 고른다 — 장부에서 온 보유면 `own_orders_only` 일 때 `normalize_ord_no(o.ord_no) in self.own_orders` 인 매도만 빼고, 브로커 보유(계좌 전체)에서 온 경우에만 전 계좌 매도 잔량을 뺀다. 기존 단일 주체 동작은 그대로다.

3. **[Medium] 장부 journal·주문로그 `OSError` 가 `sync` 중간에 새면 남은 체결이 영구 유실된다** — `oms.py:386-392`, `oms.py:383`, `oms.py:508-514`, `book.py:76-81`.
   - 문제: `sync` 는 `ValueError` 만 잡는다(`oms.py:389`). 디스크 가득·권한 오류로 `book._write_journal`(`book.py:184-188`)이나 `_log_row`(`oms.py:511-514`)가 `OSError` 를 내면 예외가 `sync` 밖으로 나간다. 이때 장부는 메모리에 이미 반영됐고(`book.py:78`), 브로커는 커서를 넘긴 상태(키움 `kiwoom_broker.py:448`, 페이퍼 `paper.py:150-151`)라 같은 `polled` 의 남은 체결은 다시 오지 않는다. docstring(`oms.py:359-361`)이 막으려던 바로 그 실패다. `EngineCore.feed` 도 예외로 끝나 `strategy.on_event` 가 불리지 않는다(`engine.py:119-120`).
   - 제안: 체결 루프 안에서 `OSError` 를 체결 단위로 잡아 `journal_failed_fills` 같은 목록에 쌓고 `logging` 으로 경고한 뒤 다음 체결로 간다. `_log_row` 는 `try/except OSError` 로 감싸 `logging.warning` 으로 떨어뜨린다.

4. **[Medium] 제출이 끝난 뒤 주문로그 쓰기가 실패하면 호출부는 결과(`ord_no`) 대신 예외를 받는다** — `oms.py:264`, `oms.py:271`, `oms.py:505`, `oms.py:508-514`.
   - 문제: `broker.submit` 이 rc=0·`ord_no` 로 성공한 뒤 `_finish` → `_log_row` 가 `OSError` 를 내면 `buy()` 가 예외로 끝난다. `own_orders` 등록(`oms.py:501`)과 계수(`oms.py:270`)는 이미 됐지만 호출부는 `ManagedResult` 를 못 받는다. 예외를 "주문 실패"로 읽는 소비 코드는 실제로 나간 주문을 모른 채 다음 판단을 한다.
   - 제안: 소견 3 과 같이 `_log_row` 의 I/O 실패를 삼키고 `logging` 으로 남긴다. 주문 경로의 반환값은 로그 성공과 독립이어야 한다.

5. **[Low] `InvalidOrderBody`(확실히 안 나간 주문)가 UNKNOWN 으로 분류되고 매수 한도를 소모한다** — `oms.py:263-268`, `kiwoom_broker.py:191-192`.
   - 문제: `KiwoomBroker.submit` 은 POST 전에 `validate_order_body` 로 `InvalidOrderBody` 를 올린다. 매니저의 범용 `except Exception` 이 이를 `_errored` → UNKNOWN 으로 만들고(`oms.py:268`) 기본 규약에선 `record_order` 까지 한다(`oms.py:266-267`). 상태 의미("나갔는지 모른다 — 미체결·잔고 확인")와 어긋나 사람이 불필요한 대사를 하게 되고, 서브클래스가 바디를 잘못 만들면 한도가 헛되이 닳는다.
   - 제안: `except InvalidOrderBody` 를 범용 `except` 앞에 두어 `_blocked(intent, f"invalid_body: {e}")` 로 BLOCKED 처리하고 세지 않는다. 다른 `ValueError` 는 지금처럼 UNKNOWN.

6. **[Low] `InstanceLock.acquire` 에서 pid 쓰기 실패 시 fd 가 새고 잠금이 풀리지 않는다** — `oms.py:92-94`.
   - 문제: `os.ftruncate`/`os.write` 가 `OSError`(예: `ENOSPC`)를 내면 잠금을 쥔 fd 가 닫히지 않은 채 예외가 나가고 `_fd` 는 `None` 이다. 같은 프로세스에서 다시 `acquire` 하면 `AlreadyRunning`, `release` 는 무동작이다.
   - 제안: `oms.py:92-93` 을 `try/except BaseException: os.close(fd); raise` 로 감싼다. pid 는 참고값이므로 쓰기 실패를 무시하고 잠금만 유지하는 선택도 가능하다.

7. **[Low] rc=0 인데 `ord_no` 가 없는 제출은 SUBMITTED 이지만 체결 귀속이 안 되고 경고도 없다** — `oms.py:496-501`, `kiwoom_broker.py:267`.
   - 문제: 응답에 `ord_no` 가 비면 `own_orders` 에 넣을 번호가 없어 그 주문의 체결은 `foreign_fills` 로 빠진다. UNKNOWN 무번호 경우는 docstring(`oms.py:28-30`)이 다루지만, SUBMITTED 무번호는 언급도 로그 이벤트도 없다.
   - 제안: `_finish` 에서 SUBMITTED·UNKNOWN 이고 `not result.ord_no and not result.dry_run` 이면 `{"event": "untracked_order"}` 행을 남긴다.

8. **[Info] `OrderStatus.PARTIAL`·`FILLED` 는 정의만 있고 쓰이지 않는다** — `events.py:22-23`, `oms.py:155-162`.
   - 매니저는 주문별 상태를 들고 있지 않다. 전략이 "내 주문이 다 찼나"를 알려면 장부·`open_orders` 를 직접 봐야 한다. 상태 기계를 기대하고 `PARTIAL` 을 기다리는 소비 코드는 영원히 못 받는다. docstring 에 명시하거나 주문별 상태 표를 후속 과제로 둔다.

9. **[Info] dry-run 취소가 CANCELED 로 기록된다** — `oms.py:341-342`, `orders.py:160-161`. 리허설 로그에서 실제 취소와 구분하려면 `dry_run` 열을 함께 봐야 한다.

10. **[Info] `foreign_fills`·`unmatched_fills`·`own_orders` 는 비우는 경로가 없다** — `oms.py:224-230`. 장중 데몬 하루 규모에선 무해하나, 다일 연속 실행이면 단조 증가한다.

11. **[Info] 주문 로그는 `fsync` 하지 않는다** — `oms.py:512-514`. 장부 journal(`book.py:188`)과 내구성 수준이 다르다. 사고 추적용 로그라 전원 차단 시 마지막 몇 줄이 사라질 수 있다.

## 8. 테스트 커버리지

`tests/execution/test_oms.py`(719줄, 37개):
- 매수 경로: 통과·계수(`:64`), 킬 차단·청산 통과(`:73`), 가드 사유 글자 불변(`:91`), dry-run 계수(`:133`), 거부 미계수(`:141`), 브로커 blocked(`:148`), 예외 → UNKNOWN(`:395`), 키움 타임아웃 UNKNOWN·계수(`:523`), rc=None UNKNOWN(`:538`), 예외 결과 dry-run 아님(`:465`), dry_run 속성 반영(`:431`).
- 매도: 가드·킬 무관(`:104`), 장부 우선(`:161`), 브로커 보유 폴백(`:172`), 무보유(`:179`), 가격(`:185`), 1주 미만(`:417`), 걸린 매도 예약(`:347`), open_orders 실패 생존(`:448`), holdings 실패 생존(`:485`).
- 취소(`:196`), sync(`:210`, `:233`, `:323`, `:369`, `:557`, `:579`, `:598`, `:613`), reconcile(`:245`, `:271`), 주문 로그(`:279`), InstanceLock(`:301`), 규약 스위치(`:630`, `:652`, `:671`, `:708`).
- `tests/execution/test_engine.py:173` — 키움 브로커 위 엔진에서 `own_orders` 체결만 반영.

테스트되지 않은 경로:
- 공유 계좌에서 남의 매도 잔량이 섞인 `_pending_sell_qty`(소견 2).
- `sync`·주문 메서드 동시 호출(소견 1).
- `book.apply`·`_log_row` 의 `OSError`(소견 3·4).
- `InvalidOrderBody` 가 매니저를 거칠 때의 상태(소견 5) — 브로커 단위(`test_kiwoom_order_bodies.py:141`)만 있다.
- `InstanceLock.acquire` 의 pid 쓰기 실패, `BaseException` 분기(`oms.py:88-90`).
- rc=0·무번호 제출(소견 7), `cancel` 의 `blocked` 분기(`oms.py:337-338`).
- 재시작 시나리오(새 매니저 + `PositionBook.load` + foreign 처리)의 통합 테스트.
