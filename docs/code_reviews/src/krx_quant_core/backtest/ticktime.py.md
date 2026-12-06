# `src/krx_quant_core/backtest/ticktime.py` — 심층 리뷰

> 기준 커밋 c25c58d · 122줄 · 불규칙 틱 시각 위 "직전 W초"·"다음 H초" 창 연산(두 포인터·단조 덱 njit 커널)

## 1. 역할과 위치

`backtest.lob` 은 빈 초를 포함한 고정 간격 초 격자 위 커널이다. 체결 단위 연구(scalp-it `tick_sanity`·`filter_counterfactual`·`volume_spike_scalp`)는
틱 시각 그대로 창을 쓰는데, 그 루프가 순수 파이썬이라 하루 233종목에 수십 초가 걸렸다. 같은 알고리즘·같은 덧셈 순서를 numba 로 옮겨 원본과
**비트 단위로 같은 값**을 낸다(13만 틱 기준 직전 창 21×, 미래 창 119×)(`ticktime.py:1-9`). 시각은 `data.CodeDay.sec` 같은 오름차순 초.

사용처: src 안 호출자 없음(`grep` 결과 이 파일뿐). `backtest/__init__.py` 도 재수출하지 않는다 — `from krx_quant_core.backtest.ticktime import ...`.
테스트 `tests/backtest/test_ticktime.py`, `tests/data/test_data_review_fixes.py:138-145`.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `trailing_sums` | `(ts, *values, window: float)` | `(sums f64[k, n], count i64[n])` | `ValueError`(window≤0, ts 비유한·감소·다차원, 길이 불일치), `ValueError`(values 없음 — `np.vstack`) | |
| `forward_max_last` | `(ts, price, horizon: float)` | `(fmax f64[n], last i64[n])` | `ValueError`(horizon<0, ts 검사, 모양 불일치) | **미래를 본다**(라벨 전용) |
| `_check_ts` | `(ts) -> f64[n]` | | `ValueError` | 사적 |
| `_trailing`, `_forward` | njit 커널 | | | 사적 |

`__all__ = ["forward_max_last", "trailing_sums"]` (`ticktime.py:21`).

## 3. 함수·클래스별 상세

### `_check_ts(ts)` — `ticktime.py:24-32`

1. float64 연속 변환(`:25`). 정수 초(int32 등)도 float 로.
2. 1-D 아니면 `ValueError`(`:26-27`), 비유한(nan/inf) 있으면 `ValueError`(`:28-29`), 감소 구간이 있으면 `ValueError`(`:30-31`). 같은 값(동시각)은 허용.
- 정렬 검사가 있어 두 포인터 커널의 전제(비감소)를 보장한다.

### `_trailing(ts, vals, window)` — `ticktime.py:35-55` (`@njit`)

- 입력: `ts` f64[n](비감소), `vals` f64[k, n], `window > 0`(래퍼 보장).
- 알고리즘(원본 `_orig_trailing` 과 같은 순서, `tests/backtest/test_ticktime.py:15-38`):
  1. 누적기 `acc[k] = 0`, 왼쪽 포인터 `left = 0`(`:42-43`).
  2. 틱 `i` 마다 `acc[j] += vals[j, i]`(`:45-46`) — **먼저 더하고**,
  3. `lo = ts[i] − window`; `ts[left] <= lo` 인 동안 `acc[j] −= vals[j, left]`, `left++`(`:47-51`) — 창 밖으로 빼기.
  4. `count[i] = i − left + 1`, `out[:, i] = acc`(`:52-54`).
- 창 정의: `(ts[i] − window, ts[i]]` — 왼쪽 열림. 같은 시각의 뒤 틱은 아직 더해지지 않았으므로, 같은 초 틱이 여러 개면 **그 초 안에서 앞선 틱까지만**
  포함된다(행 순서 의존).
