# `src/krx_quant_core/execution/engine.py` — 심층 리뷰

> 기준 커밋 c25c58d · 146줄 · 실매매·리플레이가 같은 전략 코드를 돌리는 이벤트 루프 한 겹(`EngineCore`)과 시세 이벤트 값 객체

## 1. 역할과 위치

- 계층: `execution` 의 최상위 구동층. 전략은 이벤트와 `StrategyContext.oms` 만 보고, 브로커가 페이퍼인지 키움인지 모른다(`engine.py:3-7`).
- `feed` 한 번의 순서는 고정이다: (페이퍼면) 시세로 대기 주문 판정 → `oms.sync()` → `strategy.on_event`(`:9-12`). 이번 이벤트에 낸 주문은 다음 시세부터 판정된다.
- 의존: `.events.Fill`(`:34`), `.oms.OrderManager`(`:35`), `.paper.PaperBroker`(`:36`).
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:11` — `Bar, EngineCore, Event, Quote, Strategy, StrategyContext, Trade`.
  - `src/krx_quant_core/backtest/replay.py:30`(`EngineCore(strategy, oms)` `replay.py:228`).
  - 테스트: `tests/execution/test_engine.py`(8개), `tests/backtest/test_replay.py:13`, `tests/test_vectorize_parity.py:16`.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `Quote` | `@dataclass(frozen=True)` `(ts, code, bid, ask, bid_qty=0, ask_qty=0)` | — | — | 최우선 호가. |
| `Trade` | `@dataclass(frozen=True)` `(ts, code, price, qty)` | — | — | **시세 체결 틱**(`backtest.Trade` 와 다름). |
| `Bar` | `@dataclass(frozen=True)` `(ts, code, open, high, low, close, volume)` | — | — | `ts` = 봉이 닫힌 시각. |
| `Event` | `Quote \| Trade \| Bar` 타입 별칭 | — | — | |
| `StrategyContext` | `@dataclass` `(oms, now=None, last={})` | — | — | 가변. |
| `Strategy` | `Protocol`: `on_event(ev, ctx) -> None` | — | — | `on_start`/`on_end` 는 선택(덕타이핑). |
| `EngineCore` | `EngineCore(strategy, oms)` | — | — | |
| `.start()` / `.end()` | `-> None` | | 전략 예외 | 훅이 있을 때만. |
| `.feed(ev)` | `(ev: Event) -> list[Fill]` | 이번에 동기화된 체결 | 전략 예외, `sync` 가 못 삼킨 예외, `TypeError`(페이퍼 + 미지 이벤트) | |

## 3. 함수·클래스별 상세

### 3.1 `_NAN` (`engine.py:40`)
- `float("nan")` — 호가 없음 표기. `PaperBroker._is_valid_quote` 가 "없음"으로 본다(`paper.py:41-47`).

### 3.2 `Quote`·`Trade`·`Bar` (`:43-75`)
- 불변 값 객체. 가격은 `float`. `Quote.bid_qty/ask_qty` 는 엔진이 쓰지 않는다(`_feed_paper` 가 넘기지 않음).
- `Bar.ts` 가 봉 시작 시각이면 종가를 미리 아는 셈(미래 정보) — 호출부 책임(docstring `:67`).

### 3.3 `Event` (`:78`)
- PEP 604 유니온 별칭. `isinstance` 분기는 `_feed_paper` 에서 개별 클래스로 한다.

### 3.4 `StrategyContext` (`:81-87`)
- `oms`, `now`(현재 이벤트 시각), `last`(종목별 마지막 이벤트, 모든 타입).

### 3.5 `Strategy` (`:90-93`)
- `on_event` 만 요구. `runtime_checkable` 이 아니어서 `isinstance` 검사는 못 한다(엔진은 하지 않는다).

### 3.6 `EngineCore.__init__` (`:99-105`)
- `strategy`, `oms`, `ctx = StrategyContext(oms=oms)`, `_last_quote: dict[str, Quote]`(Trade 를 페이퍼에 먹일 때 직전 호가).

### 3.7 `start()` (`:107-110`), `end()` (`:123-126`)
- `getattr(strategy, "on_start"/"on_end", None)` 이 있으면 `ctx` 로 호출. 리플레이는 `start` 전에 `ctx.now` 를 첫 이벤트 시각으로 둔다(`replay.py:229-230`).

### 3.8 `feed(ev)` (`:112-121`)
- 단계:
  1. `ctx.now = ev.ts`, `ctx.last[ev.code] = ev`(`:114-115`).
  2. `broker = oms.broker`; `isinstance(broker, PaperBroker)` 면 `_feed_paper`(`:116-118`).
  3. `fills = oms.sync()`(`:119`) — **브로커 종류와 무관하게 매 이벤트**.
  4. `strategy.on_event(ev, ctx)`(`:120`).
  5. `fills` 반환(`:121`).
- 엣지 케이스:
  - **키움 브로커 + `fills_verified=False`**: `poll_fills` 가 `[]` 라 비용 없음.
  - **키움 브로커 + `fills_verified=True`**: 틱마다 `ka10076` REST — 조회 한도 초과 위험. docstring(`:19-23`)은 "타이머로 따로 돌리도록 배선할 것"이라 하지만 `feed` 의 `sync` 를 끌 방법이 없다(소견 1). 테스트 `test_engine.py:173` 은 "이벤트마다 sync 한 번"을 명시적으로 고정한다.
  - **전략 예외**: `sync` 는 이미 장부에 반영했지만 예외로 `fills` 가 반환되지 않는다 — 리플레이의 `fills.extend(engine.feed(ev))`(`replay.py:233`)는 그 체결을 결과 목록에서 놓친다(실행이 중단되므로 실질 영향은 작다).
  - **`sync` 의 I/O 예외**: `oms.py.md` 소견 3 — `feed` 가 예외로 끝나고 전략이 그 이벤트를 못 본다.
  - **래핑된 페이퍼 브로커**: `isinstance` 가 `PaperBroker` 하위만 인정한다. 위임 프록시로 감싸면 시세가 안 들어가 체결이 영영 안 난다(소견 2).
- 부수효과: `ctx`, 페이퍼 큐·보유, 장부·킬(`sync`), 전략 상태, 주문(전략이 낼 때).

### 3.9 `_feed_paper(broker, ev)` (`:128-146`)
- `Quote`: `_last_quote` 갱신, `on_quote(code, ts, bid, ask)`(`:129-131`).
- `Trade`: 직전 Quote 의 `bid/ask`(없으면 NaN), `last=ev.price`(`:132-138`). 직전 호가가 오래됐어도 그대로 쓴다 — 틱 리플레이는 `latency_sec>=1` 권장(`:16-18`).
- `Bar`: `bid=ask=NaN`, `last=close`(`:139-144`) — 종가 하나로만 대기 판정(보수적). 봉 안 고가·저가는 쓰지 않는다.
- 그 밖: `TypeError`(`:145-146`, `pragma: no cover`).
- 키움 브로커에서는 이 함수가 불리지 않으므로 미지 이벤트 타입도 `TypeError` 없이 전략에 전달된다.

## 4. 데이터 흐름 명세

```
웹소켓/과거 이벤트 ev
  └─ EngineCore.feed(ev)                                         engine.py:112
       ├─ ctx.now, ctx.last
       ├─ [PaperBroker] _feed_paper → broker.on_quote(...)        engine.py:128-146
       │        └─ 대기 주문 판정 → Fill 버퍼                        paper.py:156-184
       ├─ oms.sync()                                              oms.py:349
       │        └─ poll_fills → own_orders 필터 → PositionBook.apply → KillSwitch
       └─ strategy.on_event(ev, ctx)
                └─ ctx.oms.buy/sell/cancel → guards → broker.submit (재시도 없음)
  ← fills(이번 sync 결과)
