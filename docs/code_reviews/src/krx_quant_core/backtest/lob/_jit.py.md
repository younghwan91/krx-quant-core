# `src/krx_quant_core/backtest/lob/_jit.py` — 심층 리뷰

> 기준 커밋 c25c58d · 7줄 · `krx_quant_core._jit` 를 lob 패키지 안 이름으로 다시 내보내는 호환 shim

## 1. 역할과 위치

numba 선택 가속(`njit`·`div`·`HAVE_NUMBA`)은 원래 lob 패키지 안에 있었으나, lob 을 올리지 않고도 쓰게 하려고
최상위 `krx_quant_core._jit` 로 옮겼다(docstring `_jit.py:1-3`). 이 파일은 옛 import 경로를 유지하는 재수출 층이다.

사용처(상대 import, `grep "from ._jit"`):

| 소비 모듈 | 가져오는 이름 |
|---|---|
| `backtest/lob/__init__.py:11` | `HAVE_NUMBA` |
| `backtest/lob/_window.py:14` | `njit` |
| `backtest/lob/ceiling.py:28` | `njit` |
| `backtest/lob/sim.py:27` | `njit` |
| `backtest/lob/ticks.py:21` | `njit` |
| `backtest/lob/features.py:25`, `features_v2.py:38` | `div`, `njit` (이 리뷰 범위 밖) |
| `backtest/lob/queue.py:42` | `njit` (범위 밖) |

`backtest/crosssectional.py:20` 은 이 shim 이 아니라 `.._jit`(최상위)을 직접 쓴다. `backtest/ticktime.py:19` 도 최상위를 쓴다.

## 2. 공개 API 표

| 이름 | 원천 | 비고 |
|---|---|---|
| `HAVE_NUMBA` | `krx_quant_core._jit:20-29` | import 시점 bool. `KRX_QUANT_CORE_DISABLE_NUMBA` 가 참이면 False |
| `njit` | `krx_quant_core._jit:32-39` | numba 있으면 `numba.njit(cache=True, error_model="numpy", nogil=True)`, 없으면 항등 |
| `div` | `krx_quant_core._jit:42-49` | numpy 의미 나눗셈(0 나눗셈 → ±inf/nan). `@njit` |

`__all__ = ["HAVE_NUMBA", "div", "njit"]` (`_jit.py:7`). lob/__init__ 은 이 중 `HAVE_NUMBA` 만 다시 내보낸다.

## 3. 함수·클래스별 상세

자체 정의 없음. 재수출 대상의 동작은 최상위 모듈 기준이다.

- `njit(fn)`: numba 가 있으면 컴파일 함수(원본은 `fn.py_func`), 없으면 `fn` 그대로(`krx_quant_core/_jit.py:37-39`).
  `error_model="numpy"` 라 커널 안 `x/0` 이 예외 대신 inf/nan 이다. 파이썬 폴백에서는 같은 식이 `ZeroDivisionError`
  를 던지므로 커널은 나눗셈을 `div` 로 하거나 분모를 미리 검사해야 동일성이 유지된다.
- `div(a, b)`: `b == 0` 이면 `a` 가 nan 또는 0 → nan, 아니면 부호 조합에 따라 ±inf(`math.copysign(1.0, b)` 로 -0.0 분모의 부호까지 반영). 그 밖엔 `a / b`.

## 4. 데이터 흐름 명세

```
env KRX_QUANT_CORE_DISABLE_NUMBA ─┐
import numba (성공/실패) ──────────┴─> krx_quant_core._jit.{HAVE_NUMBA, njit, div}
                                        └─> backtest.lob._jit (이 파일, 이름만 재바인딩)
                                              └─> lob 커널 모듈들의 @njit 데코레이터
```

## 5. 상태·동시성·I/O

- 상태 없음. 단, 재수출 대상의 `HAVE_NUMBA` 는 **프로세스 import 시점에 고정**된다 — 이후 환경변수를 바꿔도 바뀌지 않는다.
  그래서 numba/폴백 대조 테스트는 하위 프로세스로 돈다(`tests/backtest/lob/test_lob_numba_parity.py:55-63`).
- `cache=True` 디스크 캐시(`__pycache__/*.nbi|*.nbc`)는 다른 파일의 피호출 커널이 바뀌어도 무효화되지 않는다(CLAUDE.md).
  lob 에서는 `sim._simulate` → `ticks.tick_of`, `features.step` → `ticks.tick_of` 가 파일 경계를 넘는 호출이다.

## 6. 불변 조건과 계약

- lob 의 모든 커널은 같은 `njit` 래퍼를 거쳐야 numba/폴백 동일성(같은 `error_model`)이 보장된다. 이 shim 이 다른 데코레이터를
  돌려주게 바뀌면 그 계약이 깨진다.

## 7. 리뷰 소견

1. [Info] 이중 경로 — `backtest/lob/_jit.py:5`. 같은 객체를 두 경로로 import 할 수 있어 `crosssectional`·`ticktime` 은 최상위,
   lob 은 shim 을 쓴다. 기능상 문제는 없다(같은 함수 객체). 새 코드는 최상위 경로를 쓰도록 docstring 에 한 줄 명시하면 혼선이 줄어든다.

## 8. 테스트 커버리지

- 직접 테스트 없음. `HAVE_NUMBA` 는 `tests/backtest/lob/test_lob_numba_parity.py:66,70`, `test_lob_ceiling_golden.py:209-220` 가
  하위 프로세스에서 참/거짓 양쪽을 확인한다.
