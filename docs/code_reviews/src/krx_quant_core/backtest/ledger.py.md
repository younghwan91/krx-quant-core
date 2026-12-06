# `src/krx_quant_core/backtest/ledger.py` — 심층 리뷰

> 기준 커밋 c25c58d · 262줄 · 트레이드 원장(`Trade`·`TradeResult`), 비용 차감, daytrade-it 산식 그대로의 성과지표(`PerformanceMetrics`)

## 1. 역할과 위치

`performance_metrics` 는 daytrade-it `application/handlers/backtest.py` `BacktestHandler._calculate_metrics` 의 산식을 **그대로** 옮겼고, 반환형의
필드·반올림 자릿수·`Decimal` 타입도 daytrade `BacktestMetrics` 와 같다(`ledger.py:1-7`) — 대시보드·MCP 도구가 그 모양을 이미 읽고 있다.
보존한 관례(`:9-19`): 달력일 기준 연환산(`days/365.25`), 무위험수익률 차감 없는 Sharpe/Sortino(`mean·252/(stdev·√252)`, `statistics.stdev` ddof=1),
Sortino 하방편차 = 음수 수익률의 표본표준편차(0 기준 semideviation 아님, 2개 미만이면 전체 표준편차), 손실 없으면 profit_factor 999 캡, MDD 금액 =
`max_dd × initial_capital`, 무승부는 승·패 아님이지만 분모에 포함.

사용처: `backtest/__init__.py:16` 재수출. src 안 다른 호출자 없음(소비 레포가 직접). 테스트 `tests/backtest/test_backtest_ledger.py`.
이름 주의: `execution.Trade` 는 시세 체결 틱, `backtest.Trade` 는 청산 원장 한 행(guide `docs/guide.md:121-122`).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `Trade` | frozen dataclass(`code, side, entry_ts, entry_price, exit_ts, exit_price, qty, market="KOSPI"`) + `closed`, `gross_pnl`, `gross_return` | — | — | |
| `TradeResult` | frozen dataclass(`trade, gross_pnl, cost, pnl, pnl_pct`) + `entry_ts`, `exit_ts` | — | — | |
| `apply_costs` | `(trades: Iterable[Trade], cost_fn: Callable[[Trade], float]) -> list[TradeResult]` | | `cost_fn` 의 예외, `float()` 변환 오류 | |
| `PerformanceMetrics` | frozen dataclass 17필드(Decimal 14 + int 3) | — | — | daytrade `BacktestMetrics` 와 같은 모양 |
| `performance_metrics` | `(trades, equity_curve, initial_capital, *, start_date, end_date) -> PerformanceMetrics` | | `decimal.DivisionByZero`/`InvalidOperation`(자본 0), `OverflowError`(소견 4), `KeyError`(equity 키) | |
| `Side` | `Literal["long","short"]` | | | 모듈 비공개 이름(`__all__` 밖) |
| `_dec`, `_ts` | 사적 | | | |

`__all__`(`ledger.py:31-37`) 5개, 전부 `backtest` 재수출.

## 3. 함수·클래스별 상세

### `Trade` — `ledger.py:42-77`

- `side` 는 포지션 방향(`long`/`short`), 주문 방향이 아니다. `market` 은 비용 함수가 KOSPI/KOSDAQ 세율을 고르도록 실어 나른다(`:44-48`).
- `closed`(`:59-61`): `exit_ts` 와 `exit_price` 가 둘 다 None 아님.
- `gross_pnl`(`:63-69`): 미청산 0.0; 아니면 `(exit − entry)·qty·sign`, `sign = 1`(long) / `−1`(그 밖 — `side` 오타도 short 취급).
- `gross_return`(`:71-77`): 미청산이거나 `entry_price` 가 falsy(0, 0.0)면 0.0; 아니면 `(exit − entry)/entry·sign`. `entry_price` 가 nan 이면 truthy 라 nan.
- `side` 검증 없음 — `"LONG"` 같은 값은 조용히 short 로 계산된다(소견 2).
- frozen → 해시 가능(필드가 모두 해시 가능할 때).

### `TradeResult` — `ledger.py:80-96`

`pnl = gross_pnl − cost`(원). `entry_ts`/`exit_ts` 는 `trade` 에서 위임 — `performance_metrics` 의 `_ts` 가 이 속성을 읽는다.

### `apply_costs(trades, cost_fn)` — `ledger.py:99-114`

1. 미청산은 `cost_fn` 을 부르지 않고 `TradeResult(t, 0, 0, 0, 0)`(`:108-110`) — 안 판 것에 매도세를 물리지 않는다.
2. 청산은 `gross = t.gross_pnl`, `cost = float(cost_fn(t))`, `pnl = gross − cost`, `pnl_pct = t.gross_return`(**비용 전** 수익률, daytrade 관례)(`:111-113`).
- `cost_fn` 은 왕복 총비용(원)을 돌려줘야 한다 — 비용 모델은 여기서 정하지 않는다(`:102`).
- 순서 보존, O(N).

