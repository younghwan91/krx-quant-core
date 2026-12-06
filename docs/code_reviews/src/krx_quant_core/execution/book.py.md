# `src/krx_quant_core/execution/book.py` — 심층 리뷰

> 기준 커밋 c25c58d · 212줄 · 체결로 갱신되는 포지션 장부(평단·비용 차감 실현손익·청산 원장)와 fsync JSONL journal

## 1. 역할과 위치

- 계층: `execution` 의 상태층. `OrderManager.sync` 가 체결마다 `apply` 를 부르고(`oms.py:388`), 전략은 `ctx.oms.book.position(code)` 로 읽는다(guide 예시). 리플레이 결과(`result.book`)도 이 객체다.
- 의존: `json`, `os`, `Decimal`, `pandas`(`book.py:14-23`), `costs.model.{CostModelConfig, KoreanCostModel}`(`:25`), `.events.{Fill, Holding}`(`:27`).
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:9`, `oms.py:46`.
  - `src/krx_quant_core/backtest/replay.py:29`(`PositionBook(market_of=…, cost_model=…)` `replay.py:213`).
  - 테스트: `tests/execution/test_book.py`(10개), `test_oms.py`, `test_engine.py`, `tests/backtest/test_replay.py`.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `PositionBook` | `PositionBook(*, journal=None, market_of=lambda c: "KOSPI", cost_model=None)` | — | — | 기본 비용 모델은 슬리피지 0. |
| `.apply` | `(fill: Fill) -> float` | 이 체결 실현 순손익(매수 0.0) | `ValueError`(알 수 없는 side·보유 초과 매도), `AssertionError`(아래 소견 3), `OSError`(journal) | 메모리 반영 → journal append. |
| `.position` | `(code: str) -> Holding \| None` | | — | 수량 0 이면 `None`. |
| `.positions` | `() -> dict[str, Holding]` | 수량>0 전체 | — | 새 dict. |
| `.to_frame` | `() -> pd.DataFrame` | 청산 원장(매도 fill 당 한 행) | — | 열 `_TRADE_COLUMNS`. |
| `PositionBook.load` | `classmethod (journal, **kw) -> PositionBook` | 복원된 장부 | `json.JSONDecodeError`, `KeyError`, `ValueError` | 재기록 없이 재생, 이후 append. |
| `.realized_krw` | `float` 속성 | | | 누적 실현손익. |
| `.n_round_trips` | `int` 속성 | | | 매도 fill 수(완전 청산 수 아님). |

## 3. 함수·클래스별 상세

### 3.1 `_TRADE_COLUMNS`, `_Position` (`book.py:31-43`)
- 원장 열: `code, entry_ts, exit_ts, qty, entry_price, exit_price, pnl`.
- `_Position(qty: int, avg_price: Decimal, entry_ts: datetime)` — 평단은 `Decimal` 로 들고 `Holding` 으로 낼 때만 `float`.

### 3.2 `_zero_slippage_cost_model()` (`:46-50`)
- `CostModelConfig(kospi_slippage_pct=0, kosdaq_slippage_pct=0)` — 체결가가 이미 실제 가격이라 슬리피지를 다시 빼면 이중 계산(`:7-9`). 세율·수수료는 비용 모델 기본값(정가, `costs/model.py:69-73`).

### 3.3 `__init__` (`:59-74`)
- `_journal_path`, `_market_of`, `_cost_model`, `_positions={}`, `_trades=[]`, `realized_krw=0.0`, `n_round_trips=0`. I/O 없음.

### 3.4 `apply(fill)` (`:76-81`)
- `_apply_no_journal(fill)` 로 메모리를 먼저 바꾸고, journal 이 있으면 `_write_journal(fill)`.
- 순서의 의미: 장부가 거부한 체결(`ValueError`)은 journal 에 안 남는다 → `load` 재생이 같은 예외로 깨지지 않는다. 대가로, journal 쓰기가 실패하면 메모리에는 반영됐는데 journal 에는 없는 상태가 된다(소견 1).

### 3.5 `_apply_no_journal(fill)` (`:83-88`)
- `side` 가 `"buy"`/`"sell"` 이 아니면 `ValueError("알 수 없는 매매구분: …")`.

### 3.6 `_apply_buy(fill)` (`:90-103`)
- 포지션이 없거나 수량 0 이면 새 포지션(평단=체결가, `entry_ts=fill.ts`). 아니면 `new_avg = (avg*qty + price*fill.qty) / new_qty`(Decimal), `entry_ts` 는 최초 진입 시각 유지.
- 엣지: `fill.qty <= 0` 검사가 없다 — 음수 매수 체결은 수량을 줄이고, `pos.qty + fill.qty == 0` 이면 `Decimal` 0 나눗셈(`decimal.DivisionByZero` 또는 `InvalidOperation`)이 난다. 코어 브로커는 양수만 낸다(`kiwoom_broker.py:431`, `paper.py:176-177` 은 `intent.qty` ≥ 1 — 매니저가 1주 미만을 막는다).
- 반환 0.0.

### 3.7 `_apply_sell(fill)` (`:105-153`)
- 단계:
  1. `held = pos.qty if pos else 0`; `fill.qty > held` 면 `ValueError("보유 초과 매도: …")`(`:106-111`).
  2. `assert pos is not None`(`:112`).
  3. `market = market_of(code)`, `trade_date = fill.ts.date()`(`:114-115`).
  4. 매수측 수수료 = `cost_model.commission(avg * qty)` — 평단 그대로의 notional 에 직접 적용(호가 스냅을 피하려고 `cost_of_trade` 를 거치지 않는다, `:120-125`).
  5. 매도측 = `cost_of_trade(sell_price, qty, "SELL", market, trade_date)` — 수수료+세금(`:128`).
  6. `pnl = (sell - avg) * qty - buy_cost - sell_cost.commission - sell_cost.tax`(`:129-130`).
  7. 원장 행 추가(`:133-143`), `realized_krw += pnl`, `n_round_trips += 1`(`:144-145`).
  8. 잔량 0 이면 포지션 삭제, 아니면 수량만 줄인 사본(`:147-151`).
- 엣지 케이스:
  - **부분 청산**: 평단 유지, 원장에 한 행. 매니저가 분할 손익을 합산해 킬 승패를 가른다(`oms.py:395-404`).
  - **보유 밖 매도(재시작·장부 밖 보유)**: `ValueError` → 매니저가 `unmatched_fills` 로 뺀다.
  - **`fill.qty == 0` 이고 보유 없음**: 1단계 `0 > 0` 이 거짓이라 통과하고 2단계 `assert` 가 `AssertionError` 를 낸다. 매니저는 `ValueError` 만 잡으므로 `sync` 밖으로 샌다. `python -O` 면 `assert` 가 빠져 `pos.avg_price` 에서 `AttributeError`(소견 3).
  - **`fill.qty < 0`**: 1단계 통과 → 음수 수량으로 손익 계산, 잔량이 오히려 늘어난다(코어 브로커는 내지 않음).
  - **날짜**: 거래세 스케줄은 `fill.ts.date()` 기준. 키움 체결의 `ts` 는 조회 시각이다(`kiwoom_broker.py:389`).

### 3.8 `position(code)` (`:155-160`), `positions()` (`:162-168`)
- 수량 0 포지션은 숨긴다(내부적으로 0 포지션은 `_apply_sell` 이 삭제하므로 실제로는 생기지 않는다). 평단 `float` 변환.

### 3.9 `to_frame()` (`:170-172`)
- `pd.DataFrame(self._trades, columns=_TRADE_COLUMNS)`. 매번 새 프레임.

### 3.10 `_write_journal(fill)` (`:174-188`)
- 행 `{ord_no, code, side, qty, price, ts: isoformat}` → 부모 디렉터리 생성 → append 오픈 → 한 줄 쓰기 → `flush` → `os.fsync`. 디렉터리 fsync 는 하지 않는다(파일 생성 직후 전원 차단 시 디렉터리 엔트리가 사라질 수 있으나 드묾).
- 매 체결마다 파일을 열고 닫는다 — 체결 빈도가 낮은 장중 데몬엔 충분하다.

### 3.11 `load(journal, **kw)` (`:190-212`)
- `cls(journal=None, **kw)` 로 만든 뒤 파일이 있으면 줄마다 `json.loads` → `Fill` → `_apply_no_journal`(재기록 없음) → 끝에 `_journal_path` 를 붙인다.
- 엣지 케이스:
  - **파일 없음**: 빈 장부 + 이후 그 경로로 append.
  - **마지막 줄이 잘림**(쓰기 도중 크래시): `json.loads` 가 `JSONDecodeError` 를 내 데몬이 재기동하지 못한다(소견 2).
  - **ts 형식**: `datetime.fromisoformat` — tz-aware ISO 문자열도 복원된다.
  - **재생 중 `ValueError`**: `apply` 가 성공한 체결만 journal 에 남기므로 정상 경로에선 일어나지 않는다. 사람이 journal 을 손으로 고쳤거나 `market_of`/`cost_model` 이 달라도 수량 불변식은 같다.
  - **`kw` 불일치**: 저장 때와 다른 `cost_model`/`market_of` 로 불러도 경고 없이 다른 `realized_krw` 가 나온다(journal 에 비용 설정을 기록하지 않는다).

## 4. 데이터 흐름 명세

```
broker.poll_fills() → [Fill]                                        oms.py:369
  → OrderManager.sync: own_orders 필터                                oms.py:380-385
  → PositionBook.apply(fill)                                          book.py:76
       ├─ buy : _positions[code] = (qty+, 가중평균 avg, entry_ts 유지)      book.py:90-103
       └─ sell: 보유 확인 → 비용(매수 수수료: commission(avg*qty),
                매도: cost_of_trade(… "SELL", market_of(code), date)) → pnl
                → _trades.append, realized_krw, n_round_trips, 잔량 갱신     book.py:105-153
       └─ journal: {"ord_no","code","side","qty","price","ts"} + fsync     book.py:174-188
  ← realized(float)
  → OrderManager: 분할 누적 → KillSwitch.record_realized | record_trade       oms.py:393-404

