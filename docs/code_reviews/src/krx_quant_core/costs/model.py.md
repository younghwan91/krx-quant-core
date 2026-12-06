# `src/krx_quant_core/costs/model.py` — 심층 리뷰

> 기준 커밋 c25c58d · 205줄 · 한국 주식 거래비용 모델. `Decimal` API `KoreanCostModel`(세금+수수료+슬리피지, daytrade-it 이식)과 리서치용 float 헬퍼 `round_trip_cost`.

## 1. 역할과 위치

- 비용층의 체결 단위 모델. 백테스트와 모의 브로커가 **같은 숫자**를 쓰도록 daytrade-it `domain/services/cost_model.py` 의 `Decimal` API 를 메서드 이름·기본값·틱 반올림까지 그대로 옮겼다(`model.py:5-7`). 달라진 점은 두 가지: 시장 인자를 `Market.parse` 로 받는 것, 세율 `None` 이면 일자별 스케줄(`:9-14`).
- 기본값 신뢰도(`:18-23`): 수수료 0.015% 는 자리표시값, 슬리피지 KOSPI 0.05%/KOSDAQ 0.15% 는 미보정 평탄값, 세율은 2차 출처 위주.
- scalp-it 에 흩어진 상수(0.0023, 0.0034, 0.0064, 0.0094)와의 관계를 docstring 에 해부해 두었다(`:25-39`) — 값은 바꾸지 않는다.
- 의존: `costs.tax`(`:49`), `market.codes.Market`(`:50`), `market.session.now_kst`(`:51`), `market.ticks.round_to_tick`(`:52`).
- 사용처(src): `costs/impact.py:34`(`DEFAULT_COMMISSION_RATE`), `backtest/replay.py:28`(`KoreanCostModel`), `execution/book.py:25,46-48,125,128`(슬리피지 0 모델로 `commission`·`cost_of_trade`), `backtest/lob/sim.py:25`(`round_trip_cost`), `costs/__init__.py:9-19`.

## 2. 공개 API 표

