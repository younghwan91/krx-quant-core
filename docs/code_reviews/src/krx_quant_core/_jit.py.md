# `src/krx_quant_core/_jit.py` — 심층 리뷰

> 기준 커밋 c25c58d · 49줄 · numba 선택 가속 데코레이터 `njit` 와 numpy 의미 나눗셈 `div`, 그리고 `HAVE_NUMBA` 플래그.

## 1. 역할과 위치

- 패키지 전역 **가속 기반층**이다. 어느 도메인(시장·비용·통계)에도 속하지 않고, numba 가 깔려 있으면 커널을 `numba.njit` 로 컴파일하고 없으면 원래 파이썬 함수를 그대로 돌려준다. 이렇게 해서 "numba 경로와 폴백이 같은 골든을 통과한다"(CLAUDE.md, CI 의 `[dev,fast]` vs `[dev]` 잡)는 계약의 공통 장치가 된다.
- import 하는 곳(src):
  - `backtest/crosssectional.py:20` (`njit`)
  - `backtest/ticktime.py:19` (`njit`)
  - `backtest/lob/_jit.py:5` — 호환 shim. `HAVE_NUMBA, div, njit` 를 그대로 재수출하고, `lob/ceiling.py:28`, `lob/features.py:25`(`div, njit`), `lob/features_v2.py:38`(`div, njit`), `lob/queue.py:42`, `lob/sim.py:27`, `lob/ticks.py:21`, `lob/_window.py:14`, `lob/__init__.py:11`(`HAVE_NUMBA`) 이 shim 을 거친다.
  - `research/evolve/kernels.py:20`, `research/evolve/optim.py:33` (`HAVE_NUMBA, njit`)
- 선택 의존성: `pyproject.toml:42` `fast = ["numba>=0.60"]`.

## 2. 공개 API 표

`__all__` 없음(밑줄 모듈이라 내부용 관례). 실제로 쓰이는 이름:

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `HAVE_NUMBA` | `bool` (`_jit.py:20`, 값은 `:26`/`:29`) | — | — | import 시 한 번 정해진다 |
| `njit` | `njit(fn: F) -> F` (`_jit.py:32`) | 컴파일된 dispatcher 또는 `fn` 자체 | numba 컴파일 오류는 **첫 호출 시** | `cache=True, error_model="numpy", nogil=True` |
| `div` | `div(a: float, b: float) -> float` (`_jit.py:43`) | numpy 의미의 몫 | 없음 | 자체가 `@njit` 로 장식됨(`:42`) |
| `F` | `TypeVar` (`_jit.py:18`) | — | — | 타입 보존용 |

## 3. 함수·클래스별 상세

### 3.1 모듈 초기화 블록 (`_jit.py:20-29`)
- 목적: numba 사용 여부를 import 시점에 한 번 결정.
- 단계:
  1. `os.environ.get("KRX_QUANT_CORE_DISABLE_NUMBA")` 가 **참으로 평가되는 문자열**이면 `ImportError` 를 일부러 던진다(`:22-23`).
  2. `import numba as _numba` (`:24`), 성공하면 `HAVE_NUMBA = True` (`:26`).
  3. `ImportError` 면 `_numba = None`, `HAVE_NUMBA = False` (`:27-29`).
- 엣지: 환경변수 값이 `"0"`·`"false"` 여도 비어 있지 않으면 비활성화된다(소견 1). numba 가 설치돼 있으나 import 중 `ImportError` 외의 예외(예: numpy ABI 불일치로 나는 `AttributeError`/`SystemError`)를 던지면 잡지 않고 패키지 import 자체가 실패한다.
- 부수효과: numba import(수백 ms, LLVM 초기화).

### 3.2 `njit(fn)` (`_jit.py:32-39`)
- 목적: numba 유무에 따라 같은 함수 객체 인터페이스를 준다.
- 입력: numba nopython 모드가 받아들이는 부분집합(스칼라 산술·배열 인덱싱·루프)으로만 쓴 파이썬 함수. docstring(`:1-8`)이 이 규율을 명시한다.
- 출력: numba 있음 → `numba.njit(cache=True, error_model="numpy", nogil=True)(fn)` (`:39`) — 지연 컴파일 dispatcher. 원본은 `.py_func` 로 남는다(`tests/research/test_evolve_kernels.py:116` 이 사용). numba 없음 → `fn` 그대로(`:37-38`).
- 알고리즘: 분기 하나.
- 엣지: 타입 추론 실패는 데코레이션 시점이 아니라 **첫 호출 시점**에 터진다. 폴백 환경에서는 같은 코드가 그냥 돈다 — 즉 "numba 에서만 실패" 하는 커널은 `[dev]` 잡에서 잡히지 않고 `[dev,fast]` 잡에서만 잡힌다.
- 복잡도 O(1). 부수효과: `cache=True` 로 `__pycache__` 에 `*.nbi`/`*.nbc` 디스크 캐시를 쓴다.

### 3.3 `div(a, b)` (`_jit.py:42-49`)
- 목적: numba(`error_model="numpy"`)와 순수 파이썬의 0 나눗셈 동작을 일치시킨다. 파이썬 float 는 `ZeroDivisionError` 를 던지지만 numba numpy 모델은 `inf/nan` 을 낸다.
- 입력: float(정수도 동작). 단위 무관.
- 단계:
  1. `b == 0.0` 이면(`:45`, `-0.0` 도 참):
     - `a` 가 NaN(`a != a`) 이거나 0 이면 `nan` (`:46-47`).
     - 아니면 `a` 의 부호와 `copysign(1.0, b)` 의 부호가 같으면 `+inf`, 다르면 `-inf` (`:48`). 따라서 `1/-0.0 → -inf`, `-1/0.0 → -inf`, `-1/-0.0 → +inf` — numpy 와 같다.
  2. 아니면 `a / b` (`:49`). `b` 가 NaN 이면 파이썬도 예외 없이 NaN, `inf/inf` 도 NaN.
