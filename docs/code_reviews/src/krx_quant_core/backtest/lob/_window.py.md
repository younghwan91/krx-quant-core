# `src/krx_quant_core/backtest/lob/_window.py` — 심층 리뷰

> 기준 커밋 c25c58d · 57줄 · 미래 창 nan 무시 최댓값/최솟값을 단조 덱으로 O(n) 에 내는 njit 커널

## 1. 역할과 위치

원본(scalp-it 80·95번)은 지평 `h` 만큼 배열 전체를 `fmax`/`fmin` 으로 겹쳐 O(n·h) 였다(7,200초 지평이면 한 종목·하루에
배열 패스 7,200번). 최댓값은 덧셈 순서가 없는 "고르는" 연산이라 덱으로 바꿔도 비트 단위로 같다(`_window.py:1-7`).

사용처:
- `backtest/lob/ceiling.py:29,47` — `_future_extreme`(lo=2), `window_max`(lo=0, `ceiling.py:123`).
- `backtest/lob/features.py:26` — `forward_labels` 의 라벨(범위 밖).
- 테스트: `tests/backtest/lob/test_lob_window.py:10`.

사적 모듈(밑줄)이라 패키지 재수출은 없다. `__all__ = ["forward_extreme"]` (`_window.py:16`).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `forward_extreme` | `(x, lo: int, h: int, *, largest: bool)` | `NDArray[float64]` (len n) | `ValueError`(`lo < 0`) | 모듈 `__all__` 에만 있음 |
| `_forward_extreme` | `(x: f64[n], lo: int, h: int, largest: bool)` | `f64[n]` | — | `@njit` 커널 |

## 3. 함수·클래스별 상세

### `_forward_extreme(x, lo, h, largest)` — `_window.py:19-47` (`@njit`)

- 목적: `out[t] = nanmax(x[t+lo : t+lo+h])` (`largest=False` 면 nanmin). 창 뒤쪽은 `n` 에서 잘리고(짧아진 창도 값을 낸다),
  창 안이 비었거나 전부 nan 이면 nan.
- 입력: `x` float64 1-D 연속 배열(래퍼가 보장), `lo ≥ 0`(래퍼가 검사), `h` 임의 정수.
- 알고리즘:
  1. `out` 을 nan 으로 채운다(`:22`). `h <= 0` 이면 바로 반환 — 빈 창(`:23-24`).
  2. 덱 `dq`(int64, 길이 n)와 `[head, tail)` 포인터(`:25-27`). head 쪽이 가장 큰 인덱스(먼저 만료), tail 쪽이 가장 최근에 넣은
     작은 인덱스.
  3. `t` 를 `n-1` 에서 0 으로 거꾸로 돈다(`:29`). 새로 창에 들어오는 원소는 `i = t+lo`(`:30`) — `i < n` 이고 nan 이 아니면(`v == v`,
     `:33`) push. push 전에 tail 쪽에서 자기보다 "못한"(largest 면 `<= v`, 아니면 `>= v`) 원소를 pop(`:34-39`).
  4. 창의 오른쪽 끝 `last = t+lo+h-1`(`:42`)을 넘는 인덱스를 head 에서 만료(`:43-44`).
  5. 덱이 비지 않았으면 `out[t] = x[dq[head]]`(`:45-46`).
- 경계:
  - `n == 0` → 빈 배열(루프 없음).
  - nan 원소는 덱에 들어가지 않으므로 nan 무시 의미가 된다. 전부 nan 이면 덱이 비어 nan.
  - 동점: `<=`(largest)·`>=`(smallest) 로 pop 하므로 같은 값이면 **더 작은 인덱스(새 원소)** 가 남는다. 값이 같아 출력엔 영향 없다.
  - `lo` 가 `n` 이상이면 아무것도 push 되지 않아 전부 nan.
  - `-0.0` 과 `0.0` 이 같은 창에 있으면 `<=` 비교가 참이라 어느 부호가 남는지는 인덱스 순서에 따른다. 가격 경로(양수)에서는 무관하다.
