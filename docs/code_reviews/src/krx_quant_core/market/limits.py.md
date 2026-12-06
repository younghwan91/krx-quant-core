# `src/krx_quant_core/market/limits.py` — 심층 리뷰

> 기준 커밋 c25c58d · 71줄 · KRX 가격제한폭(±30%) 상·하한가 계산과 "상한가 근접" 판정. float 식으로 scalp-it 실시간 감지기와 한 치도 다르지 않게 이식.

## 1. 역할과 위치

- 시장 규칙층. `market.ticks.tick_size_int`(float 밴드 이분 탐색)에만 의존한다(`limits.py:21`).
- 상한가 식은 scalp-it `realtime/pair_detector.py::limit_up_price` 의 정확한 이식이고(`:32`), 하한가 식은 `daily_bars` 실측 대조(2026-09-14, 879건 중 갈리는 곳에서 105 대 25)로 비대칭 규칙을 채택했다(`:45-49`, `docs/guide.md` "가격제한폭 — 실측 대조").
- 사용처: `market/__init__.py:5-10` 재수출, `scripts/make_hero.py:26`, 테스트(`tests/market/test_limits.py`, `tests/data/test_regular_session.py:329`). src 내부의 다른 모듈은 직접 import 하지 않는다 — 주 소비자는 scalp-it 실시간 경로다.

## 2. 공개 API 표

`__all__ = ["LIMIT_RATE", "limit_down_price", "limit_up_price", "near_limit_up"]` (`:23`)

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `LIMIT_RATE` | `0.30` (`:26`) | float | — | 하한가 식에서만 쓰인다 |
| `limit_up_price` | `(prev_close: float) -> float` (`:29`) | 상한가(원). **실제 타입은 `int`** | NaN 이면 `decimal.InvalidOperation` | `1.3`·`+1e-9` 리터럴 고정 |
| `limit_down_price` | `(prev_close: float) -> float` (`:42`) | 하한가(원, float) | NaN 이면 `decimal.InvalidOperation` | 기준가 틱으로 폭 절사 |
| `near_limit_up` | `(price: float, prev_close: float, ticks: int = 3) -> bool` (`:59`) | bool | NaN prev_close 면 예외 | 상한가 이상도 True |

## 3. 함수·클래스별 상세

### 3.1 `limit_up_price(prev_close)` (`:29-39`)
- 목적: 상한가 = ⌊전일종가×1.3 을 **그 가격대(raw) 틱**⌋.
- 입력: 기준가(원, float/int). 보통 전일종가. 권리락·신규상장 등 다른 기준가는 호출부 책임(`:13-15`).
- 단계:
  1. `raw = float(prev_close) * 1.3` (`:37`) — `1 + LIMIT_RATE` 로 쓰지 않는다(float 오차 패턴 보존, `:33-35`).
  2. `tick = tick_size_int(raw)` (`:38`) — raw 가 속한 밴드의 틱.
  3. `math.floor(raw / tick + 1e-9) * tick` (`:39`) — `1e-9` 는 `12.999999999` 같은 바로-아래 값이 한 틱 덜 계산되는 것을 막는다.
- 출력: `math.floor` 가 `int`, `tick` 이 `int` 이므로 **`int`**(주석 `-> float` 과 다름, 소견 2).
- 엣지:
  - `prev_close <= 0` → `raw <= 0` → `tick_size_int` 가 1 반환(`ticks.py:133-134`) → `floor(raw+1e-9)` (0 또는 음수). 예외 없음.
  - NaN → `tick_size_int(nan)` 이 정본 `tick_size` 로 가서 `Decimal('NaN') <= 0` 비교가 `InvalidOperation` 을 던진다.
  - `inf` → `tick_size_int(inf)=1000`, `floor(inf)` 가 `OverflowError`.
  - raw 가 밴드 경계 바로 위(예 20,030)이면 윗 밴드 틱(50)으로 내려 20,000 — 경계값은 윗 틱의 배수라 유효 호가다.
- 복잡도 O(log 7). 부수효과 없음.

### 3.2 `limit_down_price(prev_close)` (`:42-56`)
- 목적: 하한가 = 기준가 − ⌊기준가×0.3 을 **기준가의** 틱⌋. 상한가와 비대칭.
- 단계:
  1. `base = float(prev_close)` (`:54`), `tick = tick_size_int(base)` (`:55`).
  2. `base - math.floor(base * LIMIT_RATE / tick + 1e-9) * tick` (`:56`).
- 출력: float(원). 예: 239,000 → 167,500, 24,250 → 17,000(`:49`).
- 불변(문서 `:51-53`): 기준가가 유효 호가이면 결과도 유효 호가 — 기준가 틱이 아래 밴드 틱의 배수이기 때문.
- 엣지: 기준가가 유효 호가가 아니면(수정주가 등 비정수) 결과도 비정수일 수 있다. `0` → `0.0`. 음수 → `tick=1`, 음수 결과. NaN → 예외.

