# `src/krx_quant_core/backtest/replay.py` — 심층 리뷰

> 기준 커밋 c25c58d · 249줄 · 과거 이벤트를 `PaperBroker` 위 `EngineCore` 로 다시 흘리는 리플레이(실매매와 같은 전략·OMS·장부 코드)

## 1. 역할과 위치

실매매와 **같은 전략 객체**를 받고, 주문은 실매매와 같은 `OrderManager`(킬·가드·장부)를 거치며, 체결만 `PaperBroker` 가 시세로 판정한다. 비용은
`PositionBook` 이 청산 때 뺀다 — 백테스트 회계와 실매매 장부가 같은 코드다(`replay.py:1-5`). 시계는 벽시계가 아니라 **이벤트 시각**이다 — 벽시계면
가드 일일 카운터·킬 날짜·주문 로그 시각이 리플레이 날과 어긋나고 결정론이 깨진다. 첫 이벤트 전에는 1970-01-01 KST(`:7-9`). 한 호출 = 한 거래일·한 계좌,
여러 날은 호출부가 나눠 병렬로(`:11`). 미청산 포지션은 기본적으로 강제 청산하지 않는다(`:12-13`).

위치: `backtest` 와 `execution` 의 접점. `backtest/__init__` 은 순환 import 때문에 이 모듈을 재수출하지 않는다(`execution.paper` → `backtest.fills`,
`backtest.replay` → `execution.engine`). guide "같은 전략, 실매매와 리플레이"(`docs/guide.md:84-122`).

사용처: `execution/engine.py:5`(docstring 참조), 테스트 `tests/backtest/test_replay.py`, `tests/test_vectorize_parity.py:147-170`(`_frame_events` 빠른 길 대조).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `ReplayResult` | dataclass(`fills: DataFrame`, `orders: list[dict]`, `book: PositionBook`, `trades: DataFrame`, `events: list[dict] = []`) | — | — | 가변 |
| `merge_events` | `(*, quotes=None, trades=None, bars=None) -> list[Event]` | 시각순 이벤트 | `ValueError`(NaT ts, 숫자 code), `TypeError`(필드 누락·변환) | |
| `run_replay` | `(strategy, events, *, guard_config=None, kill_config=None, fill_basis="through", latency_sec=0.0, market_of=lambda c: "KOSPI", cost_model=None, liquidate_at_end=False) -> ReplayResult` | | `ValueError`(청산가 없음, 보유 초과 매도), 전략 예외 전파 | |
| `_default_guard_config`, `_frame_events`, `_frame_events_rows`, `_liquidate` | 사적 | | | |
| `_EPOCH`, `_FILL_COLUMNS`, `_KIND_ORDER` | 모듈 상수 | | | |

`__all__ = ["ReplayResult", "merge_events", "run_replay"]` (`replay.py:40`).

## 3. 함수·클래스별 상세

### 모듈 상수 — `replay.py:42-45`

- `_EPOCH = 1970-01-01 KST`(aware).
- `_FILL_COLUMNS` = `Fill` 필드 이름(`ord_no, code, side, qty, price, ts`) — 빈 결과에도 열을 고정.
- `_KIND_ORDER = {Quote: 0, Trade: 1, Bar: 2}` — 같은 시각이면 호가 → 체결 → 봉. 봉은 구간이 닫힌 뒤의 요약이라 가장 늦게 안다(`:44`).

### `_default_guard_config()` — `replay.py:48-52`

`OrderGuardConfig(max_qty=10, price_band_pct=0.0, max_orders_per_code=0, max_orders_total=0)` — 수량 상한만, 가격 밴드·횟수 상한 끔(전략 검증 목적).
10주 초과 주문은 가드에 막혀 `orders` 에 차단 행으로 남는다(`test_default_guard_caps_qty_at_10`).

### `ReplayResult` — `replay.py:55-69`

`orders` 는 주문 로그 중 주문 행(차단·제출·거부·취소), `events` 는 `"event"` 키가 있는 기록 행(예 `unmatched_fill`) — 섞으면 주문 수를 세는 쪽이 조용히
틀린다(`:59-61`). `trades` 는 장부의 청산 원장(매도 fill 당 한 행).

### `_frame_events(df, cls)` — `replay.py:72-119`

