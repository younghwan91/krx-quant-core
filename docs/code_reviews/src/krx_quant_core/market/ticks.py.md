# `src/krx_quant_core/market/ticks.py` — 심층 리뷰

> 기준 커밋 c25c58d · 160줄 · KRX 호가단위 파생 연산. 표 자체는 `kiwoom_client.tick_size` 정본을 쓰고, 여기서는 `Decimal` 계열(주문가)과 `float/int` 계열(실시간·연구) 두 갈래 API 와 import 시 정본 대조를 둔다.

## 1. 역할과 위치

- 시장 규칙층. 호가단위 표의 정본은 `kiwoom-client` 다(CLAUDE.md "호가단위 표의 정본은 kiwoom-client 다 — 여기서 다시 정의하지 않는다", `ticks.py:3-6`).
- 외부 의존: `kiwoom_client.tick_size` 의 공개 함수 `round_to_tick, tick_size, ticks_in` (`:27`)과 **private** `_TICK_BANDS`, `_TOP_TICK` (`:56-58`). 정본 표(설치본 `kiwoom_client/tick_size.py:37-45`): `<2,000 → 1`, `<5,000 → 5`, `<20,000 → 10`, `<50,000 → 50`, `<200,000 → 100`, `<500,000 → 500`, 이상 `1,000`.
- 사용처(src): `market/limits.py:21`(`tick_size_int`), `costs/model.py:52`(`round_to_tick`), `data/daily.py:49` → `:330,432`(`tick_size_array`, ETF 분기 포함), `backtest/lob/ticks.py:19`(`ETF_TICK_BANDS`, `tick_size`), `market/__init__.py:23-33`, `scripts/make_hero.py:27`(`_BOUNDS`, `tick_size_int`).

## 2. 공개 API 표

`__all__` (`:30-42`) 11개.

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `KRX_LOT_SIZE` | `1` (`:46`) | int | — | 매매단위 1주 |
| `ETF_TICK_BANDS` | `((2000.0,), (1, 5))` (`:73`) | tuple | — | 정본에 없는 로컬 표 |
| `tick_size` | `kiwoom_client` 재수출 `(price) -> Decimal` | Decimal | `ValueError`(≤0), `InvalidOperation`(NaN) | |
| `round_to_tick` | `kiwoom_client` 재수출 `(price) -> Decimal` | 틱 **내림** | 같은 | |
| `ticks_in` | `kiwoom_client` 재수출 `(width, price) -> Decimal` | 반올림 없는 틱 수 | 같은 | |
| `round_to_tick_up` | `(price: Decimal|int|float) -> Decimal` (`:76`) | 틱 올림 | `ValueError`(≤0) | |
| `is_tick_valid` | `(price) -> bool` (`:87`) | bool | `InvalidOperation`(NaN) | 양수 + 틱 배수 |
| `shift_ticks` | `(price, n: int) -> Decimal` (`:95`) | n틱 이동 호가 | `ValueError` | 밴드 경계를 한 칸씩 |
| `tick_size_int` | `(price: float) -> int` (`:123`) | int | NaN 이면 `InvalidOperation` | `≤0 → 1` |
| `tick_size_array` | `(prices, *, etf=False) -> NDArray[float64]` (`:140`) | float 배열 | — | `≤0`·NaN → NaN |
| `ticks_in_float` | `(width: float, price: float) -> float` (`:154`) | float | NaN 가격이면 예외 | |
| `_load_bands` / `_BOUNDS` / `_TICKS` / `_Num` | private (`:51`, `:69`, `:48`) | | `RuntimeError`(표 표류) | |

## 3. 함수·클래스별 상세