```

시퀀스(실매매, `fills_verified=True`, 문서 권장 배선과 현재 코드의 차이):

```
WS 스레드: feed(q1) ─ sync() ─ poll_fills() ─ ka10076 ─ on_event
WS 스레드: feed(q2) ─ sync() ─ poll_fills() ─ ka10076 ─ on_event     ← 틱마다 REST
타이머:              sync() ─ poll_fills() ─ ka10076                  ← 문서가 권하는 추가 경로(동시 실행)
```

## 5. 상태·동시성·I/O

- 상태: `ctx.now`, `ctx.last`, `_last_quote`. 무한히 커지지 않는다(종목 수만큼).
- 잠금·스레드 없음. `feed` 와 외부 타이머 `sync` 가 겹치면 매니저·브로커 상태가 보호되지 않는다(`oms.py.md` 소견 1).
- I/O: 직접 없음. `sync`·전략·브로커를 통해 간접.

## 6. 불변 조건과 계약

| 규칙 | 위치 |
|---|---|
| 같은 전략 코드가 실매매·리플레이에서 돈다 | 브로커 분기는 `_feed_paper` 한 곳(`:117`) |
| 전략은 이번 이벤트까지의 체결이 반영된 장부를 본다 | `sync` 가 `on_event` 앞(`:119-120`) |
| 이번 이벤트에 낸 주문은 다음 시세부터 판정(미래 정보 차단) | 페이퍼 판정이 `on_event` 앞(`:117-118`) + 도착시각(`paper.py:105-106`) |
| 봉으로 낙관적 체결을 만들지 않는다 | `:139-144` |
| `fills_verified=False` 기본이면 `sync` 비용 없음 | `kiwoom_broker.py:387-388` |
| 재시도 금지·킬 비차단·토큰 | 이 파일 밖 |

## 7. 리뷰 소견

1. **[Medium] `feed` 가 `oms.sync()` 를 무조건 불러, 문서가 권하는 "타이머 동기화" 배선을 고를 수 없다** — `engine.py:119`, docstring `:19-23`, guide 117-118행.
   - 문제: `fills_verified=True` 로 켜면 웹소켓 틱마다 `ka10076` 조회가 나간다. 문서는 "시세는 `feed` 로 먹이고 체결 동기화는 타이머로 따로"라고 하지만, `feed` 에는 `sync` 를 끄는 인자가 없다. 소비 레포가 문서대로 타이머를 추가하면 틱 경로의 `sync` 는 그대로 남은 채 타이머 경로가 하나 더 생겨, 조회 한도 문제가 풀리지 않고 두 스레드의 `sync` 가 겹치는 경쟁(`oms.py.md` 소견 1: 같은 체결 이중 반영)만 생긴다.
   - 제안: `EngineCore(strategy, oms, *, sync_on_feed: bool = True)` 를 새로 두고 `False` 면 `feed` 가 `sync` 를 건너뛰고 `[]` 를 돌려주게 한다(기본값은 현재 동작·`test_engine.py:173` 그대로). docstring 의 배선 안내를 이 옵션과 매니저 잠금(또는 단일 스레드 큐) 조건으로 고친다.

2. **[Low] 페이퍼 판정 분기가 `isinstance(broker, PaperBroker)` 라 위임 래퍼에서는 조용히 체결이 안 난다** — `engine.py:117`.
   - 문제: 로깅·지연 주입 등으로 `PaperBroker` 를 감싼 프록시(상속이 아닌 위임)를 매니저에 주면 `_feed_paper` 가 불리지 않는다. 주문은 큐에 쌓이고 체결은 영원히 없으며 경고도 없다.
   - 제안: `hasattr(broker, "on_quote")` 같은 프로토콜 판정으로 바꾸거나, `EngineCore` 에 `quote_sink` 인자를 둔다. 기존 `PaperBroker`(및 하위 클래스, `test_engine.py:25` 의 `_SpyPaper`) 동작은 같다.

3. **[Info] 전략 예외 시 이미 장부에 반영된 체결이 반환되지 않는다** — `engine.py:119-121`. 호출부가 반환 목록으로 체결을 모은다면(리플레이 `replay.py:233`) 그 이벤트의 체결을 놓친다. 실매매 데몬이 `feed` 예외를 잡고 계속 돈다면 반환값 대신 장부·주문 로그를 정본으로 봐야 한다.

4. **[Info] Trade 이벤트는 직전 Quote 가 얼마나 오래됐는지 보지 않는다** — `engine.py:136-138`. 문서(`:16-18`)가 `latency_sec>=1` 로 완화를 권한다. 오래된 호가로 테이커 체결이 나는 것을 막으려면 호가 나이 상한 옵션을 둘 수 있다.

## 8. 테스트 커버리지

`tests/execution/test_engine.py`(197줄, 8개): Quote 후 ctx·전략 호출(`:59`), 훅 없는 전략(`:75`), Trade 가 직전 호가와 `last` 사용(`:91`), 호가 없는 Trade 의 NaN(`:101`), Bar 의 NaN·종가(`:109`), Bar 가 through 에서 종가 테이커 체결을 안 만듦(`:117`), 동기화 체결 반환·전략이 갱신된 장부를 봄(`:129`), 키움 브로커 위 `sync` 만 호출·이벤트마다 조회(`:173`).

간접: `tests/backtest/test_replay.py`(17개), `tests/test_vectorize_parity.py`(이벤트 값 객체).

테스트되지 않은 경로: 전략 예외 시 반환, 위임 래퍼 브로커, 타이머 `sync` 와의 동시 실행, `_feed_paper` 의 `TypeError` 분기(`pragma: no cover`).
