# `src/krx_quant_core/backtest/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 45줄 · backtest 부품(체결 판정·원장·호가 충격·횡단면·드리프트·패널)의 재수출 진입점

## 1. 역할과 위치

엔진(이벤트 루프)은 두지 않고, 세 소비 레포의 루프가 공통으로 부르는 "체결됐나/얼마에/순손익·성과" 부품만 모은다
(docstring `backtest/__init__.py:1-5`). 두 하위 모듈은 **일부러 재수출하지 않는다**:

- `replay` — `execution.paper` 가 `backtest.fills` 를 import 하고 `backtest.replay` 는 `execution.engine` 을 import 하는
  상호 의존이라, 여기서 `.replay` 를 올리면 순환 import 가 난다(`backtest/__init__.py:7-10`). 사용자는
  `from krx_quant_core.backtest.replay import run_replay` 로 직접 부른다.
- `lob` — numba import 비용 때문에 `backtest` import 가 lob 을 끌고 오지 않는다(`backtest/lob/__init__.py:8-9`).
- `ticktime` — 여기서 import 하지 않는다(docstring 에 언급도 없다). `from krx_quant_core.backtest.ticktime import ...` 로만 쓴다.

import 하는 쪽: `execution/paper.py:33`(`backtest.fills` — 패키지 `__init__` 실행을 유발), 테스트 전반.

## 2. 공개 API 표 (재수출)

| 이름 | 원천 모듈 | 종류 |
|---|---|---|
| `rank_ic`, `rank_tilt_backtest`, `staggered_tranche_backtest` | `.crosssectional` | 함수 |
| `drift_summary`, `intraday_overnight`, `rank_buckets` | `.drift` | 함수 |
| `EPS`, `FILL_BASES`, `FillBasis` | `.fills` | 상수·타입 |
| `limit_buy_filled`, `limit_sell_filled` | `.fills` | 함수 |
| `PerformanceMetrics`, `Trade`, `TradeResult` | `.ledger` | frozen dataclass |
| `apply_costs`, `performance_metrics` | `.ledger` | 함수 |
| `Level` | `.orderbook` | 타입 별칭 `tuple[float, float]` |
| `liquidity_size_multiplier`, `roundtrip_bp`, `sweep_vwap` | `.orderbook` | 함수 |
| `adv_panel`, `forward_returns`, `lookup_panel`, `panel_pivot` | `.panels` | 함수 |

`__all__`(`backtest/__init__.py:20-45`)은 import 한 24개 이름과 정확히 일치한다(누락·초과 없음).
재수출하지 않는 공개 이름: `replay.ReplayResult/merge_events/run_replay`, `ticktime.forward_max_last/trailing_sums`, lob 전체.

## 3. 함수·클래스별 상세

자체 정의 없음. 각 이름의 상세는 원천 모듈 리뷰 문서를 본다.

import 순서(`backtest/__init__.py:13-18`): crosssectional → drift → fills → ledger → orderbook → panels.
- `crosssectional` 은 `.._jit`(numba import 시도)와 `..stats.metrics` 를 끌어온다 → `import krx_quant_core.backtest` 만으로도
  numba 가 설치돼 있으면 numba 가 import 되고, `_ffill_axis1_nb` 의 `@njit` 래핑이 일어난다(컴파일은 첫 호출 때 lazy).
  docstring 이 말하는 "lob 은 numba import 비용 때문에 분리"와 달리, 최상위 backtest 도 numba 모듈 import 자체는 유발한다.
- `drift` 는 `krx_quant_core.stats.metrics` 를 import 한다.

## 4. 데이터 흐름 명세

데이터 흐름 없음(이름 바인딩만). 의존 그래프:

```
backtest/__init__
 ├─ crosssectional ─> _jit(최상위), stats.metrics
 ├─ drift ──────────> stats.metrics
 ├─ fills            (의존 없음)
 ├─ ledger           (표준 라이브러리만)
 ├─ orderbook        (math 만)
 └─ panels           (numpy, pandas)
execution.paper ─> backtest.fills  ⇒ backtest/__init__ 실행
backtest.replay ─> execution.engine ⇒ (재수출하면 순환)
```

## 5. 상태·동시성·I/O

없음. numba 가 있으면 `crosssectional` import 경유로 `numba` 모듈 import 가 일어난다(파일 I/O 는 첫 호출 시 캐시 로드).

## 6. 불변 조건과 계약

- `__all__` 과 import 목록이 같아야 `from krx_quant_core.backtest import *` 가 의도대로 동작한다(현재 일치).
- `.replay` 를 여기 추가하면 순환 import — 금지 사항이 docstring 에 기록돼 있다.

## 7. 리뷰 소견

1. [Info] `ticktime` 노출 경로 비명시 — `backtest/__init__.py:1-11`. docstring 은 replay 를 따로 import 하라고 적지만 ticktime 에
   대해서는 아무 말이 없다. 순환 문제도 numba 비용 문제도 없는 모듈이라(최상위 `_jit` 만 씀) 재수출 누락인지 의도인지 불분명하다.
   제안: 의도라면 docstring 에 "ticktime 은 `backtest.ticktime` 에서 직접" 한 줄 추가.
2. [Info] "numba import 비용 회피" 서술의 범위 — `backtest/__init__.py:13`, `crosssectional.py:20`. 최상위 backtest import 도
   numba 모듈을 import 한다(위 3절). lob 분리의 실제 이득은 lob 커널 다수의 import·ticks 표 검증(`ticks.py:78`, import 시
   `tick_of` 첫 호출 → 컴파일/캐시 로드) 회피다. 문서 정확도 문제일 뿐 동작 문제는 아니다.

## 8. 테스트 커버리지

- 패키지 경로 import 는 `tests/backtest/test_drift.py:9`(`from krx_quant_core.backtest import drift`), `tests/test_vectorize_parity.py`
  (`from krx_quant_core.backtest import crosssectional as cs`, `drift, panels, replay`)가 실행한다.
- 순환 import 회귀 테스트는 따로 없다 — `tests/backtest/test_replay.py` 가 `backtest.replay` 를 import 하며 간접 확인.