### `PerformanceMetrics` — `ledger.py:117-137`

필드: `total_return`(원), `total_return_pct`, `annualized_return`, `sharpe_ratio`, `sortino_ratio`, `max_drawdown`(원), `max_drawdown_pct`, `win_rate`,
`profit_factor`, `total_trades`, `winning_trades`, `losing_trades`, `avg_win`, `avg_loss`, `avg_trade_duration_hours`, `best_trade`, `worst_trade`.
`total_trades` 등 셋은 int, 나머지는 Decimal(단, 소견 1의 예외).

### `_dec(x)` — `ledger.py:140-143`

Decimal 이면 그대로, 아니면 `Decimal(str(x))` — float 를 str 경유로 바꿔 `0.1 → Decimal("0.1")`(이진 표현 오차를 가져오지 않음). Decimal 합산을 유지해
반올림 경계가 흔들리지 않게 한다(`:141-142`). nan float 는 `Decimal("nan")` 이 되고 이후 비교(`> 0`)에서 `InvalidOperation` 을 낼 수 있다.

### `_ts(t, which)` — `ledger.py:146-151`

`{which}_ts` 속성, 없거나 None 이면 `{which}_date`(daytrade `BacktestTrade` 호환). 둘 다 없으면 None.

### `performance_metrics(trades, equity_curve, initial_capital, *, start_date, end_date)` — `ledger.py:154-262`

1. `trades` 가 비면 전부 0(Decimal "0", int 0) — `profit_factor` 도 **0**(`:172-181`).
2. `initial_capital` → Decimal(`:182`).
3. `closed` = 청산 시각이 있는 트레이드(`:184`). `pnl_of[id(t)] = _dec(t.pnl)`(`:185`) — 객체 id 로 메모(같은 객체가 두 번 들어 있으면 두 번 센다 — 원본과 같음).
4. `winning` = pnl > 0, `losing` = pnl < 0(`:186-187`). 0 은 둘 다 아님.
5. `total_pnl = Σ pnl`(Decimal; **`closed` 가 비면 int 0**), `total_return_pct = total_pnl / initial_capital`(`:189-190`).
6. `days = (end − start).days`(일 단위 절삭), `years = days/365.25`(`:192-193`).
7. `years > 0` 이고 `total_return_pct > −1` 이면 `annualized = (1 + float(pct))**(1/years) − 1`, 아니면 0(`:195-198`).
8. `win_rate = len(winning)/len(closed)`(`:200`).
9. `gross_profit = Σ win`, `gross_loss = |Σ loss|`, `profit_factor = gp/gl` 또는 `Decimal("inf")`(`:202-204`).
10. `avg_win`, `avg_loss`(Decimal)(`:206-207`).
11. `max_dd = max(e["drawdown"])`(곡선이 비면 0), `max_dd_value = max_dd × float(initial_capital)`(`:209-210`).
12. 보유 시간(시간 단위) 평균 — `entry`·`exit` 둘 다 있을 때만(`:212-217`).
13. `best`/`worst` = float pnl 최대·최소(`:219-221`).
14. Sharpe/Sortino(`:223-238`): 곡선 점이 2개 이상이면 연속 점 `prev > 0` 인 것만 `(curr − prev)/prev` 수익률. 수익률이 있으면 평균·표본표준편차(1개면 std=1).
    `sharpe = avg·252/(std·√252)`(std>0), 음수 수익률 2개 이상이면 그들의 stdev, 아니면 전체 std 로 Sortino.
15. 반올림 후 Decimal 화: 수익률·비율 4자리, Sharpe/Sortino 2자리, 금액 2자리, 보유시간 1자리, PF 는 inf → 999(`:240-262`).
- 엣지:
  - **빈 리스트(PF 0)** 와 **전부 미청산·전부 무승부(PF 999)** 가 다른 값을 낸다(`:174-181` vs `:203-204,249-253`).
  - `closed` 가 비면 `total_return` 이 int 0(Decimal 아님, 소견 1).
  - `initial_capital == 0` → Decimal 나눗셈에서 `DivisionByZero`(분자 0 이면 `InvalidOperation`).
  - `(end − start)` 가 1일 미만이면 `days=0` → 연환산 0.
  - equity 의 `equity`/`drawdown` 이 Decimal 이면 `max_dd × float(...)`(`:210`)·`avg_return × 252 / (std × 252**0.5)`(`:235`)에서 Decimal×float `TypeError`.
    docstring(`:168`)은 float 를 전제한다.
  - `drawdown` 은 양수 비율로 기록돼 있어야 한다(`max` 를 취하므로 음수 관례면 MDD 가 0 근처가 된다).