- 복잡도: 각 인덱스가 최대 한 번 push·pop → O(n), 메모리 O(n).
- 부수효과: 없음.

### `forward_extreme(x, lo, h, *, largest)` — `_window.py:50-57`

1. `lo < 0` 이면 `ValueError`(`:54-55`) — 음수면 과거를 보게 된다.
2. `np.ascontiguousarray(x, dtype=np.float64)`(`:56`) — float32 경로(`build_second_grid` 의 path)도 float64 로 올린다. 이미 float64
   연속이면 복사 없음(원본 공유, 커널은 읽기만 한다).
3. `int(lo)`, `int(h)`, `bool(largest)` 로 numba 타입을 고정해 커널 호출(`:57`).
- `h` 는 검사하지 않는다 — 0 이하는 커널이 전부 nan 으로 처리.
- 입력이 2-D 면 커널의 `x.shape[0]` 기준으로 돌다가 `x[i]` 가 배열이 되어 numba 타이핑 오류/파이썬 비교 오류가 난다(검사 없음).

## 4. 데이터 흐름 명세

```
x: float32/float64 [n] (초 격자 bid 또는 ask; nan = 호가 없음)
  └─ ascontiguousarray(float64)
       └─ _forward_extreme(lo, h)  ── 뒤→앞 스캔, 단조 덱
            └─ out float64 [n]: out[t] = extreme(x[t+lo .. min(t+lo+h, n)-1]) or nan
상류: grid.build_second_grid path["bid"/"ask"], features 내부 배열
하류: ceiling.oracle_long/short(best_bid/best_ask/lo_ask/lo_bid), ceiling.window_max, features.forward_labels
```

## 5. 상태·동시성·I/O

상태 없음. numba `cache=True`, `nogil=True` 이므로 다중 스레드에서 GIL 없이 병렬 호출 가능(입력 공유·출력 독립).

## 6. 불변 조건과 계약

- **원본 O(n·h) 누적 `fmax/fmin` 과 비트 동일**(`_window.py:5-6`). 고르는 연산이라 성립한다.
- numba/폴백 동일: 커널은 정수 인덱싱·비교만 쓴다(나눗셈 없음). CI 의 numba 없는 잡이 같은 브루트포스 대조를 통과해야 한다.
- 창 잘림 의미: 뒤가 모자라도 값을 낸다. 꽉 찬 창만 원하면 호출부가 자른다(`ceiling.window_max` 가 `out[n-h+1:] = nan`).

## 7. 리뷰 소견

1. [Low] 잘린 창도 값을 내는 의미가 docstring 한 곳(`_window.py:3`)에만 있다 — `forward_extreme` 래퍼 docstring(`:53`)은 "없으면 nan"
   만 말한다. 호출부(`ceiling._future_extreme`)가 장 마감 근처에서 지평 H 보다 짧은 창으로 천장을 내는 원인이 이것이다
   (`ceiling.py.md` 소견 참고). 제안: 래퍼 docstring 에 "창이 `n` 에서 잘리면 남은 구간의 극값" 을 명시.
2. [Info] 입력 차원 검사 없음 — `_window.py:56`. 2-D 입력은 불친절한 오류로 끝난다. 사적 모듈이라 우선순위 낮다.

## 8. 테스트 커버리지

- `tests/backtest/lob/test_lob_window.py:26-38` — `largest`×`lo∈{0,1,2}`×`h∈{1,2,3,7,50,400}`×seed 3개를 `np.nanmax/nanmin` 브루트포스와
  `assert_array_equal` 로 대조(동점 많은 반올림 정규값, nan 30%, 긴 nan 구간 포함).
- `:41-45` — 빈 입력, `h=0` 전부 nan, `lo=-1` 예외.
- numba/폴백: 별도 하위 프로세스 대조는 없지만 CI 의 `[dev]`(numba 없음) 잡에서 같은 브루트포스 테스트가 폴백 경로로 돈다.
- 간접: `test_lob_ceiling_golden.py` 의 원본 대조.
