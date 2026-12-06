# `src/krx_quant_core/execution/events.py` — 심층 리뷰

> 기준 커밋 c25c58d · 74줄 · 브로커·장부가 주고받는 순수 값 객체(`Fill`·`Holding`·`OpenOrder`), 주문 상태 열거(`OrderStatus`), 주문번호 정규화

## 1. 역할과 위치

- 계층: `execution` 의 최하위 값 객체층. HTTP·키움 응답 파싱과 무관하다(`events.py:1-5`). 의존은 표준 라이브러리뿐(`dataclasses`, `datetime`, `enum.StrEnum`, `typing.Literal`, `:7-12`).
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:12`, `broker.py:11`, `book.py:27`, `engine.py:34`, `oms.py:48`, `paper.py:35`, `kiwoom_broker.py:89`.
  - `src/krx_quant_core/backtest/replay.py:31`(`Fill`).
  - 테스트: `test_book.py:18`, `test_kiwoom_broker.py:16`, `:670`, `test_oms.py:16`, `test_paper.py:11`.
- `StrEnum` 은 Python 3.11+ 전용이다(CI 매트릭스 3.11~3.13 과 일치).

## 2. 공개 API 표

| 이름 | 정의 | 비고 |
|---|---|---|
| `OrderStatus` | `StrEnum`: `BLOCKED="blocked"`, `SUBMITTED="submitted"`, `PARTIAL="partial"`, `FILLED="filled"`, `CANCELED="canceled"`, `REJECTED="rejected"`, `UNKNOWN="unknown"` (`:17-29`) | `str(status)` 가 값 그대로라 로그에 쓴다(`oms.py:502`). |
| `normalize_ord_no` | `(s: str) -> str` (`:32-41`) | 예외 없음(`None` 도 받는다). |
| `Fill` | `@dataclass(frozen=True)` `(ord_no: str, code: str, side: Literal["buy","sell"], qty: int, price: int, ts: datetime)` (`:44-53`) | 런타임 검증 없음. |
| `Holding` | `@dataclass(frozen=True)` `(code: str, qty: int, avg_price: float)` (`:56-62`) | |
| `OpenOrder` | `@dataclass(frozen=True)` `(ord_no: str, code: str, side: str, qty: int, remaining: int, price: int)` (`:65-74`) | `side` 는 `str`(Literal 아님). |

## 3. 함수·클래스별 상세

### 3.1 `OrderStatus` (`events.py:17-29`)
- 목적: 주문 한 건의 생애주기 상태를 로그·사유 문자열에 그대로 쓰는 열거.
- 실제 사용(전수 확인, `grep OrderStatus\.` in `src/`):
  - `BLOCKED`·`SUBMITTED`·`UNKNOWN`·`REJECTED` — `oms.py:155-162`, `:268`, `:323`, `:336-344`, `:498`.
  - `CANCELED` — `oms.py:342`.
  - `PARTIAL`·`FILLED` — **어디서도 쓰지 않는다**. 매니저는 주문별 상태를 추적하지 않는다(`oms.py.md` 4.2절).
- `UNKNOWN` 주석(`:26-28`)이 안전 규칙의 정의다: 거부로 읽으면 재제출로 이중 주문이 된다.

### 3.2 `normalize_ord_no(s)` (`:32-41`)
- 목적: 주문번호 비교 키 — 선행 0 제거.
- 단계: `None` → `""`, `str()` 후 공백 제거(`:40`) → `lstrip("0")`, 결과가 비면 원문(공백 제거본)(`:41`).
- 엣지 케이스:
  - `"0000123"` → `"123"`, `"123"` → `"123"` — 0 패딩이 다른 같은 번호가 같은 키가 된다(테스트 `test_kiwoom_broker.py:583`, `test_oms.py:598`).
  - `"0000000"` → `"0000000"`, `"0"` → `"0"` — 전부 0 이면 원문 유지. 따라서 `"0"` 과 `"00"` 은 다른 키다(실제 키움 번호에 전부 0 은 없다고 보면 무해).
  - `"P000001"` → 그대로(선행 문자가 `P`).
  - 정수 입력 `123` → `"123"`.
  - 내부 공백·하이픈 등은 건드리지 않는다.
- 사용처: 매니저 소유 판정(`oms.py:381`, `:501`), 키움 누적 체결 키(`kiwoom_broker.py:418`).

### 3.3 `Fill` (`:44-53`)
- `PositionBook.apply` 의 입력이자 `poll_fills` 의 출력. `side` 는 `Literal` 이지만 런타임 검사는 없다 — 장부가 `"buy"`/`"sell"` 외 값을 `ValueError` 로 거부한다(`book.py:84-88`).
- `qty`·`price` 양수 검사가 없다(`book.py.md` 소견 3). `ts` 의 tz 여부도 강제하지 않는다 — 키움 경로는 tz-aware(`now_kst()`), 리플레이는 입력 이벤트의 tz 를 따른다.
- frozen 이라 해시 가능 — 중복 제거 집합에 넣을 수 있지만 코어는 그렇게 쓰지 않는다.

### 3.4 `Holding` (`:56-62`)
- 브로커 보유·장부 보유 공용. `avg_price` 는 `float`(장부는 내부 `Decimal` 을 낼 때 변환, 키움은 `_strip_sign_float`).

### 3.5 `OpenOrder` (`:65-74`)
- 미체결 한 건. `side` 는 `str` — 키움 판별 결과 `"buy"`/`"sell"`, 페이퍼는 `intent.side`. 매니저는 `o.side == "sell"` 로 비교한다(`oms.py:443`).
- `ord_no` 는 정규화하지 않은 원문이다(`kiwoom_broker.py:329`, `:342`). 소유 판정에 쓰려면 `normalize_ord_no` 를 거쳐야 한다(`oms.py.md` 소견 2 제안과 관련).

## 4. 데이터 흐름 명세

```
KiwoomBroker 응답 행 / PaperBroker 판정
   ├─ Fill(ord_no 원문, code 정규화, side, qty, price, ts)      kiwoom_broker.py:438-447, paper.py:176-178
   ├─ Holding(code, qty, avg_price)                             kiwoom_broker.py:314, paper.py:218, 227-229
   └─ OpenOrder(ord_no 원문, code, side, qty, remaining, price)  kiwoom_broker.py:340-349, paper.py:133-140
        ↓