### 3.1 `_load_bands()` (`:51-64`) — import 시 실행 (`:69`)
- 목적: 정본 `Decimal` 표를 float 경계·int 틱 튜플로 옮기고, 경계마다 정본 함수와 대조해 표류를 import 실패로 드러낸다.
- 단계:
  1. `importlib.import_module("kiwoom_client.tick_size")` (`:56`).
  2. `bounds = (2000.0, 5000.0, 20000.0, 50000.0, 200000.0, 500000.0)` (`:57`), `ticks = (1,5,10,50,100,500,1000)` (`:58`, `_TOP_TICK` 을 끝에 붙임).
  3. 각 경계 `b` 에서 `b-1, b-0.5, b, b+0.5` 네 점(`:60`)에 대해 `ticks[bisect_right(bounds, p)]` 와 `int(tick_size(p))` 가 다르면 `RuntimeError` (`:61-63`).
- 출력: `(_BOUNDS, _TICKS)`.
- 엣지: `kiwoom_client` 가 private 이름을 바꾸면 `AttributeError` 로 import 실패(메시지가 "표류" 와 무관, 소견 3). 경계 사이 내부 값은 대조하지 않지만 구간 상수 표라 경계 대조로 충분하다.
- 복잡도 O(B²·log B) (B=6) — 무시 가능. 부수효과: 모듈 import 실패 가능.

### 3.2 `round_to_tick_up(price)` (`:76-84`)
- 단계: `Decimal(str(price))` (`:82`) → `tick_size(p)` (`:83`) → `(p / tick).to_integral_value(ROUND_CEILING) * tick` (`:84`).
- 엣지: 올린 결과가 윗 밴드로 넘어가도(1,999.5 → 2,000) 경계가 윗 틱의 배수라 유효(`:79-80`). `price <= 0` → `ValueError`(정본). float 입력은 `str()` 표현을 거쳐 `1999.9999999999998` 같은 값도 그대로 올림.

### 3.3 `is_tick_valid(price)` (`:87-92`)
- 단계: `Decimal(str(price))`; `<= 0` 이면 False (`:90-91`); `p % tick_size(p) == 0` (`:92`).
- 엣지: 소수(`1.5`)·1 미만 양수 → False. NaN → `Decimal('NaN') <= 0` 에서 `InvalidOperation`. `inf` → `Infinity % 1000` 이 `InvalidOperation`.

### 3.4 `shift_ticks(price, n)` (`:95-120`)
- 목적: 유효 호가에서 n 틱 위/아래. 경계에서 틱이 바뀌는 것을 한 칸씩 반영(2,000 아래 한 칸 = 1,999, `:98-100`).
- 단계:
  1. `Decimal(str(price))`, 유효 호가가 아니면 `ValueError` (`:109-111`) — 어느 쪽으로 맞출지 추측하지 않는다.
  2. `step = 1 if n > 0 else -1` (`:112`), `abs(n)` 번 반복(`:113`).
  3. 위: `p += tick_size(p)` (`:115`). 아래: `p <= 1` 이면 `ValueError` (`:117-118`), 아니면 `p -= tick_size(p - 1)` (`:119`) — 모든 호가가 정수이고 최소 틱이 1이라 `p-1` 은 아래 틱이 적용되는 가격대에 있다.
- 엣지: `n=0` → 원래 가격(Decimal). 매우 큰 `|n|` 은 O(|n|) 루프. 입력 float `2000.0` → `Decimal("2000.0")` 로 계산되어 결과도 `Decimal("2005.0")` 꼴(값은 같음).

### 3.5 `tick_size_int(price)` (`:123-137`)
- 목적: scalp-it `ticksize.tick_size` 와 동일한 int 호가단위. 실시간 틱마다 불리므로 `Decimal` 을 만들지 않는다(`:130-131`).
- 단계:
  1. `price <= 0` → `1` (`:133-134`) — scalp-it 의 "초기화 전 price=0" 호출부를 위한 보존 동작(`:126-128`).
  2. 비유한값 → `int(tick_size(price))` (`:135-136`) — 정본으로 보내 같은 예외를 낸다는 의도.
  3. `_TICKS[bisect_right(_BOUNDS, price)]` (`:137`).
