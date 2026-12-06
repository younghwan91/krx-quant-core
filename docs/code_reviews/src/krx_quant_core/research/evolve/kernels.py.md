# `src/krx_quant_core/research/evolve/kernels.py` — 심층 리뷰

> 기준 커밋 c25c58d · 201줄 · 진화 적합도용 njit 커널 — 32비트 정수 해시 난수, 월 합, 이동 블록 부트스트랩, `np.percentile`(linear) 비트 동일 분위

## 1. 역할과 위치

swing-it `research/signals/ga_fast.py` 의 `_h32_py`·`_block_boot_py` 와 뒤따르던 `np.percentile(·, q)` 를 **한 번 호출**로 묶었다
(docstring `kernels.py:1-12`). 목적은 파이썬 접착(`np.unique`·`bincount`·`np.percentile`)이 평가 1회에 0.1ms 넘게 쓰던 것을 없애는 것,
계약은 numpy·swing-it 과 **비트 동일**이다.

- 난수: lowbias32 변형 정수 해시. 곱셈 상수 < 2³¹ 이라 마스크된 32비트 값과의 곱이 int64 를 넘지 않는다(`:8-9`).
- 분위: numpy `_quantile(method="linear")` 와 같은 식 — 가상 위치 `(n-1)·q`, `floor`, `a+(b-a)·γ` (γ ≥ 0.5 면 `b-(b-a)·(1-γ)`) (`:10-11`).

가져다 쓰는 곳: `evolve/__init__.py:18-25`(재수출), 테스트 `tests/research/test_evolve_kernels.py:8`. 소비자 njit 커널은 `*_nb` 별칭을
하위 모듈 경로로 쓴다(`:193-201`).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `HAVE_NUMBA` | `bool` | — | — | `_jit` 재수출 |
| `h32` | `h32(x: int) -> int` | `[0, 2³²)` | — | njit |
| `block_boot` | `block_boot(monthly, block, n_boot, seed) -> ndarray[n_boot]` | 연환산 평균 표본 | (검증 없음) | njit, 입력 검사 없음 |
| `percentile_linear` | `(x, q) -> float` | `np.percentile(x, q)` 비트 동일 | `ValueError`(빈 배열) | NaN 있으면 NaN |
| `block_boot_lower` | `(monthly, block, n_boot, seed, q=2.5) -> float` | 부트스트랩 q 분위 | `ValueError`(월<블록·n_boot<1) | |
| `monthly_sums` | `(x, month_of, t_lo) -> (sums, ids)` | 월 합·월 id | `ValueError`(범위·비감소 아님) | `np.unique`+`bincount` 와 같은 값·순서 |
| `monthly_block_lower` | `(x, month_of, t_lo, block, n_boot, seed, q=2.5, *, min_months=6, short=-1.0) -> float` | 월<min_months 면 `short` | 위 둘의 예외 | swing-it `Engine.evaluate` 의 `lower` |
| `percentile_nb` | `_percentile` 별칭 | | | 검사 없음 |
| `block_boot_lower_nb` | `_block_boot_lower` 별칭 | | | 검사 없음 |
| `monthly_sums_nb` | `_monthly_sums` 별칭 `(x, month_of, t_lo, sums, ids) -> k` | 채운 칸 수 또는 −1 | | 검사 없음 |

## 3. 함수·클래스별 상세

### `h32(x)` — `kernels.py:38-47`
`x & M32` → `x ^= x>>16` → `x = (x*0x7FEB352D) & M32` → `x ^= x>>15` → `x = (x*0x5BD1E995) & M32` → `x ^= x>>16`.
- 음수 입력도 첫 마스크로 `[0, 2³²)` 가 되어 numba(int64 산술 시프트)와 파이썬이 같다. 곱의 최댓값 `(2³²-1)·0x7FEB352D < 2⁶³`.
- 복잡도 O(1).

### `block_boot(monthly, block, n_boot, seed)` — `kernels.py:50-72`
1. `M = len(monthly)`, `nstart = M-block+1`(시작 위치 수), `nb = ceil(M/block)`(블록 수) (`:55-58`).
2. `hs = h32(seed*0x2545F491 + 0x1B873593)` (`:59`). numba 에서 `seed*상수` 가 int64 로 넘쳐 감겨도 하위 32비트는 정확한 곱과 같으므로
   `h32` 첫 마스크 뒤 결과는 파이썬과 동일하다.
3. 표본 b 마다 `hb = h32(hs ^ h32(b + 0x27D4EB2F))` (`:61`).
4. 블록 k 마다 `u = h32(hb ^ h32(3k+1))`, 시작 `st = (u*nstart) >> 32` — `[0, nstart)` 균등(곱-시프트 축소) (`:65-66`).
5. 블록 원소를 `cnt < M` 까지 더한다(마지막 블록 잘림) (`:67-70`) — 덧셈 순서가 swing-it 과 같다.
6. `out[b] = s / M * 12.0` (`:71`).
- 엣지(검증 없음 — `block_boot_lower` 가 대신 검사): `block > M` 이면 `nstart <= 0` → `st` 가 0 이하가 되어 음수 인덱스 접근(파이썬은
  끝에서 감김, numba 는 경계 검사 없음); `block == 0` 이면 `nb` 계산에서 정수 0 나눗셈 — 파이썬 폴백은 `ZeroDivisionError`, numba
  (`error_model="numpy"`, `_jit.py:39`)는 같은 예외를 보장하지 않는다; `M == 0` 이면 `s/M` 이 파이썬 `ZeroDivisionError`, numba 는 NaN.