- 경계:
  - `window > 0` 이라 `ts[i] > lo` 가 항상 참 → `left <= i` 보장(배열 끝을 넘지 않음, 래퍼 주석 `:70`).
  - `n == 0` → 빈 결과.
  - **nan/inf 값의 영구 오염**: 어떤 `vals[j, i]` 가 nan 이면 `acc[j]` 가 nan 이 되고, 그 틱이 창을 벗어날 때 `nan − nan` 도 nan 이라 이후 **모든**
    합이 nan 이다. inf 도 빠질 때 `inf − inf = nan`. 원본과 같은 동작(소견 1).
  - 누적 덧셈·뺄셈이라 긴 하루에서 부동소수 잔차가 쌓인다(원본과 비트 동일이 목적이므로 의도된 동작).
- 복잡도 O(n·k), 메모리 O(n·k).

### `trailing_sums(ts, *values, window)` — `ticktime.py:58-75`

1. `not window > 0` 이면 `ValueError`(`:69-70`) — nan window 도 걸린다.
2. `_check_ts`(`:71`).
3. `values` 를 float64 로 `vstack` → 연속 (k, n)(`:72`). `values` 가 하나도 없으면 `np.vstack([])` 가 `ValueError`(메시지가 불친절).
4. 열 수가 `len(ts)` 와 다르면 `ValueError`(`:73-74`).
5. 커널 호출(`:75`). 평균·비율은 호출부가 `sums / count` 처럼 같은 식으로 낸다(`:63-64`).
- `values` 원소가 2-D 면 `vstack` 이 행을 펼쳐 k 가 늘어난다(검사 없음).

### `_forward(ts, price, horizon)` — `ticktime.py:78-104` (`@njit`)

- 출력: `fmax[i]` = 창 안 최고가, `last[i]` = 창 안 마지막 틱 인덱스, 창이 비면 nan·−1.
- 알고리즘(원본 `_orig_forward`, `tests/backtest/test_ticktime.py:41-...`):
  1. `dq`(인덱스 덱, 가격 내림차순), `head/tail`, 오른쪽 포인터 `r`(`:85-88`).
  2. 틱 `i` 마다 `hi = ts[i] + horizon`; `ts[r] <= hi` 인 동안 `r > i` 인 것만 덱에 push(꼬리에서 `price <= price[r]` 인 것 pop) 후 `r++`(`:90-97`).
  3. head 에서 `dq[head] <= i` 인 것 만료(`:98-99`).
  4. `r − 1 > i` 면 `last[i] = r − 1`, 덱이 비지 않았으면 `fmax[i] = price[dq[head]]`(`:100-103`).
- 창 정의: **인덱스** `i` 이후이고 `ts <= ts[i] + horizon` 인 틱. docstring(`:110`)은 `(ts[i], ts[i] + horizon]` 라고 하지만 실제로는 `ts[j] == ts[i]` 인
  뒤 틱(같은 초의 나중 체결)도 포함된다 — 원본도 같다(`r > i` 조건). 1초 절삭 데이터에서는 같은 초 틱이 흔하다(소견 2).
- 경계: `horizon == 0` 허용 → 같은 시각의 뒤 틱만. `price` nan: 덱 비교 `<=` 가 False 라 nan 이 덱에 남을 수 있고, head 가 nan 이면 `fmax` 가 nan.
  `last[i] >= 0` 인데 덱이 비는 경우는 없다(마지막으로 push 한 `r−1 > i` 는 항상 덱에 있음).
- 복잡도 O(n), 메모리 O(n).

### `forward_max_last(ts, price, horizon)` — `ticktime.py:107-122`

1. `not horizon >= 0` → `ValueError`(nan 포함, `:116-117`).
2. `_check_ts`, `price` float64 연속, 모양 불일치 `ValueError`(`:118-121`).
3. 커널. MFE·종가수익은 호출부가 `fmax/entry − 1`, `price[last]/entry − 1` 로(`:112-113`).