`__all__` (`:54-64`) 9개.

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DEFAULT_KOSPI_TAX_RATE` | `Decimal("0.0020")` (`:70`) | | | 2026 개정 세율, 명시 고정 |
| `DEFAULT_KOSDAQ_TAX_RATE` | `Decimal("0.0020")` (`:72`) | | | |
| `DEFAULT_COMMISSION_RATE` | `Decimal("0.00015")` (`:74`) | | | 매수·매도 양쪽 |
| `DEFAULT_KOSPI_SLIPPAGE_PCT` | `Decimal("0.0005")` (`:76`) | | | KONEX 도 이 값 |
| `DEFAULT_KOSDAQ_SLIPPAGE_PCT` | `Decimal("0.0015")` (`:78`) | | | |
| `CostModelConfig` | frozen dataclass (`:81-95`) | | | 세율 `None` = 스케줄 |
| `TradeCost` | frozen dataclass `(fill_price, commission, tax)` (`:98-114`) | | | `.total_cost` |
| `KoreanCostModel` | `(config: CostModelConfig | None = None)` (`:117-121`) | | | |
| `.apply_slippage` | `(price: Decimal, side: str, market=KOSPI) -> Decimal` (`:146`) | 틱 **내림**된 체결가 | `ValueError`(시장) | |
| `.commission` | `(notional: Decimal) -> Decimal` (`:159`) | | | `max(…, min_commission)` |
| `.transaction_tax` | `(notional, side, market=KOSPI, trade_date=None) -> Decimal` (`:163`) | | `ValueError`(시장) | 매도만 |
| `.cost_of_trade` | `(price, quantity, side, market=KOSPI, trade_date=None) -> TradeCost` (`:175`) | | | |
| `round_trip_cost` | `(on: date, market, *, commission_rate=0.00015, slippage_one_way=0.0) -> float` (`:193`) | 왕복 비용률 | `ValueError`/`TypeError`(tax 경유) | |
| `_SELL` | `"SELL"` (`:67`) | | | private |

## 3. 함수·클래스별 상세

### 3.1 `CostModelConfig` (`:81-95`)
- 필드: `kospi_tax_rate`/`kosdaq_tax_rate: Decimal | None`(기본 0.0020), `commission_rate`(0.00015), `min_commission`(`Decimal("0")`, `default_factory`), `kospi_slippage_pct`(0.0005), `kosdaq_slippage_pct`(0.0015). 모든 비율은 분수.
- KONEX 는 KOSPI 쪽 필드를 쓴다(daytrade 동작 보존) — 단 `kospi_tax_rate=None` 이면 스케줄상 KONEX(=KOSDAQ) 세율(`:85-87`).
- 검증 없음: 음수 비율·`float` 값도 받아들인다(float 이면 `Decimal * float` 에서 `TypeError`).

### 3.2 `TradeCost` (`:98-114`)
- `fill_price` 는 불리한 방향 슬리피지가 이미 반영된 가격, 수수료·세금은 **슬리피지 반영 후** 대금에 붙는다(`:101-104`). `total_cost = commission + tax` (`:112-114`) — 슬리피지는 포함하지 않는다.

### 3.3 `KoreanCostModel.__init__` / `config` (`:120-125`)
- `config or CostModelConfig()` — dataclass 인스턴스는 항상 참이므로 사실상 `None` 검사.

### 3.4 `_slippage_pct(market)` (`:127-132`)
- `Market.parse(market) is KOSDAQ` 이면 KOSDAQ 값, 아니면(KOSPI·KONEX) KOSPI 값. KONEX 는 데이터 없는 확인 안 된 기본값(`:130-131`). 모르는 시장 → `ValueError`.

### 3.5 `_tax_rate(market, trade_date)` (`:134-144`)
- 단계: `Market.parse` (`:135`); KOSDAQ 이면 `kosdaq_tax_rate`, 아니면 `kospi_tax_rate` (`:136-138`); 설정값이 `None` 이 아니면 그대로(`:139-140`) — **이때 `trade_date` 는 무시된다**; `None` 이면 `trade_date` 또는 `now_kst().date()` 로 `tax_rate(on, m).total` (`:143-144`).
- 엣지: 기본 설정으로 2025년 매도를 계산해도 0.20%(`tests/costs/test_cost_model.py:67-74` 가 의도로 고정). 실시간 모의매매는 날짜 없이 오늘 세율(`:141-142`).

### 3.6 `apply_slippage(price, side, market=KOSPI)` (`:146-157`)
- 단계: `slip = price * pct` (`:155`); `side.upper() == "SELL"` 이면 `price - slip`, **그 밖의 모든 값은 매수로 보고** `price + slip` (`:156`); `round_to_tick(raw)` — 정본 `kiwoom_client.round_to_tick` 은 **내림**(`:157`).
- 출력: 유효 호가 `Decimal`.
- 엣지:
  - 매수 슬리피지가 틱보다 작으면 내림으로 사라진다(`:150-151` 이 `>=` 를 불변식으로 명시). `price` 자체가 유효 호가가 아니면(평단가 등) 매수 체결가가 **입력가보다 낮아질** 수 있다 — `execution/book.py:120-124` 가 이 때문에 매수 수수료는 `cost_of_trade` 를 거치지 않는다고 주석으로 밝힌다.
  - `price <= 0` → 정본이 `ValueError`. `price` 가 `float` 이면 `float * Decimal` 에서 `TypeError`.
  - `side` 가 `"S"`, `"매도"`, `"2"`(Kiwoom 매도 구분 코드), `"SELL "`(공백) 등이면 매수 취급(소견 1).

### 3.7 `commission(notional)` (`:159-161`)
- `max(notional * commission_rate, min_commission)`. 기본 `min_commission=0` 이라 수량 0 이면 0(`tests/costs/test_cost_model.py:215`). `min_commission>0` 이면 수량 0 체결에도 최소 수수료가 붙는다(소견 4).

### 3.8 `transaction_tax(notional, side, market, trade_date)` (`:163-173`)
- `side.upper() != "SELL"` 이면 `Decimal("0")` (`:171-172`), 아니면 `notional * _tax_rate(...)` (`:173`). 매수의 시장 인자는 검증하지 않는다(모르는 시장이어도 매수면 0).

### 3.9 `cost_of_trade(price, quantity, side, market, trade_date)` (`:175-190`)
- 단계: `fill_price = apply_slippage(...)` (`:184`) → `notional = fill_price * quantity` (`:185`) → `TradeCost(fill_price, commission(notional), transaction_tax(notional, side, market, trade_date))` (`:186-190`).
- 결과는 반올림하지 않은 `Decimal`(원 미만 포함). 실제 브로커의 원 단위 절사 규칙은 모델링하지 않는다.

### 3.10 `round_trip_cost(on, market, *, commission_rate=0.00015, slippage_one_way=0.0)` (`:193-205`)
- `2 * commission_rate + sell_tax_rate(on, market) + 2 * slippage_one_way` (`:205`). 매도 대금 = 매수 대금 근사(`:202-203`). `on` 은 **매도일**.
- 예: 2026-01-01 이후 KOSDAQ → `0.0003 + 0.002 = 0.0023`(scalp 상수와 일치, `tests/costs/test_cost_model.py:241`).
- 기본 수수료가 float 리터럴 `0.00015` 로 `DEFAULT_COMMISSION_RATE` 와 **따로** 적혀 있다(소견 3).

## 4. 데이터 흐름 명세

```
price(Decimal 원), side("BUY"/"SELL"), market ─→ apply_slippage ─(×(1±pct), round_to_tick 내림)─→ fill_price (Decimal 원, 유효 호가)
fill_price × quantity(Decimal 주) ─→ notional (Decimal 원)
   ├→ commission ─→ max(notional·rate, min) (Decimal 원)
   └→ transaction_tax ─(SELL 만)─ _tax_rate ─(config 고정값 | tax.tax_rate(trade_date|오늘 KST).total)─→ Decimal 원