- 목적: 열 이름 = 이벤트 필드명인 DataFrame → `cls`(Quote/Trade/Bar) 리스트.
- 알고리즘:
  1. None → `[]`(`:73-74`).
  2. `ts` 열에 NaT/결측이 있으면 `ValueError` — 정렬 키 비교가 안 돼 순서가 임의가 되는 것을 막는다(`:76-80`). **빈 프레임 검사보다 먼저**라 빈 프레임도 검사된다.
  3. `code` 열이 object·`StringDtype` 이 아니면 `ValueError` — 숫자로 읽힌 코드는 앞자리 0 이 이미 사라졌다(`:81-85`).
  4. 빈 프레임 → `[]`(`:86-87`).
  5. `names` = 클래스 필드 중 프레임에 있는 것(필드 순서), `numeric` = `ts`·`code` 제외(`:88-90`).
  6. 열 이름 중복이 있거나 숫자 열이 numpy `iuf` dtype 이 아니면 행 단위 경로로(`:94-97`) — object·nullable(None/pd.NA) 열은 원래처럼 `float()` 이 예외를 내야
     하므로.
  7. 빠른 길(`:98-119`): 열 단위 변환.
     - `ts`: datetime64 면 naive → `tz_localize(KST)`, aware 는 그대로, `to_pydatetime`(`:101-105`). 그 밖 dtype 은 원소마다 `pd.Timestamp` → naive 면 KST(`:106-112`).
     - `code`: `str(v)`(`:113-114`).
     - 숫자: `to_numpy(float).tolist()`(`:115-116`).
     - 필드가 전부 있으면 위치 인자, 아니면 키워드 인자로 생성(`:117-119`) — 없는 필드는 dataclass 기본값(`bid_qty=0` 등) 또는 `TypeError`(필수 필드).
- 엣지: `ts` 열이 아예 없으면 필수 인자 누락 `TypeError`. object dtype 이지만 내용이 정수인 `code` 열은 통과해 `str(5930)` → `"5930"`(앞자리 0 유실, 소견 3).
  nanosecond 정밀도는 `to_pydatetime` 에서 잘린다(두 경로 동일). 빈 프레임의 `code` 열이 float 이면(빈 DataFrame 기본 dtype 이 object 이므로 보통은 통과) 검사에 걸린다.
- 복잡도 O(N).

### `_frame_events_rows(df, cls, names)` — `replay.py:122-138`

행 단위 원래 변환: `ts` 는 `pd.Timestamp` + naive → KST, `code` 는 `str`, 나머지 `float(value)`(None/pd.NA 면 `TypeError`). 빠른 길과 같은 결과임이
`tests/test_vectorize_parity.py:147-163` 에서 무작위 대조된다. 열 이름이 중복되면 `to_dict("records")` 가 뒤 열로 덮는다.

### `merge_events(*, quotes, trades, bars)` — `replay.py:141-157`

세 프레임을 각각 변환해 이어 붙이고 `sorted(key=(ts, _KIND_ORDER))`(`:156-157`) — 파이썬 `sorted` 는 안정 정렬이라 같은 시각·같은 종류는 입력 순서를
지킨다. tz-naive 는 KST 로 붙이고 aware 는 그 시간대 그대로(같은 순간이면 비교 동일)(`:152-154`). naive/aware 혼재로 인한 `TypeError` 를 미리 없앤다.

### `_liquidate(book, events)` — `replay.py:160-179`

1. 종목별 마지막 관측가: `Bar` 종가, `Trade` 체결가, `Quote` 는 `bid > 0` 일 때만 매수1호가(`:161-168`). 이벤트 **목록 순서** 기준 마지막.
2. 보유(`book.positions()` — 새 dict 를 만들어 반환하므로 순회 중 `apply` 해도 안전, `execution/book.py:162-168`)마다 관측가가 없으면 `ValueError`(`:170-172`).
3. `Fill(ord_no="END", side="sell", qty=holding.qty, price=int(round(price)), ts=관측 시각)` 을 장부에 직접 적용(`:173-178`). 주문·가드·`fill_basis` 를 거치지 않는
   회계상 청산.
- 엣지: 봉 종가·체결가는 양수 검사가 없다 — nan 이면 `round(nan)` 에서 `ValueError`, 음수(부호 있는 키움 가격)면 음수 가격 매도가 장부에 들어간다(소견 1).
  `round` 는 은행가 반올림(…5 → 짝수). 브로커에 남은 미체결 매도 주문은 취소하지 않는다(장부만 청산).

