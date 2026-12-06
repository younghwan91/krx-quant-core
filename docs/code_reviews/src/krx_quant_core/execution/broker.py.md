# `src/krx_quant_core/execution/broker.py` — 심층 리뷰

> 기준 커밋 c25c58d · 38줄 · 페이퍼·키움 어댑터가 공통으로 따르는 최소 인터페이스(`Broker` 프로토콜)

## 1. 역할과 위치

- 계층: `execution` 의 계약층. `OrderManager` 가 이 프로토콜 하나만 알게 해서 전략·주문관리 코드가 모의·실매매에서 어댑터만 바꿔 돈다(`broker.py:1-5`).
- 의존: `typing.Protocol`(`:9`), `.events.{Fill, Holding, OpenOrder}`(`:11`), `.orders.{OrderIntent, OrderResult}`(`:12`).
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:10`(`Broker` 재수출), `oms.py:47`(`OrderManager.__init__` 의 `broker: Broker` 타입 주석).
  - 구현체: `paper.PaperBroker`, `kiwoom_broker.KiwoomBroker` — 둘 다 이 클래스를 상속하지 않는다(구조적 타이핑).
  - 테스트에서 직접 임포트하는 곳은 없다(`grep "execution.broker\b"` 결과 없음). 테스트용 가짜 브로커 `_RaisingBroker`(`test_oms.py:385`)는 `PaperBroker` 하위 클래스다.

## 2. 공개 API 표

| 메서드 | 시그니처 | 반환 | 계약(docstring) | 구현체별 실제 |
|---|---|---|---|---|
| `submit` | `(intent: OrderIntent) -> OrderResult` (`:20-22`) | 결과 | "주문을 낸다." | 페이퍼: 큐 적재, 키움: 1회 POST(재시도 없음) |
| `cancel` | `(ord_no: str, intent: OrderIntent) -> OrderResult` (`:24-26`) | 결과 | "미체결 주문을 취소한다." | 페이퍼: 큐 삭제, 키움: kt10003 1회 |
| `open_orders` | `() -> list[OpenOrder]` (`:28-30`) | 미체결 | "현재 미체결 주문 목록." | 키움: 판별 실패 행 버림 |
| `holdings` | `() -> dict[str, Holding]` (`:32-34`) | 코드→보유 | "계좌 보유 종목." | 키움: 수량 0 행 제외 |
| `poll_fills` | `() -> list[Fill]` (`:36-38`) | 새 체결 | "지난 호출 이후 새로 발생한 체결만" | 키움: `fills_verified=False` 면 `[]` |

프로토콜 밖이지만 코어가 기대하는 것:
- `dry_run` 속성 — `OrderManager._dry_run` 이 `getattr(broker, "dry_run", False)` 로 읽는다(`oms.py:236-238`).
- `prime()` — `KiwoomBroker` 에만 있고, 재시작 직후 소비 데몬이 직접 불러야 한다(`kiwoom_broker.py:359-372`).
- `on_quote(...)` — `PaperBroker` 에만 있고, `EngineCore` 가 `isinstance` 로 골라 부른다(`engine.py:117`).

## 3. 함수·클래스별 상세

### 3.1 `Broker(Protocol)` (`broker.py:17-38`)
- 다섯 메서드 모두 본문이 `...` 인 시그니처 선언이다. `@runtime_checkable` 이 없어 `isinstance(x, Broker)` 는 `TypeError` 다 — 코어는 그런 검사를 하지 않는다.
- 예외 계약이 문서화돼 있지 않다. 실제로 코어가 기대하는 예외 동작은 다음과 같다(매니저 코드에서 역추적):
  - `submit`/`cancel`: 예외를 던져도 된다 — 매니저가 UNKNOWN 으로 감싼다(`oms.py:265-268`, `320-323`, `335-336`). `KiwoomBroker` 는 전송 예외를 결과로 감싸고, POST 전 `InvalidOrderBody` 만 던진다.
  - `holdings`/`open_orders`: 예외를 던져도 된다 — 매니저가 청산 경로에서 삼킨다(`oms.py:432-434`, `445-447`), 매수 직전 잔고는 fail-closed(`oms.py:277-278`), `reconcile` 은 그대로 올린다(`oms.py:410`).
  - `poll_fills`: 예외를 던져도 된다 — `sync` 가 삼키고 `[]`(`oms.py:368-378`).
- 의미 계약(문서 밖, 코드가 기대):
  - `poll_fills` 는 같은 체결을 두 번 내지 않는다(at-most-once). 매니저는 중복 제거를 하지 않는다(`oms.py:386-392`).
  - `submit` 결과가 "나갔는지 모름"이면 `submitted=True, return_code=None`, 거부면 `return_code≠0`, 브로커 측 차단이면 `blocked=True` — 매니저의 분류(`oms.py:140-162`)가 이 모양에 기댄다.
  - `OpenOrder.side`·`Fill.side` 는 소문자 `"buy"`/`"sell"`.
  - `ord_no` 는 `normalize_ord_no` 로 비교 가능한 문자열.

## 4. 데이터 흐름 명세

```
OrderManager ──submit/cancel──▶ Broker ──▶ (PaperBroker 큐 | KiwoomBroker → kiwoom_client POST)
OrderManager ◀─OrderResult──── Broker
OrderManager ──holdings/open_orders──▶ Broker   (청산 한도·예약, 주문 직전 잔고, reconcile)
OrderManager ──poll_fills──▶ Broker ──▶ [Fill] ──▶ PositionBook / KillSwitch
EngineCore  ──on_quote──▶ PaperBroker (프로토콜 밖, isinstance 분기)
```

구현체 대조:

| 항목 | `PaperBroker` | `KiwoomBroker` |
|---|---|---|
| `submit` 실패 모양 | 매도 보유 부족만 `blocked=True` | 전송 예외 → `rc=None`/`rc=code`, POST 전 `InvalidOrderBody` 던짐 |
| `cancel` 실패 | `submitted=False, rc=-1` | `rc≠0` 또는 `rc=None` |
| `cancel` 결과 `ord_no` | 없음 | 넘겨받은 번호(폴백) |
| `poll_fills` | 버퍼 비우기 | 누적 차분(기본 꺼짐) |
| `dry_run` | 속성 없음 | 있음(기본 `True`) |

## 5. 상태·동시성·I/O

- 프로토콜 자체에는 상태·I/O 가 없다. 스레드 안전성 계약도 적혀 있지 않다 — 두 구현체 모두 잠금이 없다.

## 6. 불변 조건과 계약

| 규칙 | 이 파일에서 | 실제 강제 위치 |
|---|---|---|
| 제출 재시도 금지 | 명시 없음 | `kiwoom_broker.py:196-200`, `oms.py:263-268` |
| "나갔는지 모름"의 결과 모양 | 명시 없음 | `kiwoom_broker.py:226-234`, `oms.py:140-152` |
| `poll_fills` 는 새 체결만 | docstring `:37` | 키움 누적 차분, 페이퍼 버퍼 교체 |
| `fills_verified=False` 기본 | 해당 없음 | `kiwoom_broker.py:162` |
| 킬 비차단·토큰 | 해당 없음 | `oms.py`, `kiwoom_broker.py` |

## 7. 리뷰 소견

1. **[Low] 안전에 결정적인 결과 모양 계약이 프로토콜에 적혀 있지 않다** — `broker.py:20-26`.
   - 문제: 매니저의 UNKNOWN/REJECTED 분류(`oms.py:140-162`)는 "전송 실패 = `submitted=True, return_code=None`" 이라는 결과 모양에 기댄다. 소비 레포가 자체 브로커를 끼우면서 타임아웃을 `submitted=False` 나 `return_code=-1` 로 돌려주면 매니저는 REJECTED("안 나갔다")로 분류하고 한도에도 안 센다 — 재제출을 부르는 분류다. 프로토콜 docstring 은 "주문을 낸다." 한 줄뿐이다.
   - 제안: `submit`/`cancel` docstring 에 결과 모양 계약(전송 모호 → `submitted=True, return_code=None`; 거부 → `return_code≠0`; 브로커 측 사전 차단 → `blocked=True`; 재시도 금지)을 적고, `poll_fills` 에 at-most-once·소문자 `side` 계약을 적는다. 동작 변경 없음.

2. **[Info] `dry_run`·`prime`·`on_quote` 가 프로토콜 밖에서 덕타이핑으로 쓰인다** — `oms.py:238`, `kiwoom_broker.py:359`, `engine.py:117`. `dry_run` 을 빠뜨린 실매매 브로커는 차단 결과의 `dry_run` 이 `False` 로 기록될 뿐이라 안전 영향은 없다. `prime` 은 재시작 시 중복 체결 방지에 필요하지만 프로토콜만 보고 구현하면 놓치기 쉽다. 선택 프로토콜(예: `SupportsPrime`)로 문서화할 만하다.

3. **[Info] 정정(modify) 메서드가 없다** — `orders.py:70-94` 의 `modify_body` 는 있지만 프로토콜·두 구현체에 정정 경로가 없다. 정정은 취소+재주문으로 해야 하며, 그 사이 경쟁(취소 UNKNOWN 뒤 재주문)은 소비 레포 몫이다.

## 8. 테스트 커버리지

- 프로토콜 자체를 직접 테스트하지 않는다(선언뿐). 구현체 준수는 `test_paper.py`, `test_kiwoom_broker.py`, 매니저 연동은 `test_oms.py`(가짜 브로커 `_RaisingBroker`·`_TimeoutApi` 포함)가 간접 확인한다.
- 테스트되지 않은 경로: 프로토콜을 따르지만 결과 모양 계약을 어기는 브로커(소견 1)에 대한 매니저 동작.