- 복잡도 O(n_boot · M). 메모리 O(n_boot).

### `_pct_sorted_pair(s2, g)` — `kernels.py:75-82`
두 이웃 `a=s2[0]`, `b=s2[1]` 사이 numpy `_lerp` 식(γ ≥ 0.5 는 `b - d·(1-γ)`).

### `_pct_sorted(s, q)` — `kernels.py:85-103`
정렬된 배열에서 linear 분위. `v` 가 NaN 이면 NaN(`:90-91`), `v >= n-1` 이면 마지막(`:92-93`), `v < 0` 이면 첫(`:94-95`), 아니면 보간.

### `_percentile(x, q)` — `kernels.py:106-120`
1. 원소 하나라도 NaN 이면 NaN (`:109-111`) — numpy 와 같다.
2. `v = (n-1)·q/100`; 범위 끝이거나 음수면 전체 정렬 후 `_pct_sorted` (`:112-114`).
3. 아니면 `lo = floor(v)`, `np.partition(x, lo)` 로 lo 번째 원소, 그다음 원소는 `min(p[lo+1:])` — 정렬 없이 O(n) (`:115-119`).
4. `_pct_sorted_pair` 로 보간(`:120`).
- 엣지: `q` 가 NaN 이면 2단계 조건이 모두 거짓이 되어 3단계 `int(math.floor(nan))` 에 도달한다 — 파이썬 폴백은 `ValueError`, numba 는 정의되지
  않은 정수 변환. `_pct_sorted` 의 NaN 가지(`:90-91`)는 `_percentile` 경로로는 도달하지 않는다. `q` 가 [0, 100] 밖이면 끝값으로 조용히 고정되는데
  `np.percentile` 은 `ValueError` 를 낸다(소견 2).
- 복잡도 O(n) 평균. `np.partition` 은 복사본을 만든다(입력 불변).

### `percentile_linear(x, q)` — `kernels.py:123-128`
float64 연속 배열로 바꾸고 빈 배열이면 `ValueError`, 아니면 `_percentile`. 정수 배열 입력도 float64 로 바뀐다(numpy 도 같은 승격).

### `_block_boot_lower` / `block_boot_lower` — `kernels.py:131-143`
`_percentile(block_boot(...), q)`. 공개판은 `m.shape[0] < block` 또는 `n_boot < 1` 이면 `ValueError` (`:141-142`). `block < 1` 은 검사하지 않는다
(소견 1). 인자를 `int`·`float` 로 강제해 numba 시그니처를 고정한다(`:143`) — 같은 dtype 으로 캐시 재사용.

### `_monthly_sums(x, month_of, t_lo, sums, ids)` — `kernels.py:146-161`
한 번의 선형 스캔으로 연속 같은 월을 합친다. 월 번호가 감소하면 −1 (`:153-154`). 반환 = 월 개수.

### `monthly_sums(x, month_of, t_lo)` — `kernels.py:164-177`
1. `x` float64 연속, 범위 검사 `t_lo < 0 or t_lo+len(x) > len(month_of)` → `ValueError` (`:168-170`).
2. 창만 int64 로 변환(`:171`) — 전체 `month_of` 를 변환하지 않아 빠르다. float `month_of` 는 절단 변환된다.
3. 커널 호출, −1 이면 `ValueError` (`:174-176`). 슬라이스 뷰 반환.
- 엣지: 빈 `x` → 길이 0 배열 둘.

### `monthly_block_lower(...)` — `kernels.py:180-190`
`monthly_sums` → 월 수 < `min_months` 면 `float(short)` → 아니면 `block_boot_lower`. 월 수 ≥ min_months 이지만 < `block` 이면
`block_boot_lower` 가 `ValueError` 를 낸다(`min_months=6`, `block>6` 조합).

### `percentile_nb`, `block_boot_lower_nb`, `monthly_sums_nb` — `kernels.py:193-201`
검사 없는 원판 별칭. 소비자 njit 커널 안에서 호출 가능(`test_evolve_kernels.py:121`).

## 4. 데이터 흐름 명세

```
일별 초과수익 x, month_of(거래일→월 id), t_lo
   └─ monthly_sums ── 창 int64 변환 ── _monthly_sums(선형 스캔) ──> 월 합 mo (k개)
        k < min_months ──> short (-1.0)
        else ──> block_boot(mo, block, n_boot, seed)
                   seed ─h32─> hs ─(b)─> hb ─(k)─> u ─> st=(u·nstart)>>32 ─> 블록 합 ─> ×12/M ─> 표본[n_boot]
                 └─ _percentile(표본, q) ── NaN 검사 ── partition(lo) + min(p[lo+1:]) ── lerp ──> lower (float)
```

