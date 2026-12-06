# `src/krx_quant_core/backtest/lob/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 125줄 · 초 격자 호가 리플레이 패키지(틱·호가 → 초 격자 특징·경로, 시뮬레이터, 대조군)의 재수출 진입점

## 1. 역할과 위치

scalp-it 80·81·82·95번 연구 스크립트의 엔진을 모은 패키지의 공개면이다(docstring `lob/__init__.py:1-9`).
`krx_quant_core.backtest` 는 이 패키지를 import 하지 않으므로(`lob/__init__.py:8-9`) 사용자는
`from krx_quant_core.backtest.lob import ...` 로 직접 부른다. src 안에서 이 패키지를 import 하는 다른 모듈은 없다
(`grep "backtest.lob" src` 결과 lob 자신뿐) — 소비자는 외부 레포와 테스트다.

## 2. 공개 API 표 (재수출)

| 이름 | 원천 모듈 | 이 리뷰 범위 |
|---|---|---|
| `HAVE_NUMBA` | `._jit`(→ 최상위 `_jit`) | O |
| `BookGrid`, `LevelTrades`, `build_book_grid`, `build_level_trades` | `.book` | O |
| `DEFAULT_HORIZONS`, `ceiling_table`, `maker_pessimistic`, `oracle_long`, `oracle_short`, `through_fill_second`, `window_max` | `.ceiling` | O |
| `DecisionBook`, `random_entry_control` | `.control` | O |
| `INPUT_COLUMNS`, `STEP_COLUMNS`, `SecondFeatureStream`, `compute_features`, `forward_labels` | `.features` | X |
| `FEATURE_SET_V2`, `FEATURE_SET_V2_EXCLUDED`, `INPUT_COLUMNS_V2`, `STEP_COLUMNS_V2`, `SecondFeatureStreamV2`, `aggregate_seconds_v2`, `compute_features_v2`, `cross_section_ranks_v2`, `new_state_v2`, `step_v2` | `.features_v2` | X |
| `FEATURE_COLUMNS`, `PATH_KEYS`, `SESSION_END_SEC`, `SESSION_START_SEC`, `aggregate_seconds`, `build_second_grid` | `.grid` | O |
| `QUEUE_MODELS`, `STATUS_CANCELED`, `STATUS_FILLED`, `STATUS_NOT_PLACED`, `STATUS_PARTIAL`, `LimitFillResult`, `QueueModel`, `simulate_limit_orders` | `.queue` | X |
| `EXIT_NONE`, `EXIT_STOP`, `EXIT_STRENGTH`, `EXIT_TAKE`, `EXIT_TIME`, `SimResult`, `simulate_exits` | `.sim` | O |
| `TickTable`, `etf_tick_table`, `stock_tick_table` | `.ticks` | O |

`__all__`(`lob/__init__.py:71-125`)은 import 한 이름 전부(55개)와 일치한다. 재수출하지 않는 모듈 수준 공개 이름:
`ticks.tick_of`(`ticks.py:23` `__all__` 에는 있음), `_window.forward_extreme`(사적 모듈), `features.new_state/step`
(features `__all__` 에는 있으나 패키지 재수출 없음 — 범위 밖).

## 3. 함수·클래스별 상세

자체 정의 없음. import 순서(`lob/__init__.py:11-69`): `_jit` → `book`(→ `grid` → `features` → `_window`, `ticks`) → `ceiling` →
`control` → `features` → `features_v2` → `grid` → `queue` → `sim` → `ticks`.

import 시점 부수효과(전이적):
1. `ticks.py:78` `_STOCK = _load_stock_table()` — `kiwoom_client.tick_size` 의 사적 표(`_TICK_BANDS`, `_TOP_TICK`)를 읽고, 경계마다
   정본 함수와 대조한다. 어긋나면 `RuntimeError` 로 **import 실패**.
2. 그 대조에서 `tick_of`(njit)를 처음 호출 → numba 가 있으면 컴파일 또는 디스크 캐시 로드.

## 4. 데이터 흐름 명세

이 파일 자체는 흐름이 없다. 패키지 전체의 큰 흐름:

```
ticks(ts,price,volume,side,strength,best_bid,best_ask) ─┐
quotes(ts,bid1..,ask1..,qty..) ─────────────────────────┴─> grid.aggregate_seconds ─> X (n, 10)
   X ─> features.compute_features ─> F (n, 22) ─> grid.build_second_grid ─> (features DataFrame, path{8×float32[n]})
   path.bid/ask ─> ceiling.* (오라클 천장)   path.bid/ask/strength(/hi) ─> sim.simulate_exits
   quotes ─> book.build_book_grid ─> BookGrid ┐
   ticks  ─> book.build_level_trades ─> LevelTrades ┴─> queue.simulate_limit_orders
   결정 행(secs,buy,sell) ─> control.random_entry_control
```

## 5. 상태·동시성·I/O

- 모듈 전역: `ticks._STOCK`, `ticks._ETF`(불변 dataclass). numba 디스크 캐시.
- `kiwoom-client>=0.4.0` 은 필수 의존(`pyproject.toml:34`)이라 import 실패 경로는 정본 표 변경 때뿐이다.

## 6. 불변 조건과 계약

- `__all__` 과 import 목록이 일치해야 한다(현재 일치).
- 배치·실시간이 같은 `step` 커널을 부른다(guide "체결 가정"). numba/폴백 동일성은 하위 프로세스 테스트가 고정.

## 7. 리뷰 소견

1. [Info] `__all__` 순서 — `lob/__init__.py:117-125`. 대부분 알파벳순인데 `"etf_tick_table"` 다음에 `"cross_section_ranks_v2"` 가 온다.
   기능 영향 없음.
2. [Info] `tick_of` 미재수출 — `ticks.py:23` 은 `tick_of` 를 공개로 선언하지만 패키지에서는 안 보인다. 소비자가 자체 njit
   커널에서 호가단위를 쓰려면 `backtest.lob.ticks` 로 깊이 import 해야 한다. 의도라면 문제없음.

## 8. 테스트 커버리지

- 패키지 import: `tests/backtest/lob/test_lob_*`, `tests/data/test_data_layer.py`(`build_second_grid`).
- `HAVE_NUMBA` 양쪽 값: `test_lob_numba_parity.py:70`, `test_lob_ceiling_golden.py:219`.
- `etf_tick_table`·`TickTable` 은 어떤 테스트도 이름으로 참조하지 않는다(`grep -rlw etf_tick_table tests` 결과 없음).