- 복잡도 O(N + E).

## 4. 데이터 흐름 명세

```
Trade(code, side, entry_ts/price, exit_ts/price, qty, market)
  └─ apply_costs(cost_fn: Trade → 원) → TradeResult(gross_pnl, cost, pnl = gross − cost, pnl_pct = 비용 전 수익률)
        │  (또는 daytrade BacktestTrade: pnl Decimal, entry_date/exit_date)
        ▼
performance_metrics(trades, equity_curve[{equity: float, drawdown: float(양수 비율)}], initial_capital, start_date, end_date)
  ├─ trade 축: Σpnl(Decimal) → total_return, total_return_pct, annualized(달력일), win_rate, PF, avg_win/loss, best/worst, 보유시간
  └─ equity 축: 일간 수익률 → Sharpe, Sortino (rf 없음, ×√252), max_dd → MDD%, MDD 원(= max_dd × 초기자본)
  └─> PerformanceMetrics(Decimal 반올림: 4/2/2/1 자리)
하류: daytrade-it 대시보드·MCP 도구(같은 모양), 소비 레포 비교 테스트
```

## 5. 상태·동시성·I/O

없음. 순수 함수. `statistics` 모듈 사용(전역 상태 없음).

## 6. 불변 조건과 계약

- daytrade `_calculate_metrics` 와 **수치 동일**(필드·반올림·타입). 관례(무위험 차감 없음, 달력일, 999 캡 등)는 고치지 않고 보존 — 바꾸면 기존 수치가 조용히 바뀐다.
- float 입력과 Decimal 입력이 같은 결과(`test_float_inputs_match_decimal_inputs`) — `_dec` 의 str 경유가 그 근거.
- 미청산은 비용·지표에서 빠진다.

## 7. 리뷰 소견

1. [Low] `total_return` 이 int 0 으로 나오는 경로 — `ledger.py:189,241`. `trades` 가 비어 있지 않지만 전부 미청산이면 `sum(빈 제너레이터)` 가 int 0 이라
   `PerformanceMetrics.total_return` 이 Decimal 이 아니다(`total_return_pct` 는 `0 / Decimal` 이라 Decimal). `str()`/JSON 직렬화에서 `"0"` vs `"0"` 은 같지만
   `isinstance(..., Decimal)` 검사나 `.quantize()` 호출은 실패한다. 제안: `sum(..., Decimal("0"))` — 값은 같고 타입만 맞춘다(daytrade 원본이 같은 동작인지
   대조 후).
2. [Low] `side` 오타가 조용히 short — `ledger.py:68,76`. `sign = 1.0 if side == "long" else −1.0` 이라 `"LONG"`, `"buy"` 등은 short 로 계산된다. `Literal`
   힌트는 런타임 검사가 아니다. 제안: `__post_init__` 에서 `side not in ("long", "short")` 면 `ValueError`(유효 입력 불변).
3. [Low] 빈 입력과 전부 미청산의 `profit_factor` 불일치 — `ledger.py:177` vs `:204,249-253`. 빈 리스트는 0, 미청산만 있거나 무승부만 있으면 999.
   "손실 트레이드가 없으면 999" 관례(`:16`)를 문자 그대로 적용한 결과지만, 999 가 "손실 없이 이긴 전략"으로 읽혀 대시보드 정렬 상위로 올라갈 수 있다.
   daytrade 원본 동작이면 보존하고 docstring 의 관례 목록에 "청산 0건이어도 999" 를 추가.
4. [Info] 짧은 기간 큰 수익의 연환산 `OverflowError` — `ledger.py:196`. `years` 가 매우 작고(`days=1` → 지수 365.25) `1 + pct` 가 크면 파이썬 float 거듭제곱이
   `OverflowError` 를 던진다(예: 하루 +600% 이면 `7**365.25` ≈ 1e308 초과). 현실적 입력에서는 드물다. 원본 보존 대상이므로 docstring 언급 정도.

## 8. 테스트 커버리지

- `tests/backtest/test_backtest_ledger.py`
  - `:38` long/short `gross_pnl`, `:45` frozen.
  - `:50` 비용 차감·미청산 건너뜀(`cost_fn` 미호출).
  - `:67` 빈 트레이드 전부 0.
  - `:74-122` daytrade 모양 객체(`entry_date/exit_date`, Decimal pnl)로 손계산 대조.
  - `:125` 손실 없으면 PF 999, `:132` Sortino 대체(음수 1개), `:140` float == Decimal 입력, `:151` 자본 초과 손실 시 연환산 0.
- 미검증: 전부 미청산(`total_return` 타입), `side` 오타, 자본 0, Decimal equity, 1일 미만 기간.