### `run_replay(strategy, events, ...)` — `replay.py:182-249`

1. `engine` 을 먼저 None 으로 두고, `clock()` 은 `engine.ctx.now` 또는 `_EPOCH`(`:206-209`).
2. `PaperBroker(fill_basis, latency_sec)`, `OrderGuard(config or 기본, clock)`, `PositionBook(market_of, cost_model)`, `KillSwitch(kill_config)`(있을 때만)(`:211-214`).
3. `events = list(events)` — 첫 시각을 알기 위해 굳힌다. `on_start` 에서 낸 주문도 그날 시계로 가드 카운터·킬 날짜·로그 시각에 잡히게(1970 날짜로 센 주문은
   첫 이벤트에서 일일 카운터가 리셋되며 사라져 상한을 우회한다)(`:216-219`).
4. 임시 디렉터리에 주문 로그 jsonl 경로(`:223-224`), `OrderManager(broker, guard, book, kill, clock, order_log)`(`:225-227`), `EngineCore`(`:228`).
5. 이벤트가 있으면 `engine.ctx.now = events[0].ts`(`:229-230`), `start()` → 이벤트마다 `feed` 가 돌려준 fill 누적 → `end()`(`:231-234`).
   `feed` 는 브로커 시세 → `oms.sync()` → 전략 `on_event` 순(`execution/engine.py:112-121`).
6. `liquidate_at_end` 면 `_liquidate`(`:235-236`).
7. 주문 로그를 읽어(`:237-240`) 디렉터리 삭제 전에 메모리로.
8. `fills_df`(열 고정), `orders`/`events` 분리, `trades = book.to_frame()`(`:242-249`).
- 엣지: `events` 를 정렬하지 않는다 — `merge_events` 를 거치지 않은 비정렬 목록은 그대로 흘린다. 빈 이벤트면 시계가 `_EPOCH` 인 채 `on_start`/`on_end` 만 돈다
  (`test_empty_events_on_start_still_runs`). 전략 예외는 그대로 전파되고 임시 디렉터리는 `with` 로 정리된다.
- 복잡도 O(E · 전략 비용) + 로그 I/O.

## 4. 데이터 흐름 명세

```
quotes DF(ts, code, bid, ask, [bid_qty, ask_qty]) ┐
trades DF(ts, code, price, qty)                    ├─ merge_events ─> list[Event] (ts 오름차순, 같은 ts 는 Quote<Trade<Bar, 안정)
bars DF(ts, code, open, high, low, close, volume)  ┘   (naive ts → KST, NaT·숫자 code 거부)
                         │
run_replay(strategy, events)
   clock = 이벤트 시각 (첫 이벤트 전 = events[0].ts, 없으면 1970-01-01 KST)
   for ev: EngineCore.feed(ev)
            ├─ PaperBroker 시세 갱신·체결 판정 (backtest.fills: through/touch, latency_sec)
            ├─ OrderManager.sync → Fill → PositionBook.apply (청산 시 cost_model 비용 차감)
            └─ strategy.on_event(ev, ctx)  → ctx.oms.buy/sell → OrderGuard(clock) / KillSwitch → PaperBroker
   [liquidate_at_end] 마지막 관측가로 장부 청산 (ord_no="END")
   order_log.jsonl(임시) → orders / events 분리
→ ReplayResult{fills DF[ord_no, code, side, qty(int), price(int 원), ts], orders, book, trades DF(청산 원장), events}
```

## 5. 상태·동시성·I/O

- 파일: `tempfile.TemporaryDirectory(prefix="kqc-replay-")` 안 `orders.jsonl` — 호출마다 새로 만들고 끝나면 지운다. 병렬 호출끼리 충돌하지 않는다.
- 전역 상태 없음. `PositionBook` 등은 호출 지역. `ReplayResult.book` 으로 장부 객체가 밖으로 나간다(가변).
- 벽시계·환경변수를 읽지 않는다(결정론). 같은 입력 두 번 → 같은 fills(`test_same_input_twice_gives_equal_fills`).

## 6. 불변 조건과 계약