재시작: PositionBook.load(journal) → 줄마다 _apply_no_journal → 같은 상태       book.py:190-212
```

상태 표(종목 하나):

| 상태 | 이벤트 | 다음 상태 |
|---|---|---|
| 무보유 | 매수 fill q | 보유(q, 체결가, ts) |
| 보유(Q, A) | 매수 fill q, 가격 p | 보유(Q+q, (A·Q+p·q)/(Q+q), 최초 ts) |
| 보유(Q, A) | 매도 fill q<Q | 보유(Q−q, A) + 원장 한 행 |
| 보유(Q, A) | 매도 fill q=Q | 무보유 + 원장 한 행 |
| 보유(Q) 또는 무보유 | 매도 fill q>Q | 변화 없음, `ValueError` |

## 5. 상태·동시성·I/O

- 상태: `_positions`, `_trades`, `realized_krw`, `n_round_trips`. 잠금 없음 — 매니저의 단일 스레드 전제.
- 파일: journal(append, fsync). 경로 하나를 두 장부가 같이 쓰면 줄이 섞인다(코드 측 방어 없음; `InstanceLock` 이 프로세스 이중 기동을 막는 것이 유일한 방어).
- 네트워크 없음.
- 멱등성: `apply` 는 멱등이 아니다 — 같은 fill 두 번이면 두 번 반영. 중복 방지는 브로커·매니저 몫이다.

## 6. 불변 조건과 계약

| 규칙 | 위치 |
|---|---|
| 보유 초과 매도는 장부가 거부 | `:108-111` |
| 거부된 체결은 journal 에 안 남는다 | `apply` 순서 `:78-80` |
| 비용 이중 계산 금지(슬리피지 0 기본) | `:46-50` |
| 비용 기본값은 정가 | `KoreanCostModel` 기본 세율·수수료(`costs/model.py:69-73`) |
| 평단은 호가 스냅 없이 수수료 계산 | `:120-125`; 테스트 `test_book.py:81` |
| 재시도 금지·킬 비차단·`fills_verified`·토큰 | 이 파일 밖 |

## 7. 리뷰 소견

1. **[Medium] journal 쓰기 실패 시 메모리와 journal 이 갈라지고 예외가 호출부로 샌다** — `book.py:76-81`, `:184-188`, `oms.py:386-392`.
   - 문제: `_apply_no_journal` 이 메모리를 바꾼 뒤 `_write_journal` 이 `OSError`(디스크 가득·권한)를 내면, 장부에는 체결이 있고 journal 에는 없다. 다음 재시작의 `load` 는 그 체결을 모른다. 또 매니저 `sync` 는 `ValueError` 만 잡아 이 예외가 `sync` 를 끊고, 같은 폴링의 나머지 체결이 유실된다(`oms.py.md` 소견 3).
   - 제안: `apply` 가 journal 실패를 별도 예외 타입(예: `JournalWriteError(OSError)`)으로 감싸 올려 매니저가 체결 단위로 잡게 하거나, 실패한 행을 `pending_journal` 에 보관해 다음 `apply` 때 먼저 다시 쓴다(체결 재적용이 아니라 기록 재시도라 이중 주문과 무관).

2. **[Low] journal 마지막 줄이 잘리면 `load` 가 실패해 데몬이 재기동하지 못한다** — `book.py:197-201`.
   - 문제: 쓰기 도중 전원 차단·OOM kill 로 마지막 줄이 반쯤 남으면 `json.loads` 가 `JSONDecodeError` 를 낸다. fsync 는 완성된 줄의 내구성만 보장한다.
   - 제안: **마지막** 줄의 디코드 실패만 경고와 함께 건너뛰고(그 체결은 `reconcile` 로 드러난다), 중간 줄의 실패는 지금처럼 예외로 둔다.

3. **[Low] 수량 0 매도 fill 은 `ValueError` 가 아니라 `AssertionError` 를 낸다** — `book.py:108-112`.
   - 문제: 보유가 없는 종목에 `Fill(side="sell", qty=0)` 이 오면 `0 > 0` 이 거짓이라 보유 검사를 통과하고 `assert pos is not None` 이 터진다. 매니저는 `ValueError` 만 잡아 `sync` 가 끊긴다. 코어 브로커는 0 수량 체결을 내지 않으므로(키움 `delta > 0`, `kiwoom_broker.py:431`) 현재 경로로는 도달하지 않는다.
   - 제안: `_apply_no_journal` 첫머리에서 `fill.qty <= 0` 을 `ValueError("체결 수량이 0 이하: …")` 로 거부한다. 양수 입력의 결과는 그대로다.

4. **[Info] `load` 는 비용 설정 불일치를 감지하지 못한다** — `book.py:191-194`. journal 에는 체결만 있어, 다른 `cost_model`/`market_of` 로 복원하면 `realized_krw`·원장 손익이 조용히 달라진다. 필요하면 journal 첫 줄에 메타 행을 두는 새 형식을 옵션으로 둔다.

5. **[Info] 기본 `market_of` 는 모든 종목을 KOSPI 로 본다** — `book.py:63`. 현재 기본 세율은 KOSPI·KOSDAQ 모두 0.0020 이라(`costs/model.py:69-72`) 결과가 같지만, 세율 스케줄이 갈라지는 날짜의 체결이나 슬리피지를 켠 비용 모델에선 KOSDAQ 종목 손익이 틀린다. 소비 레포는 `market_of` 를 명시해야 한다.

6. **[Info] `n_round_trips` 는 매도 fill 수다** — `book.py:72-74`, `:145`. 이름과 달리 왕복 수가 아니다(docstring 이 명시). 통계에 쓸 때 주의.

## 8. 테스트 커버리지

`tests/execution/test_book.py`(233줄, 10개): 평단 가중평균(`:33`), 부분 매도 손익 = 비용 모델(`:45`), 비호가 평단 수수료 비스냅(`:81`), 전량 청산 후 새 포지션(`:127`), 종목 격리(`:149`), 보유 초과·무보유 매도 `ValueError`(`:166`, `:174`), journal 재생 동일 상태(`:181`), 부모 디렉터리 생성(`:205`), 원장 행 수 = 매도 수(`:215`).

간접: `test_oms.py:323`(장부 거부 체결이 배치를 깨지 않음), `:369`(분할 청산 킬 집계).

테스트되지 않은 경로: journal 쓰기 실패, 잘린 마지막 줄, 0·음수 수량 fill, 알 수 없는 `side`, 다른 비용 설정으로 `load`.