→ TradeCost(fill_price, commission, tax)  ─→ backtest.replay 손익, execution.book 실현손익

on(date), market ─→ round_trip_cost ─→ float 분수(왕복) ─→ backtest.lob.sim 의 cost 기본값, 연구 스크립트(수익률에서 차감)
```

단위: `KoreanCostModel` 은 원(KRW) `Decimal`, `round_trip_cost` 는 대금 대비 float 분수.

## 5. 상태·동시성·I/O

- 인스턴스 상태는 불변 config 하나. 스레드 안전.
- `_tax_rate` 는 `trade_date=None` 이고 세율이 `None` 일 때 **시스템 시계**를 읽는다(`now_kst`). 같은 입력이라도 날짜가 바뀌면 결과가 바뀐다(실시간 경로의 의도된 동작).

## 6. 불변 조건과 계약

- **daytrade-it 과 한 원도 다르지 않게**: 메서드 이름, 기본값(세율 0.0020 명시, 수수료 0.00015, 슬리피지 0.0005/0.0015), 틱 내림, 세금·수수료가 슬리피지 후 대금 기준(`tests/costs/test_cost_model.py:33` `test_defaults_unchanged_from_daytrade`).
- 기본 세율은 명시 고정값이다 — 스케줄을 쓰려면 `None` 으로 opt-in(`:12-14`). 기본을 스케줄로 바꾸면 기존 호출부 숫자가 바뀐다.
- 비용 기본값은 정가(할인·리베이트 불포함, CLAUDE.md).
- scalp-it 상수(0.0023 등)는 `round_trip_cost` 로 재현 가능해야 한다(`:28-31`).

## 7. 리뷰 소견

1. **[Medium] `side` 를 검증하지 않아 "SELL" 이 아닌 모든 값이 매수가 된다** — `model.py:156,171`. 트리거: `cost_of_trade(p, q, side="S", …)` 또는 Kiwoom 주문 구분 코드 `"2"`, 앞뒤 공백 `"SELL "` → 매수로 처리되어 **세금 0**, 슬리피지가 위로 붙는다. 백테스트가 조용히 낙관적이 된다. 같은 패키지의 `costs.impact.trade_cost_bp` 는 `BUY`/`SELL` 외 값을 `ValueError` 로 막는다(`impact.py:144-147`) — 두 비용 API 의 계약이 다르다. 제안: `s = side.strip().upper(); if s not in ("BUY", "SELL"): raise ValueError`. 정상 입력(`"BUY"`/`"SELL"`, 대소문자 무관)의 출력은 불변이라 수치 동일성 계약과 충돌하지 않는다.
2. **[Low] 기본 설정은 `trade_date` 를 받아도 무시한다** — `model.py:139-140`. 트리거: 백테스트가 `cost_of_trade(..., trade_date=date(2025,5,1))` 를 넘기면 "과거 세율이 적용되겠지" 라고 기대하지만 기본 `CostModelConfig()` 는 0.20% 를 쓴다(2025년 실제 0.15%, KOSPI 2024 0.18%). 의도된 daytrade 호환이고 테스트로 고정돼 있으나(`tests/costs/test_cost_model.py:67`), API 표면에서 드러나지 않는다. 제안: 세율이 고정값인데 `trade_date` 가 주어지면 `warnings.warn` 한 번, 혹은 docstring 의 `transaction_tax`/`cost_of_trade` 에 명시. 숫자는 그대로 둔다.
3. **[Low] `round_trip_cost` 기본 수수료가 상수와 이중 정의** — `model.py:197` vs `:74`. `DEFAULT_COMMISSION_RATE` 를 바꿔도 `round_trip_cost` 기본값(float `0.00015`)과 `costs.impact` 의 수수료(`impact.py:160`, 상수 사용)가 갈라진다. 제안: `commission_rate: float = float(DEFAULT_COMMISSION_RATE)` (값 동일 — `float(Decimal("0.00015")) == 0.00015`).
4. **[Info] `min_commission` 이 수량 0 체결에도 붙는다** — `model.py:161`. 기본 0 이라 현재 영향 없음. 최소 수수료를 켜는 소비자는 0 수량 경로(`tests/costs/test_cost_model.py:215`)에서 0 이 아닌 수수료를 보게 된다. 원본 동작이면 docstring 에 적는다.
5. **[Info] 비유효 호가 매수가 입력가 아래로 체결될 수 있다** — `model.py:157`. `apply_slippage(Decimal("50050"), "BUY")`(100원 틱 구간) → `50050·1.0005=50075.025` → 내림 `50000`. "불리한 방향" 이라는 docstring 과 반대가 된다. 호출부가 유효 호가를 넘긴다는 전제가 문서에 없다 — `execution/book.py:120-124` 는 이 함정을 알고 우회한다. 제안: docstring 에 "`price` 는 유효 호가여야 한다" 전제를 명시.

## 8. 테스트 커버리지

- `tests/costs/test_cost_model.py` — daytrade 기본값(`:33`), 세금(매수 0·매도 0.20%·대소문자·고정 기본값의 날짜 무시, `:41-74`), 일자별 스케줄(`:76-115`, KONEX 포함), 수수료·최소 수수료(`:117-129`), 슬리피지 방향·시장·KONEX·모르는 시장(`:131-163`), 체결 내역(`:165-194`), 설정 override(`:196`), 수량 0(`:215`), daytrade `Exchange` 통과(`:222`), `round_trip_cost` 구성·0.0023 재현(`:232,241`).
- 간접: `tests/backtest/test_replay.py`, `tests/execution/test_book.py`, `tests/backtest/lob/test_lob_grid_golden.py`(`round_trip_cost`).
- 미검증: 알 수 없는 `side` 값, 비유효 호가 입력의 매수 체결가, `min_commission>0` 과 수량 0 조합.