OrderManager
   ├─ normalize_ord_no(fill.ord_no) ∈ own_orders ?              oms.py:381
   ├─ PositionBook.apply(Fill) → Holding 조회                    book.py:76, 155-168
   └─ OrderStatus 로 결과 분류·로그                               oms.py:155-162, 502
```

## 5. 상태·동시성·I/O

- 상태 없음. 값 객체는 모두 frozen. 순수 함수 하나. 스레드 안전. I/O 없음.

## 6. 불변 조건과 계약

| 규칙 | 위치 |
|---|---|
| UNKNOWN 은 "나갔는지 모름 — 재시도 금지" | 정의와 주석 `:26-29`; 분류 `oms.py:140-162` |
| 0 패딩이 달라도 같은 주문번호 | `normalize_ord_no` `:40-41` |
| 공유 계좌 소유 판정의 키 | `oms.py:381`, `:501` |
| 킬 비차단·`fills_verified`·토큰 | 이 파일 밖 |

## 7. 리뷰 소견

1. **[Info] `OrderStatus.PARTIAL`·`FILLED` 는 정의만 있고 코어 어디서도 만들지 않는다** — `events.py:22-23`. "주문 하나의 생애주기 상태"(`:18`)라는 docstring 과 달리 매니저는 제출 시점 분류만 한다. 상태 기계를 기대하는 소비 코드가 `PARTIAL` 을 기다리면 영원히 오지 않는다. docstring 에 "코어는 제출·취소 결과 분류에만 쓰고, 체결 상태는 장부·미체결로 본다"를 적거나, 주문별 상태 저장소를 후속 과제로 둔다.

2. **[Low] 값 객체에 런타임 검증이 없다** — `events.py:44-74`. `Fill(qty=0)`·`Fill(side="BUY")`·`OpenOrder(remaining=-1)` 이 모두 만들어진다. 대문자 `"BUY"` 는 장부가 `ValueError` 로 거부해 `unmatched_fills` 로 빠지고, `OpenOrder.side="SELL"` 은 매니저의 `o.side == "sell"`(`oms.py:443`)에 안 걸려 매도 예약에서 조용히 빠진다. 코어 브로커는 소문자만 내므로 현재 경로에선 도달하지 않지만, 소비 레포가 자체 브로커를 `Broker` 프로토콜로 끼울 때 함정이다.
   - 제안: `__post_init__` 에 `side in ("buy", "sell")` 검사를 넣으면 기존 정상 입력의 동작은 같다(수치 동일성에 영향 없음). 수량 양수 검사는 `Fill` 에만.

3. **[Info] `normalize_ord_no` 는 전부 0 인 번호끼리도 패딩이 다르면 다른 키를 만든다** — `events.py:41`. `"0"` 과 `"000"` 은 다르다. 실제 키움 번호가 전부 0 일 가능성은 낮아 영향은 이론적이다.

## 8. 테스트 커버리지

- `normalize_ord_no`: `test_kiwoom_broker.py:583`(누적 차분 키), `:669`(공개 함수), `test_oms.py:598`(소유 판정).
- `OrderStatus`: `test_oms.py` 전반(`BLOCKED`·`SUBMITTED`·`UNKNOWN`·`REJECTED`·`CANCELED` 값과 로그 문자열).
- `Fill`·`Holding`·`OpenOrder`: 브로커·장부·매니저 테스트에서 간접 사용.
- 테스트되지 않은 경로: 전부 0 인 번호, 대문자 `side` 값 객체가 매니저를 거칠 때의 동작.
