# `src/krx_quant_core/execution/paper.py` — 심층 리뷰

> 기준 커밋 c25c58d · 230줄 · `Broker` 프로토콜의 모의 체결 구현 — 시세를 먹여 대기 지정가를 백테스트와 같은 기준으로 판정한다

## 1. 역할과 위치

- 계층: `execution` 의 브로커 어댑터층(모의). 리플레이·페이퍼트레이딩이 실전(`KiwoomBroker`)과 같은 전략 코드로 돌게 하는 것이 존재 이유다(`paper.py:3-4`). 체결가 판정은 `backtest.fills.limit_buy_filled`/`limit_sell_filled` 를 그대로 쓴다(`:5-7`, 임포트 `:33`).
- 의존: `math`, `datetime/timedelta`, `backtest.fills`(`:33`), `.events`(`:35`), `.orders`(`:36`). `backtest.fills` 를 임포트하므로 `backtest/__init__` 은 `replay` 를 다시 내보내지 않는다(순환 회피, `backtest/__init__.py:7-10`).
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:24`, `engine.py:36`(`isinstance` 판정용).
  - `src/krx_quant_core/backtest/replay.py:34`(`PaperBroker(fill_basis=…, latency_sec=…)` `replay.py:211`).
  - 테스트: `tests/execution/test_paper.py`(15개), `test_oms.py`(기본 브로커), `test_engine.py`, `tests/backtest/test_replay.py`.

가정(`:9-24`): 내 주문의 시장 영향 없음, 부분 체결 없음, 비용은 장부 몫, 매수 현금 확인 없음, 도착 전 시세는 판정 제외(`latency_sec`), 테이커 체결가 `int(round(...))`, 0 이하·비유한 호가는 "없음".

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `PaperBroker` | `PaperBroker(*, fill_basis: FillBasis = "through", latency_sec: float = 0.0, holdings: dict[str, Holding] \| None = None)` | — | — | `dry_run` 속성 없음 → 매니저는 `False` 로 본다. |
| `.submit` | `(intent) -> OrderResult` | 결과 | — | 매도 보유 부족이면 `blocked=True`. 그 밖은 항상 `rc=0`, `ord_no="P000001"` 형식. |
| `.cancel` | `(ord_no, intent) -> OrderResult` | 결과 | — | 없으면 `submitted=False, rc=-1`. |
| `.open_orders` | `() -> list[OpenOrder]` | | — | `qty == remaining`. |
| `.holdings` | `() -> dict[str, Holding]` | 사본 | — | |
| `.poll_fills` | `() -> list[Fill]` | 지난 호출 이후 체결 | — | 버퍼 교체. |
| `.on_quote` | `(code, ts, bid, ask, last=None) -> list[Fill]` | 이번 호출 체결 | `ValueError`(`fill_basis` 가 잘못되면 `backtest.fills._check`) | 프로토콜 밖. 엔진이 부른다. |

## 3. 함수·클래스별 상세

### 3.1 `_is_valid_quote(value)` (`paper.py:41-47`)
- `value is not None and math.isfinite(value) and value > 0`. 0 센티널(빈 호가창)·NaN·inf 를 "없음"으로 본다 — 0 을 진짜 매도1호가로 읽으면 공짜 체결 사고(`:43-45`).

### 3.2 `_Pending` (`:50-59`)
- `intent`, `ord_no`, `arrival_ts: datetime | None`. `None` 은 "주문 시점에 그 종목 시세를 못 봐 도착시각 미정".

### 3.3 `__init__` (`:65-78`)
- `_fill_basis`, `_latency_sec`, `_holdings`(입력 dict 의 얕은 사본), `_orders: dict[str, _Pending]`(삽입 순서 = 제출 순서), `_last_seen_ts`, `_fills_buffer`, `_next_ord_no=1`.
- `fill_basis` 값은 생성 시 검사하지 않는다 — 첫 대기 판정에서 `backtest.fills` 가 검사한다.

### 3.4 `submit(intent)` (`:82-111`)
- 단계:
  1. 매도면 `available = 보유 - 큐에 걸린 같은 종목 매도 수량 합`(`:84-92`). `intent.qty > available` 이면 `OrderResult(dry_run=False, submitted=False, blocked=True, blocked_reason="paper: 보유 부족")`(`:93-100`).
  2. `ord_no = f"P{n:06d}"`, 카운터 증가(`:102-103`).
  3. 도착시각 = 그 종목 마지막 시세 ts + latency, 본 적 없으면 `None`(`:105-106`).
  4. 큐에 넣고 `OrderResult(submitted=True, ord_no, return_code=0)`(`:107-111`).
- 엣지 케이스:
  - 매수는 현금·수량·가격 검사가 없다(매니저·가드 몫). 매니저를 거치지 않고 직접 쓰면 `qty=0` 매수도 큐에 들어가고 0 수량 체결이 난다.
  - 같은 프로세스에서 `PaperBroker` 를 새로 만들면 번호가 `P000001` 부터 다시 시작한다 — 한 매니저에 브로커를 바꿔 끼우면 `own_orders` 충돌 가능(리플레이는 실행마다 새 매니저라 무관).
  - `ord_no` 는 `P` 로 시작해 `normalize_ord_no` 가 바꾸지 않는다(`events.py:37-38`).
- 부수효과: 큐·카운터.

### 3.5 `cancel(ord_no, intent)` (`:113-128`)
- 큐에 있으면 삭제 후 `submitted=True, rc=0`(`:119-121`). 없으면 `submitted=False, rc=-1, return_msg="paper: 주문 없음"`(`:122-128`).
- 결과의 `ord_no` 는 비어 있다(성공·실패 모두). `KiwoomBroker.cancel` 은 넘겨받은 번호를 폴백으로 넣으므로(`kiwoom_broker.py:214-215`) 주문 로그 모양이 다르다(소견 2).
- 취소 경쟁: 같은 `on_quote` 안에서 체결된 주문은 큐에서 빠져(`:181`) 이후 취소는 "주문 없음" → 매니저 REJECTED. 실제 거래소와 같은 순서 의미를 흉내 낸다.
- `intent` 인자는 결과에 담기만 하고 판정에 쓰지 않는다.

### 3.6 `open_orders()` (`:130-142`)
- 큐 전체를 `OpenOrder(ord_no, code, side, qty, remaining=qty, price)` 로. 부분 체결이 없으니 잔량 = 수량.

### 3.7 `holdings()` (`:144-146`)
- 얕은 사본(`Holding` 은 frozen 이라 안전).

### 3.8 `poll_fills()` (`:148-152`)
- 버퍼를 꺼내고 새 리스트로 교체. 한 번 돌려준 체결은 다시 안 나온다(at-most-once). 호출부가 받은 뒤 처리에 실패하면 체결은 사라진다(`oms.py.md` 소견 3).

### 3.9 `on_quote(code, ts, bid, ask, last=None)` (`:156-184`)
- 목적: 이 종목 시세로 대기 주문을 판정한다.
- 단계:
  1. 큐 사본을 제출 순서로 돈다(`:161`). 다른 종목은 건너뜀(`:163-164`).
  2. 도착시각 미정이면 `ts + latency` 로 고정(`:165-168`).
  3. `ts < arrival_ts` 면 건너뜀(`:169-170`).
  4. `_judge_fill` 로 체결가(`:172`). `None` 이면 다음.
  5. `Fill(ord_no, code, side, qty=intent.qty, price, ts)` → `_apply_fill` → 결과 목록 → 큐에서 삭제(`:176-181`).
  6. 끝에 `_last_seen_ts[code] = ts`(`:183`).
- 엣지 케이스:
  - **latency 0, 시세를 처음 보는 주문**: 2단계에서 `arrival_ts = ts` → 3단계 통과 → 이 시세로 바로 판정(테스트 `test_paper.py:177`).
  - **latency>0**: 고정에 쓴 시세 자신은 도착 전이라 빠진다(테스트 `:186`).
  - **같은 시세로 여러 주문**: 시장 영향 없음 가정이라 모두 같은 호가로 체결될 수 있다.
  - **같은 종목 매수·매도 동시 대기**: 순서대로 판정. 매도 체결이 먼저 나와 보유가 부족해지는 경우는 `submit` 의 예약 검사(`:87-92`)가 막는다.
  - **시세 ts 역행**: 검사 없음. `_last_seen_ts` 가 과거로 돌아가 이후 주문의 도착시각이 앞당겨진다(리플레이 입력은 정렬된다는 전제).
- 부수효과: 보유·버퍼·큐·마지막 시세 시각.

### 3.10 `_judge_fill(intent, bid, ask, last)` (`:186-206`)
- 매수: 유효한 `ask` 가 지정가 이하면 테이커 체결 `int(round(ask))`(`:197-198`). 아니면 유효한 `last` 로 `limit_buy_filled(price, last, basis)` 면 지정가 체결(`:199-200`). 아니면 `None`.
- 매도: 대칭 — 유효한 `bid >= price` 면 `int(round(bid))`, 아니면 `limit_sell_filled` 면 지정가(`:202-205`).
- `through`: 매수 `last < limit - EPS`, 매도 `last > limit + EPS`(`backtest/fills.py:43-60`). `touch`: 같거나 넘으면.
- 엣지: 테이커 체결가는 지정가보다 유리할 수 있다(매수 `ask < price`). 호가단위 확인 없음(시세가 원래 호가라는 전제).

### 3.11 `_apply_fill(fill)` (`:208-230`)
- 매수: 가중평균 평단(float), 매도: 수량 감소, 0 이하면 제거. 마지막에 버퍼에 추가(`:230`).
- 브로커 보유는 `float` 평단, 장부는 `Decimal` 평단이라 둘의 평단 표기가 미세하게 다를 수 있다(`reconcile` 은 수량만 비교하므로 무관).

## 4. 데이터 흐름 명세

```
EngineCore.feed(ev)                                                    engine.py:112
  ├─ _feed_paper: Quote → on_quote(code, ts, bid, ask)                 engine.py:129-131
  │               Trade → on_quote(code, ts, 직전bid, 직전ask, last=price) engine.py:132-138
  │               Bar   → on_quote(code, ts, NaN, NaN, last=close)     engine.py:139-144
  │      └─ 대기 주문 판정 → Fill → _holdings 갱신 → _fills_buffer       paper.py:156-184
  ├─ oms.sync() → poll_fills() → 버퍼 비우기 → 장부·킬                    oms.py:349
  └─ strategy.on_event → oms.buy/sell → PaperBroker.submit → 큐(도착시각) paper.py:82-111
        (이번 이벤트에 낸 주문은 다음 시세부터 판정)