## 4. 데이터 흐름 명세

```
CodeDay.sec (int, 오름차순 초)  ── _check_ts ──> ts f64[n]
values: strength f64[n], volume[n], buy_vol[n], ...  ── vstack ──> vals f64[k, n]
   └─ _trailing(window) → sums f64[k, n] (창 (ts−W, ts] 의 합, 같은 초 뒤 틱 제외), count i64[n]
        └─ 호출부: mean = sums/count, buy_ratio = buy/vol  (scalp-it tick_sanity.trailing_features 와 비트 동일)
price f64[n]
   └─ _forward(horizon) → fmax f64[n] (인덱스 > i, ts ≤ ts[i]+H 의 최고가), last i64[n]
        └─ 호출부: MFE = fmax/entry − 1, close_ret = price[last]/entry − 1   (라벨 전용 — 미래를 본다)
```

## 5. 상태·동시성·I/O

상태 없음. 최상위 `krx_quant_core._jit.njit`(`ticktime.py:19`) — `cache=True`, `nogil=True`. 교차 파일 커널 호출 없음.

## 6. 불변 조건과 계약

- scalp-it `tick_sanity` 원본과 **비트 동일**(덧셈 순서까지) — `test_ticktime.py:79-104`.
- numba ↔ 폴백 동일: 커널에 나눗셈이 없어 `error_model` 차이가 개입하지 않는다. CI 의 numba 없는 잡이 같은 원본 대조를 폴백으로 돈다.
- `forward_max_last` 는 미래 정보 — 특징으로 쓰면 look-ahead(`:114`).

## 7. 리뷰 소견

1. [Low] 값 배열의 nan 한 개가 그 뒤 하루 전체 합을 nan 으로 만든다 — `ticktime.py:45-51`. 예: 오전 9:01 체결 하나의 `strength` 가 nan 이면 그 뒤 모든
   틱의 `sums[strength]` 가 nan(창을 벗어나도 회복 안 됨). `ts` 는 유한성을 검사하지만(`:28`) `values` 는 검사하지 않는다. 원본 동작이라 기본은 유지하고,
   제안: 래퍼에서 `np.isfinite(v).all()` 이 아니면 `ValueError`(유효 입력 출력 불변) — 또는 docstring 에 "값은 유한해야 한다" 명시.
2. [Low] 미래 창 정의의 docstring 불일치 — `ticktime.py:110` vs `:93`. "`(ts[i], ts[i]+horizon]`" 은 시각 기준 열린 구간처럼 읽히지만 실제로는 인덱스 기준
   (`j > i`)이라 같은 초의 뒤 틱이 포함된다. 1초 절삭 데이터에서 `horizon=1` 라벨은 같은 초 나중 체결을 포함한다. 동작은 원본과 같으니 docstring 을
   "`j > i` 이고 `ts[j] <= ts[i]+horizon`" 으로 고치는 것을 제안. 직전 창(`trailing_sums`)도 같은 초 안에서는 행 순서에 따라 포함 여부가 갈린다는
   점을 적을 만하다.
3. [Info] `values` 가 비면 `np.vstack` 의 오류 — `ticktime.py:72`. 메시지가 "need at least one array to concatenate" 라 원인이 드러나지 않는다.

## 8. 테스트 커버리지

- `tests/backtest/test_ticktime.py`
  - `:79-89` `trailing_sums` 원본 대조(seed 3 × window {1,10,60,600}, 같은 초 다수인 합성 하루 4,000틱).
  - `:92-104` `forward_max_last` 원본 대조(horizon {1,5,30,300}).
  - `:107-113` 감소 ts·모양 불일치 예외, 빈 창 → nan·−1.
- `tests/data/test_data_review_fixes.py:138-145` — `window=0`, nan ts, 음수 horizon 예외.
- 미검증: nan/inf 값의 전파, 빈 `values`, `horizon=0`.
