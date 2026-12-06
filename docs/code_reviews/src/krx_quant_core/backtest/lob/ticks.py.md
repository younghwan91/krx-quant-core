# `src/krx_quant_core/backtest/lob/ticks.py` — 심층 리뷰

> 기준 커밋 c25c58d · 95줄 · njit 커널용 float 호가단위 표(값은 kiwoom-client 정본에서 읽고 import 시 대조)

## 1. 역할과 위치

`kiwoom_client.tick_size` 는 `Decimal` 함수라 njit 루프에서 부를 수 없다. 그래서 그 모듈의 밴드 표를 float 배열로 옮기고,
import 시점에 정본 함수와 경계마다 대조해 정본이 바뀌면 import 를 실패시킨다(`ticks.py:1-9`). CLAUDE.md "호가단위 표의 정본은
kiwoom-client — 여기서 다시 정의하지 않는다" 규칙을 njit 세계로 잇는 다리다.

사용처:
- `lob/sim.py:28` — `TickTable`, `stock_tick_table`, `tick_of`(손절·익절 틱 크기).
- `lob/features.py:27`, `lob/features_v2.py:40` — `spread_ticks` 계산(범위 밖).
- `lob/grid.py:15` — `TickTable` 타입.
- `lob/__init__.py:69` — `TickTable`, `etf_tick_table`, `stock_tick_table` 재수출.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `TickTable` | `(bounds, ticks, top)` frozen dataclass | — | `ValueError`(모양·단조성) | 패키지 재수출 O |
| `tick_of` | `(price: float, bounds, ticks, top) -> float` | 호가단위 | — | `@njit`; 모듈 `__all__` O, 패키지 재수출 X |
| `stock_tick_table` | `() -> TickTable` | 모듈 싱글턴 `_STOCK` | — | 재수출 O |
| `etf_tick_table` | `() -> TickTable` | 모듈 싱글턴 `_ETF` | — | 재수출 O |
| `_load_stock_table` | `() -> TickTable` | 정본에서 만든 표 | `RuntimeError`(정본 불일치), `ImportError`, `AttributeError` | import 시 1회 |

`__all__ = ["TickTable", "etf_tick_table", "stock_tick_table", "tick_of"]` (`ticks.py:23`).

## 3. 함수·클래스별 상세

### `TickTable` — `ticks.py:26-43`

- 의미: `price < bounds[k]` 인 첫 `k` 의 `ticks[k]`, 어느 경계에도 안 걸리면 `top`(`:28`).
- `__post_init__`(`:34-43`):
  1. `bounds`, `ticks` 를 float64 연속 배열로 변환(`:35-36`).
  2. 모양이 다르거나 1-D 가 아니면 `ValueError`(`:37-38`).
  3. 길이 >1 이고 `diff(bounds) > 0` 이 전부가 아니면 `ValueError`(`:39-40`) — 엄격 증가.
  4. frozen 이라 `object.__setattr__` 로 변환값을 저장(`:41-43`), `top` 은 `float()`.
- 검사하지 않는 것: `ticks`·`top` 이 양수인지, nan 인지, `bounds` 에 nan 이 있는지(nan 은 `diff > 0` 이 False 라 길이 ≥2 면 걸리지만
  길이 1 이면 통과). 빈 표(`len 0`)도 허용 → `tick_of` 가 항상 `top`.
- 배열 필드라 dataclass 기본 `__eq__` 는 배열 비교의 진릿값 모호성으로 `ValueError` 를 낼 수 있다(frozen dataclass 의 `__eq__` 가
  튜플 비교를 하므로). `__hash__` 도 배열 때문에 실패. 표끼리 비교·dict 키 사용은 하지 않는 것이 전제.

### `tick_of(price, bounds, ticks, top)` — `ticks.py:46-56` (`@njit`)

1. `price != price`(nan) → nan(`:51-52`).
2. `k` 를 0부터 돌며 `price < bounds[k]` 이면 `ticks[k]`(`:53-55`).
3. 없으면 `top`(`:56`).
- 경계값(`price == bounds[k]`)은 다음 밴드 — kiwoom-client 의 "이상" 경계와 같다(import 대조가 `b` 자체를 프로브).
- `price <= 0`·음수: `bounds[0]` 보다 작으므로 `ticks[0]` 을 돌려준다(예외 없음). kiwoom-client 원 함수는 0 이하에 예외를 던지는 것과
  다르다(`market/ticks.py:126-127` 의 `tick_size_int` docstring 이 그 차이를 언급). 커널 호출부는 `a > 0` 검사 뒤에 부른다(`sim.py:95-97`).
  `features.step` 은 `ba` 가 nan 이면 1.0 을 넘긴다(범위 밖, `features.py:189`).
- 복잡도 O(밴드 수) — 주식 표는 수 개.

### `_load_stock_table()` — `ticks.py:59-75`

1. `importlib.import_module("kiwoom_client.tick_size")` — 정본 모듈(`:60`).
2. 사적 속성 `_TICK_BANDS`(`(경계, 틱)` 튜플 열)와 `_TOP_TICK` 을 읽어 `TickTable` 생성(`:61-66`).
3. 프로브 `[1.0] + 각 경계 b 에 대해 [b-1, b-0.5, b, b+0.5]`(`:68-70`).
4. 각 프로브에서 `tick_of(...)` 와 `float(tick_size(p))`(`market.ticks` 가 다시 내보내는 kiwoom-client 함수, `:19`)를 비교, 다르면
   `RuntimeError`(`:71-74`).