- 엣지(코드로 확인): `-inf` → 1단계에서 1. `NaN` → `nan <= 0` 은 False, 비유한 → 정본 `Decimal('NaN') <= 0` 에서 `InvalidOperation`(`tests/market/test_ticks.py:210-216` 이 이 예외를 고정). `+inf` → 정본이 **예외 없이** `Decimal(1000)` 을 반환 → `1000`(docstring `:131` 의 "nan·inf 는 … 같은 예외를 낸다" 와 다름, 소견 4). `Decimal` 입력도 비교·`isfinite` 가 동작해 같은 결과.
- 복잡도 O(log 7).

### 3.6 `tick_size_array(prices, *, etf=False)` (`:140-151`)
- 목적: `[TICK(x) for x in ask]` 를 대신하는 벡터 버전. 값은 `tick_size_int` 와 같다(경계 대조 테스트).
- 단계:
  1. `p = np.asarray(prices, float64)` (`:146`); `etf` 면 `ETF_TICK_BANDS`, 아니면 주식 표(`:147`).
  2. `flat = np.atleast_1d(p)` (`:148`); `ticks[searchsorted(bounds, flat, side="right")]` (`:149`) — `bisect_right` 와 같은 쪽.
  3. `~(flat > 0)` 위치(0 이하·NaN)를 NaN 으로(`:150`) — **스칼라 `tick_size_int` 의 `≤0 → 1` 과 다르다**(의도된 차이: 배열 경로는 결측으로 본다).
  4. 원래 shape 로 reshape(`:151`) — 0-d 입력은 0-d 배열.
- 엣지: `+inf` → 마지막 틱(1000 / ETF 5). NaN 은 `searchsorted` 상 끝 위치로 가지만 3단계에서 NaN. 출력 dtype 항상 float64.
- 복잡도 O(N log B). 새 배열 할당.

### 3.7 `ticks_in_float(width, price)` (`:154-160`)
- `abs(width) / tick_size_int(price)` (`:160`). 반올림 없음(2.2틱 vs 3.0틱 구분, `:157-158`). `price <= 0` → 틱 1 로 나눔(`tests/market/test_ticks.py:65`).

## 4. 데이터 흐름 명세

```
kiwoom_client._TICK_BANDS/_TOP_TICK (Decimal) ─_load_bands(대조)─→ _BOUNDS(float×6), _TICKS(int×7)
                                                                     │
가격(원) float ───────────────→ tick_size_int ─→ int ─→ limits.limit_up/down, ticks_in_float
가격 배열(원) ndarray ──────────→ tick_size_array(etf?) ─→ float64 배열(NaN=무효) ─→ data.daily 스프레드/틱 열
가격(원) Decimal|int|float ──→ round_to_tick(내림)/round_to_tick_up/is_tick_valid/shift_ticks ─→ Decimal
                                    └→ costs.model.apply_slippage (체결가 틱 내림)
ETF_TICK_BANDS (로컬 상수) ─→ tick_size_array(etf=True), backtest.lob.ticks
```

단위: 전부 원(KRW). `Decimal` 계열은 정확 산술, `float/int` 계열은 실시간 성능용.

## 5. 상태·동시성·I/O

- 전역: `_BOUNDS`, `_TICKS`, `ETF_TICK_BANDS` — import 후 불변.
- import 부수효과: 정본 대조, 실패 시 `RuntimeError`/`AttributeError` 로 `krx_quant_core.market` 전체 import 실패.
- I/O·스레드 이슈 없음.

## 6. 불변 조건과 계약

- 주식 호가단위 표를 이 파일에서 **재정의하지 않는다**. float 사본(`_BOUNDS`/`_TICKS`)은 정본에서 읽고 import 시 대조한다.
- `tick_size_int` 는 scalp-it `ticksize.tick_size` 와 경계 하나까지 같아야 한다(`:15-16`; `tests/market/test_ticks.py:84` 가 옛 scalp 표와 대조, `:191` 이 정본과 촘촘히 대조).
- `tick_size_int(price<=0) == 1` 은 보존 동작이다(바꾸면 scalp-it 실시간 경로의 판정이 바뀐다).
- `round_to_tick`/`tick_size`/`ticks_in` 은 `kiwoom_client` 객체 그 자체(`tests/market/test_ticks.py:111`).