```

주문 상태 표(페이퍼 내부):

| 상태 | 이벤트 | 다음 상태 |
|---|---|---|
| (없음) | `submit` 매도, 보유−예약 < qty | (없음), 결과 `blocked` |
| (없음) | `submit` 그 밖 | 대기(`arrival_ts` 또는 `None`) |
| 대기(`None`) | 해당 종목 `on_quote` | 대기(`ts+latency`) → 같은 호출에서 판정 계속 |
| 대기 | `on_quote`, `ts < arrival` | 대기 |
| 대기 | `on_quote`, 판정 체결 | 체결(큐에서 삭제, 버퍼에 Fill) |
| 대기 | `cancel` | 삭제, `rc=0` |
| (없음)/체결 | `cancel` | 변화 없음, `rc=-1` |

## 5. 상태·동시성·I/O

- 상태: 큐·보유·버퍼·마지막 시세 시각·번호 카운터. 메모리만.
- 잠금 없음. `poll_fills` 의 교체(`:150-151`)와 `on_quote` 의 추가(`:230`)가 다른 스레드에서 겹치면 체결이 사라질 수 있으나, 리플레이·엔진은 단일 스레드다.
- I/O·네트워크 없음.

## 6. 불변 조건과 계약

| 규칙 | 위치 |
|---|---|
| 백테스트와 같은 체결 기준 | `:33`, `:199`, `:204` |
| 0·NaN 호가로 공짜 체결 금지 | `_is_valid_quote` `:41-47`, 사용 `:197`, `:199`, `:202`, `:204` |
| 도착 전 시세 사용 금지(미래 정보 차단) | `:165-170` |
| 같은 포지션 이중 청산 방지 | `:84-100` |
| 제출 재시도 금지 | 해당 없음(제출이 실패하지 않는다). 매니저 규칙은 그대로 적용 |
| 킬은 청산을 막지 않는다 | 이 파일은 킬을 모른다 |

## 7. 리뷰 소견

1. **[Low] 매수 `submit` 은 수량·가격을 검사하지 않는다** — `paper.py:82-111`, `:176-177`.
   - 문제: 매니저·가드 밖에서 직접 쓰면 `qty=0` 이나 음수 매수가 큐에 들어가고 체결되어 0·음수 수량 `Fill` 이 나간다. 장부는 이를 검사하지 않거나(`book.py:90-103`) `AssertionError` 로 터진다(`book.py.md` 소견 3). 매니저 경로에선 가드가 1주 미만을 막아 도달하지 않는다.
   - 제안: `intent.qty < 1` 또는 `intent.price <= 0` 이면 `blocked_reason="paper: 잘못된 주문"` 으로 막는다(매니저 경로의 결과는 불변).

2. **[Low] 취소 결과에 `ord_no` 가 없어 키움 경로와 주문 로그 모양이 다르다** — `paper.py:121`, `:122-128`, `kiwoom_broker.py:214-215`.
   - 문제: 리플레이 주문 로그(`replay.py:221-223` 이 실매매와 같은 행 모양을 남긴다고 적는다)에서 취소 행의 `ord_no` 가 `null` 이라, 어느 주문을 취소했는지 행만으로는 알 수 없다. 실매매(키움) 로그에는 원주문 번호가 들어간다.
   - 제안: 두 분기 모두 `ord_no=ord_no` 를 결과에 넣는다.

3. **[Info] 시세 ts 역행을 검사하지 않는다** — `paper.py:183`. 정렬되지 않은 이벤트를 먹이면 도착시각·latency 의미가 깨진다. `run_replay` 의 정렬 책임을 docstring 에 명시하거나 역행 시 경고한다.

4. **[Info] 부분 체결·호가 수량을 모델링하지 않는다** — `:12`, `:176-177`. `Quote.bid_qty/ask_qty`(`engine.py:51-52`)는 엔진이 넘기지도 않는다. 대량 주문 리플레이는 낙관적이다(문서화된 가정).

5. **[Info] 번호 카운터는 인스턴스마다 `P000001` 부터 시작한다** — `:78`, `:102`. 한 매니저에서 브로커를 교체하면 `own_orders` 에 옛 번호가 남아 새 브로커의 같은 번호 체결을 내 것으로 볼 수 있다. 현재 코어 경로에는 그런 교체가 없다.

## 8. 테스트 커버리지

`tests/execution/test_paper.py`(213줄, 15개): 매수 테이커(`:30`), through/touch 대기(`:50`, `:65`), latency(`:74`, `:177`, `:186`), 매도 보유 부족·예약(`:92`, `:102`), 매도 테이커(`:112`), 취소·없는 주문(`:124`, `:137`), 0 이하 호가 무시(`:146`, `:157`), NaN 호가에서 대기 체결(`:167`), `poll_fills` 비우기(`:204`).

간접: `test_oms.py` 전반(기본 브로커), `test_engine.py:91-127`(Trade·Bar 배선), `tests/backtest/test_replay.py`.

테스트되지 않은 경로: 직접 호출의 0·음수 매수, 시세 ts 역행, 잘못된 `fill_basis`, 같은 시세로 여러 주문 동시 체결, 체결 직후 같은 번호 취소의 매니저 상태(REJECTED).