- 경계: 최상단 밴드 위는 `b_last + 0.5` 하나만 확인한다. 정본이 사적 속성 이름을 바꾸면 `AttributeError` 로 import 실패.
- 부수효과: 이 함수가 `tick_of` 를 처음 호출하므로 numba 가 있으면 **import 시점에 컴파일(또는 캐시 로드)** 이 일어난다.

### `stock_tick_table()` / `etf_tick_table()` — `ticks.py:81-83`, `:93-95`

- 모듈 싱글턴 반환. `TickTable` 은 frozen 이지만 내부 numpy 배열은 쓰기 가능 — 호출부가 `tt.ticks[0] = ...` 로 바꾸면 프로세스
  전역 표가 오염된다(방어 없음).
- `_ETF`(`:86-90`): `ETF_TICK_BANDS = ((2000.0,), (1, 5))`(`market/ticks.py:73`) → `bounds=[2000.0]`, `ticks=[1.0]`, `top=5.0`.
  즉 2,000원 미만 1원, 이상 5원. kiwoom-client 에 ETF 표가 없어 core 쪽 상수를 쓴다(`ticks.py:7-8`).

## 4. 데이터 흐름 명세

```
kiwoom_client.tick_size._TICK_BANDS/_TOP_TICK ─(import 시 float 변환 + 경계 대조)─> _STOCK: TickTable
market.ticks.ETF_TICK_BANDS ───────────────────────────────────────────────────> _ETF: TickTable
TickTable.{bounds f64[k], ticks f64[k], top f64}
   └─> sim._simulate(bounds, ticks, top) ─> tick_of(entry ask) ─> 손절·익절 가격
   └─> features.step / features_v2 ─> spread_ticks
```

## 5. 상태·동시성·I/O

- 모듈 전역 `_STOCK`, `_ETF`. import 시 kiwoom-client 모듈 로드·대조·`tick_of` 컴파일.
- numba 캐시: `tick_of` 는 `sim._simulate`·`features.step` 이 다른 파일에서 호출하는 피호출 커널이다. `tick_of` 를 고쳐도 호출자
  캐시(`sim.*.nbi`)는 무효화되지 않는다(CLAUDE.md) — 고친 뒤엔 `__pycache__` 의 nb 캐시를 지워야 한다.

## 6. 불변 조건과 계약

- 주식 표 값은 kiwoom-client 와 경계 프로브에서 같아야 한다(import 가 강제).
- `tick_of` 의 경계 의미(`<` 미만 → 해당 밴드)는 kiwoom-client 와 같다.
- 표 재정의 금지(CLAUDE.md) — ETF 표는 정본 부재로 인한 예외이며 docstring 에 기록돼 있다.

## 7. 리뷰 소견

1. [Low] 싱글턴 표의 배열이 쓰기 가능 — `ticks.py:41-42,81-83`. `stock_tick_table().ticks[...] = x` 같은 실수가 프로세스 전체의
   시뮬레이션 숫자를 바꾼다. 제안: `__post_init__` 에서 `b.setflags(write=False)`, `t.setflags(write=False)`. 값은 그대로라 수치 동일성에
   영향 없다(numba 는 읽기 전용 배열도 받는다 — 단, 읽기 전용 배열은 numba 타입 시그니처가 달라 첫 호출 때 재컴파일된다).
2. [Low] 대조 범위 — `ticks.py:68-70`. 최상단 밴드 위는 `b+0.5` 한 점만 본다. 정본이 최상단에 밴드를 하나 더 추가하면 `_TICK_BANDS` 에
   새 경계가 생기므로 잡힌다. 하지만 `_TOP_TICK` 만 바뀌는 경우도 `b_last+0.5` 에서 잡힌다 — 실질 공백은 없다. 정보성.
3. [Info] `tick_of` 의 0 이하 가격 → `ticks[0]` — `ticks.py:53-55`. 정본은 예외. 호출부가 양수 검사를 하므로 현재 경로에서는 문제 없음.
4. [Info] `market/ticks.py:55-64` 에도 같은 정본 대조 로더가 따로 있다(정수 표). 같은 대조 로직이 두 곳이다. 두 표가 같은 출처에서
   import 시 동시에 검증되므로 어긋날 위험은 없지만, 한쪽만 고쳐질 수 있다.

## 8. 테스트 커버리지

- `TickTable`·`etf_tick_table`·`tick_of` 를 이름으로 부르는 테스트는 없다(`grep -rlw` 결과 없음).
- 간접: `tests/backtest/lob/test_lob_grid_golden.py:185`(`test_stop_tick_uses_band_of_entry_price`)가 `simulate_exits` 를 통해 주식 표의
  밴드 선택을 확인한다. import 시 대조 자체가 매 테스트 세션의 검증 역할을 한다.
- 미검증 경로: `TickTable` 생성자 오류 분기, ETF 표로 `simulate_exits(tick_table=etf_tick_table())`.