## 7. 리뷰 소견

1. **[Low] ETF 호가단위 표를 로컬에 정의 — 정본 원칙의 예외** — `ticks.py:71-73`. CLAUDE.md 는 "호가단위 표의 정본은 kiwoom-client — 여기서 다시 정의하지 않는다" 고 하지만 `ETF_TICK_BANDS` 는 정본에 없어 여기서 정의했고 `_load_bands` 같은 표류 대조도 없다. ETF 호가단위가 바뀌면(혹은 이미 다르면) `data.daily` 의 ETF 틱(`data/daily.py:330,432`)과 `backtest.lob.ticks` 가 조용히 틀린다. 제안: `kiwoom_client` 에 ETF 표를 올리고 여기서는 `_load_bands` 와 같은 방식으로 읽는다. 그 전까지 docstring 에 출처·확인일을 적는다.
2. **[Low] 정본의 private 이름에 결합** — `ticks.py:57-58`. `kiwoom-client>=0.4.0` 은 상한이 없는데(`pyproject.toml:34`) `_TICK_BANDS`/`_TOP_TICK` 은 private 이라 마이너 업데이트에서 이름이 바뀔 수 있다. 그 경우 `AttributeError` 로 import 가 실패하고 메시지가 원인을 말해 주지 않는다. 제안: `getattr` 실패 시 `RuntimeError("kiwoom_client tick table API changed")` 로 감싸거나, 공개 함수 `tick_size` 를 경계 후보 위에서 샘플링해 표를 재구성한다.
3. **[Info] `tick_size_int` 와 `tick_size_array` 의 무효 입력 의미가 다르다** — `ticks.py:133-134` vs `:150`. 스칼라는 `≤0 → 1`, 배열은 `≤0 → NaN`, NaN 은 스칼라 예외/배열 NaN. docstring 이 각각 밝히고 있으나 "값은 `tick_size_int` 와 같다"(`:143-144`)는 문장은 양수 유한값에만 성립한다. 문장에 범위를 적는다.
4. **[Info] `tick_size_int` docstring 의 inf 서술 부정확** — `ticks.py:131`. `+inf` 는 정본에서 예외 없이 1,000 을 받는다(`kiwoom_client/tick_size.py:61-66`: `Infinity <= 0` False, 모든 `<` 비교 False → `_TOP_TICK`). 동작은 bisect 경로(`_TICKS[-1]=1000`)와 같으므로 문서만 고친다: "NaN 은 정본과 같은 예외, +inf 는 최상위 틱".
5. **[Info] `shift_ticks` 는 O(|n|)** — `ticks.py:113`. 실사용 n 은 작다. 큰 n(예: 하한가→상한가 전체 순회)이면 느리지만 정확하다.

## 8. 테스트 커버리지

- `tests/market/test_ticks.py` — 표 대조(`:37`), int 반환형(`:42`), `≤0 → 1`(`:50`), 정본의 `≤0` 거부(`:54`), `ticks_in_float`(`:59,65`), 경계(`:80`), 옛 scalp 표와 float 동일성(`:84`), 재수출 동일성(`:111`), lot(`:122`), 내림/올림(`:137`), `is_tick_valid`(`:148`), `shift_ticks` 경계·왕복·거부(`:170,177,184`), 촘촘한 정본 대조(`:191`), NaN 예외(`:210`), `tick_size_array` 무효값·ETF(`:195-207`).
- `tests/market/test_limits.py:15` (`is_tick_valid`), `tests/data/test_data_review_fixes.py:17` (`tick_size_array`).
- 미검증: `_load_bands` 의 표류 감지 경로(정본을 바꿔 `RuntimeError` 가 나는지), `+inf` 입력, 0-d 배열 입력.