## 5. 상태·동시성·I/O

- 전역 상태 없음, 난수 상태 없음(해시 기반 — 같은 `seed` 는 같은 표본, 스레드·프로세스 무관).
- numba: `cache=True`·`nogil=True`·`error_model="numpy"` (`_jit.py:39`). 디스크 캐시는 다른 파일의 피호출 커널 변경으로 무효화되지 않는다
  (CLAUDE.md) — 이 파일 안의 커널끼리는 같은 파일이라 해당 없음. 소비자 커널이 `*_nb` 를 부르면 이 파일을 고친 뒤 소비자 쪽 캐시가 낡을 수
  있다.
- `KRX_QUANT_CORE_DISABLE_NUMBA=1` 이면 같은 코드를 파이썬으로 실행 — 결과 동일(테스트 `:114`).

## 6. 불변 조건과 계약

- `percentile_linear(x, q) == np.percentile(x, q)` 비트 동일(유효한 q ∈ [0, 100], 비어 있지 않은 x).
- `block_boot_lower(m, b, n, s, q) == np.percentile(ga_fast.block_boot(m, b, n, s), q)` 비트 동일.
- `monthly_sums` = `np.unique(return_inverse)` + `np.bincount(weights)` 와 같은 값·같은 순서(비감소 `month_of` 전제, 위반 시 예외).
- numba 경로와 파이썬 경로가 같은 숫자.

## 7. 리뷰 소견

1. **[Low] `block < 1` 이 공개 함수 검사를 통과해 경로별로 다르게 실패한다** — `kernels.py:141-142`, 원인 `:58`.
   트리거: `block_boot_lower(m, 0, 100, 0)` — `m.shape[0] < 0` 은 거짓이라 통과, `block_boot` 의 `(M + block - 1) // block` 이 0 나눗셈.
   파이썬 폴백은 `ZeroDivisionError`, numba 경로는 `error_model="numpy"` 아래에서 같은 예외를 보장하지 않아 두 경로가 갈라질 수 있다
   ("numba 와 폴백이 같은 골든" 계약 위반 소지). 음수 `block` 도 마찬가지. 제안: `block < 1` 이면 `ValueError` 를 검사에 추가(유효 입력 결과 불변).
2. **[Low] `percentile_linear` 가 범위 밖·NaN `q` 를 `np.percentile` 과 다르게 다룬다** — `kernels.py:112-115`, `:123-128`.
   트리거: `percentile_linear(x, 101)` → 최댓값을 조용히 돌려준다(`np.percentile` 은 `ValueError: Percentiles must be in the range [0, 100]`).
   `percentile_linear(x, float("nan"))` → 파이썬 폴백 `ValueError("cannot convert float NaN to integer")`, numba 경로는 정의되지 않은 정수 변환.
   "`np.percentile` 과 비트 동일" 이라는 docstring 이 유효 범위에서만 참이다. 제안: 공개 함수에서 `0 <= q <= 100` 검사 후 `ValueError`
   (유효 입력 출력 불변). `_nb` 판은 성능상 검사 없음 유지.
3. **[Info] `block_boot` 공개 함수에 입력 검사가 없다** — `kernels.py:50-72`. `block > len(monthly)` 이면 `nstart <= 0` 으로 음수 인덱스를 읽는다
   (파이썬: 배열 끝에서 감긴 값, numba: 경계 밖 메모리). `__init__` 이 이 함수를 재수출하므로(`evolve/__init__.py:19`) 소비자가 직접 부를 수 있다.
   검사판 래퍼를 공개하고 njit 원판은 `_block_boot`/`block_boot_nb` 로 두는 것을 제안한다(이름 바꿀 땐 호환 별칭).
4. **[Info] `monthly_block_lower` 의 `min_months` 와 `block` 관계가 검증되지 않는다** — `kernels.py:188-190`. `block > min_months` 이고 월 수가 그
   사이면 `short` 가 아니라 `ValueError` 가 난다. swing-it 기본(`block` ≤ 6)에서는 생기지 않는다.

## 8. 테스트 커버리지

- `tests/research/test_evolve_kernels.py` — `h32` 기준값(`:45`), `block_boot` 비트 동일(`:51`, 시드 파라미터화), 무작위 분위 비트 동일(`:60`),
  NaN·빈 배열(`:71`), `block_boot_lower` = numpy 합성(`:77`), `monthly_sums` = unique+bincount(`:85`), 비정렬 거부(`:98`), `monthly_block_lower`
  short/full(`:103`), numba·파이썬 경로 동일(`:114`), `*_nb` 를 njit 안에서 호출(`:121`).
- 미검증: `block < 1`, `block > M` 인 `block_boot` 직접 호출, `q` 범위 밖·NaN, float `month_of`, 큰 `seed`(int64 넘침) 경로의 numba/파이썬 일치.