### 3.3 `near_limit_up(price, prev_close, ticks=3)` (`:59-71`)
- 목적: `price >= limit - ticks * tick_size(limit)` — scalp-it `morning_report.in_trigger_zone` 의 거리 판정(`:62-64`). 이미 상한가 이상인 가격도 True(잠김 여부는 호출부 몫, `:64-66`).
- 단계: 가드 `prev_close <= 0 or price <= 0` → False (`:68-69`); `limit = limit_up_price(prev_close)` (`:70`); 비교(`:71`).
- 엣지: 틱 거리는 **상한가가 속한 밴드의 틱**으로 잰다 — 상한가 바로 아래에서 밴드가 바뀌면 실제 호가 개수와 다르다(이식 동작, 소견 3). `ticks` 가 음수면 상한가보다 높은 문턱. NaN 가격은 비교가 False 라 가드를 지나 `price >= …` 에서 False. NaN 기준가는 예외.

## 4. 데이터 흐름 명세

```
prev_close (원, float; 보통 daily_bars 전일 close) ──┬─×1.3─→ raw ─ tick_size_int(raw) ─ floor(raw/tick+1e-9)·tick ─→ limit_up (int 원)
                                                     └─ tick_size_int(base) ─ base − floor(base·0.3/tick+1e-9)·tick ─→ limit_down (float 원)
price (원, float; 실시간 체결가) + limit_up ─→ near_limit_up (bool)
```

상류: scalp-it 실시간 시세·`daily_bars.close`. 하류: scalp-it 감지기·리포트, `scripts/make_hero.py`, 데이터 층 테스트(`tests/data/test_regular_session.py:329`).

## 5. 상태·동시성·I/O

없음. `LIMIT_RATE` 상수만.

## 6. 불변 조건과 계약

- **float 식 비트 동일성**: `1.3` 리터럴, `+1e-9`, `math.floor` 순서는 바꾸지 않는다(`:33-35`, 모듈 docstring `:8-11`). scalp-it 검증 결과와 실시간 판정이 같은 숫자에 묶여 있다.
- 하한가 비대칭 규칙은 실측 근거로 고정됐다 — 대칭식으로 "정리" 하면 안 된다.
- 호가단위 표는 `kiwoom_client` 정본을 따른다(`tick_size_int` 경유).

## 7. 리뷰 소견

1. **[Low] NaN 기준가가 `ValueError` 아닌 `decimal.InvalidOperation` 을 던진다** — `limits.py:38,55,70` → `ticks.py:135-136`. 트리거: 상장 첫날·데이터 결측으로 `prev_close=nan` 인 종목을 `near_limit_up(price, nan)` 에 넣으면 `prev_close <= 0` 가드(`:68`)는 False 라 통과하고 `tick_size_int(nan)` 이 `Decimal` 비교 예외를 낸다. `except ValueError` 만 둔 호출부는 놓친다. 제안: `near_limit_up` 가드를 `not (prev_close > 0 and price > 0)` 으로 바꾸면 NaN 도 False 로 떨어진다(정상 입력의 출력은 그대로). 두 limit 함수는 docstring 에 예외 타입을 명시한다.
2. **[Low] `limit_up_price` 는 `int` 를, `limit_down_price` 는 `float` 를 돌려준다** — `limits.py:39` vs `:56`. 주석은 둘 다 `-> float`. 값 비교에는 문제없지만, 결과를 `Decimal` 과 섞거나 직렬화(JSON `239000` vs `167500.0`)할 때 타입이 갈린다. 숫자 동일성 계약 때문에 반환 타입을 바꾸는 것도 소비자에게는 변경이다 — 최소한 docstring/주석을 실제 타입에 맞춘다(`-> int` / `-> float`).
3. **[Info] `near_limit_up` 의 틱 거리는 상한가 밴드 틱 기준** — `limits.py:71`. 상한가가 밴드 경계 바로 위(예 상한가 5,010, 틱 10)일 때 `3` 틱은 30원으로 계산되지만, 4,990~5,000 구간의 실제 호가는 5원 단위다. 원본(`in_trigger_zone`) 과 동일 동작이므로 수정 대상은 아니고 문서화 대상이다.
4. **[Info] 기준가가 비유효 호가일 때 결과 비정수** — `limits.py:56`. 수정주가 등을 넣으면 하한가가 원 단위 정수가 아닐 수 있다. 모듈 docstring 이 "호출부가 올바른 기준가격을 넘겨야 한다" 고 했으니 계약 범위 밖이다.

## 8. 테스트 커버리지

- `tests/market/test_limits.py` — 상한가 scalp 골든(`:46`), 촘촘한 sweep 으로 scalp 식과 동일성(`:51`), `LIMIT_RATE`(`:58`), 하한가 실측 사례(`:79`), 하한가 유효 호가·30% 이내(`:83`), `near_limit_up` 거리·가드(`:106,113`), 모듈 docstring 예시(`:120`).
- `tests/data/test_regular_session.py:329` — 데이터 층에서 상한가 사용.
- 미검증: NaN·inf·음수 기준가, 반환 타입.