- 엣지: `a=±inf, b=0` → `±inf`(부호 규칙대로). 정수 `b=0` 도 `0 == 0.0` 으로 같은 분기.
- 복잡도 O(1). 부수효과 없음.

## 4. 데이터 흐름 명세

```
환경변수 KRX_QUANT_CORE_DISABLE_NUMBA ─┐
numba 설치 여부 ────────────────────────┴→ HAVE_NUMBA, _numba (import 시 1회)
                                              │
커널 소스(fn) ──njit──→ numba dispatcher(cache=True) 또는 fn
                         │
                         └→ backtest.lob.*, backtest.crosssectional, backtest.ticktime,
                            research.evolve.kernels/optim  (float64 배열·스칼라)
div(a,b): float × float → float (numpy 의미, 예외 없음) → lob.features / features_v2
```

## 5. 상태·동시성·I/O

- 전역: `HAVE_NUMBA`, `_numba` — import 후 불변.
- 환경변수: `KRX_QUANT_CORE_DISABLE_NUMBA` (import 시점에만 읽음 — 테스트는 별도 프로세스로 돌린다, `tests/backtest/lob/test_lob_numba_parity.py:3,57-59`).
- 파일: numba 디스크 캐시(`cache=True`). CLAUDE.md 경고대로 **다른 파일의 피호출 커널이 바뀌어도 캐시가 무효화되지 않는다** — 커널을 고친 뒤 결과가 이상하면 `*.nbi`/`*.nbc` 를 지운다.
- 스레드: `nogil=True` 라 컴파일된 커널은 GIL 을 놓는다 — 스레드 풀 병렬이 가능하다. 폴백 경로에서는 GIL 을 잡는다(같은 숫자, 다른 속도).

## 6. 불변 조건과 계약

- **numba 경로와 폴백의 비트 동일성.** 커널은 numba 부분집합으로만 쓰고, 나눗셈은 0 이 될 수 있으면 `div` 로 한다. `error_model="numpy"` 를 바꾸면 numba 경로가 `ZeroDivisionError` 를 던지게 되어 폴백과 어긋난다.
- `njit` 반환물에 `.py_func` 가 있어야 한다(테스트가 원본과 컴파일본을 대조).
- `div` 의 부호 규칙(`copysign` 으로 `-0.0` 구분)은 numpy 와 같아야 한다.

## 7. 리뷰 소견

1. **[Low] `KRX_QUANT_CORE_DISABLE_NUMBA=0` 도 numba 를 끈다** — `_jit.py:22`. 조건이 "값이 비어 있지 않음" 이라 `0`·`false`·`no` 도 비활성화로 읽힌다. 트리거: 운영자가 "끄지 마라" 는 뜻으로 `KRX_QUANT_CORE_DISABLE_NUMBA=0` 을 설정 → 조용히 폴백 경로(수 배~수십 배 느림). 숫자는 같으므로 정확성 문제는 아니다. 제안: `os.environ.get(...,"").strip().lower() not in ("", "0", "false", "no")` 로 해석하고 docstring 에 명시.
2. **[Info] numba import 실패를 `ImportError` 만 잡는다** — `_jit.py:27`. numba 와 numpy 버전이 어긋나면 numba 가 `ImportError` 가 아닌 예외를 낼 수 있고, 그때 `import krx_quant_core.backtest…` 가 통째로 실패한다. "선택 가속" 이라는 성격상 `Exception` 을 잡고 경고 후 폴백하는 편이 일관적이다. 단, 조용한 폴백은 성능 회귀를 숨기므로 `warnings.warn` 을 함께 둔다.
3. **[Info] docstring 과 실제 옵션 불일치** — `_jit.py:33` docstring 은 `njit(cache=True, error_model="numpy")` 라 적었지만 실제 호출(`:39`)은 `nogil=True` 도 준다. 동작 문제는 아니고 문서 정확성 문제다.
4. **[Info] 교차 파일 캐시 무효화 부재** — `_jit.py:39` 의 `cache=True`. numba 의 알려진 한계(CLAUDE.md 에 기록됨)라 코드 결함은 아니나, 커널 수정 PR 의 체크리스트에 "캐시 삭제 후 재실행" 이 들어가야 한다.

## 8. 테스트 커버리지

- 직접 테스트 파일은 없다. `div` 를 직접 호출하는 테스트는 없다(`grep "div(" tests` 결과 0건) — `lob.features`/`features_v2` 골든을 통해 간접 검증된다.
- `tests/backtest/lob/test_lob_numba_parity.py` — 하위 프로세스에서 `KRX_QUANT_CORE_DISABLE_NUMBA=1` 유/무로 같은 계산을 돌려 대조(`:57-59`, `:66` 은 numba 없으면 skip).
- `tests/backtest/lob/test_lob_ceiling_golden.py`, `tests/backtest/lob/test_lob_features_v2.py` — 같은 환경변수 사용.
- `tests/research/test_evolve_kernels.py:113-118` — `.py_func` 와 컴파일본 비교.
- 미검증: `div` 의 `-0.0`·`nan`·`inf` 분기 단위 테스트, 환경변수 값 해석(`"0"`).