- **결정론**: 정렬 키 `(ts, 종류)` + 안정 정렬, 이벤트 시각 시계, NaT 거부.
- **실매매와 같은 코드 경로**: 전략·OMS·가드·장부는 실매매 객체 그대로, 브로커만 `PaperBroker`.
- 기본 비용 모델은 장부 기본값(슬리피지 0 — 체결가에 이미 들어 있다, `:197-199`). 비용 모델 기본은 정가(CLAUDE.md).
- `liquidate_at_end=False` 기본 — 청산 규칙은 전략 몫.
- `_frame_events` 빠른 길 == 행 단위 경로(무작위 대조 테스트).

## 7. 리뷰 소견

1. [Low] `_liquidate` 의 가격 검사 비대칭 — `replay.py:163-168,175`. `Quote` 는 `bid > 0` 만 쓰지만 `Bar.close`·`Trade.price` 는 검사 없이 쓴다. 봉 종가가 nan 이면
   `int(round(nan))` 에서 `ValueError`, 키움 부호 종가(하락일 음수)를 abs 없이 넣으면 음수 가격 매도 fill 이 장부에 들어가 손익이 터무니없어진다. 제안: 세 종류
   모두 `price > 0`(유한)일 때만 `last` 를 갱신 — 유효 입력에서 출력 불변.
2. [Info] 기본 가드의 `max_qty=10` — `replay.py:48-52`. 실매매 설정과 무관하게 리플레이 기본은 10주 상한이라, 11주 이상 주문 전략은 모든 주문이 차단된 채
   "체결 없음"으로 끝난다. 결과의 `orders` 에 차단 행이 남으므로 발견은 가능하다. docstring(`run_replay`)에 기본 상한을 한 줄 명시할 것을 제안.
3. [Low] object dtype 정수 `code` 통과 — `replay.py:81-85,113-114`. `code` 열이 object 이지만 원소가 int(예: 혼합 CSV 를 object 로 읽은 경우)면 검사를 통과하고
   `str(5930)` 으로 앞자리 0 이 사라진다. 숫자 dtype 만 막는 현재 검사로는 못 잡는다. 제안: `code.map(type).eq(str).all()` 또는 6자리 형식 검사(유효 입력 불변).
4. [Info] `market_of` 기본 `"KOSPI"` — `replay.py:190`. 현재 `costs/tax.py:59-68` 세율표는 기간마다 KOSPI(거래세+농특세)와 KOSDAQ 합계가 같아 숫자 차이는 없지만,
   KONEX 는 세율 미검증(`costs/tax.py:18`)이고 시장별 세율이 갈리는 개정이 생기면 기본값이 조용히 틀린다. 실매매 장부와 같은 `market_of` 를 넘기라는 안내를
   docstring 에 추가.
5. [Info] `events` 미정렬 입력 — `replay.py:219`. `run_replay` 는 받은 순서대로 흘린다. `merge_events` 를 거치지 않으면 결정론은 유지되지만 시간 역행이 가능하다
   (가드 일일 카운터 리셋이 앞뒤로 흔들림). 비용이 작다면 `ts` 단조성 검사(경고)를 제안.

## 8. 테스트 커버리지

- `tests/backtest/test_replay.py`
  - `:53` 왕복 손익(비용 차감), `:79` 결정론, `:86` 미청산 유지, `:93` 기본 수량 상한 10.
  - `:103` 같은 ts 정렬(Quote→Trade→Bar, 안정), `:137` None 입력, `:196` NaT 거부, `:204` 숫자 code 거부, `:252` naive → KST·aware 유지.
  - `:141` 봉 리플레이에서 지정가는 종가 관통 필요(through), `:210` latency 로 도착 후 첫 호가에 체결.
  - `:165` `on_start` 주문이 첫 이벤트 시계·일일 상한에 잡힘, `:182` 빈 이벤트에서도 on_start 실행.
  - `:218` 킬스위치 차단·`orders`/`events` 분리, `:264` 자기 주문 체결로 인식.
  - `:280` `cost_model`·`liquidate_at_end`, `:300` 봉·체결 없을 때 호가 bid 로 청산.
- `tests/test_vectorize_parity.py:147-170` — `_frame_events` 빠른 길 vs 행 단위, object None 은 여전히 예외.
- 미검증: 봉 종가 nan/음수 청산, object 정수 code, 비정렬 events 직접 입력.
