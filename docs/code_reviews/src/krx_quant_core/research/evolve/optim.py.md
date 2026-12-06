# `src/krx_quant_core/research/evolve/optim.py` — 심층 리뷰

> 기준 커밋 c25c58d · 532줄 · BIPOP 재시작 구동기 `bipop` 와 최적화기 백엔드(라이브러리와 비트 동일한 가속 `FastCMAwM`·`CatCMAwM`·순정 `CMAwM`)

## 1. 역할과 위치

`bipop` 은 swing-it `pattern_ga_run.cma_bipop_x0` 과 **같은 재시작 규칙·같은 난수 순서**다(docstring `optim.py:1-21`). 다른 점은 평가가
**배치**라는 것: 세대마다 λ개를 한 번에 묻고, memo 에 없는 키만 처음 나온 순서로 소비자 `evaluate` 에 넘긴다 — 순차 평가와 같은 순서라서 같은
시드면 이력·memo 순서·재시작 기록이 같다.

백엔드(`BACKENDS = ("cmawm", "catcmawm", "cmawm_lib")`, `:38`):
- `cmawm` — `FastCMAwM`: `cmaes.CMAwM` 상속. 세대당 `B·diag(D)` 한 번, 이산 부호화 일괄, scipy 없을 때 `chi2_ppf`·`norm_cdf` 를 스칼라 원본
  (+memo, chi2 는 numba 판을 원본과 비트 대조 후 사용). **cmaes 가 정확히 0.13.1 이 아니면 라이브러리 경로로 폴백**(`:39`, `:149`, `:262-264`).
- `catcmawm` — `cmaes.CatCMAwM`: Real 연속, Ordinal 정수, Choice 범주. 범위 밖 Real 은 잘림.
- `cmawm_lib` — 순정 `cmaes.CMAwM`(대조용).

가져다 쓰는 곳: `evolve/__init__.py:26`(`BACKENDS, BipopResult, FastCMAwM, bipop`), 테스트 `tests/research/test_evolve_optim.py:12`
(`cmaes = pytest.importorskip("cmaes")`, `:10`). 의존: `evolve/space.py`(`Space`, `layout`), `_jit`(`HAVE_NUMBA`, `njit`), 선택 `cmaes`(`[evo]`·`[dev]` 에 `==0.13.1`).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `BACKENDS` | `tuple[str, ...]` | — | — | |
| `FastCMAwM` | `FastCMAwM(*args, **kwargs)` (`cmaes.CMAwM` 과 같은 인자) | `_FastCMAwM` 인스턴스 | `ImportError`(cmaes 없음) | 클래스처럼 쓰는 공장. `ask_batch(k)` 추가 |
| `make_backend` | `(backend, *, space, mean, sigma, lam, seed, cov0, bounds, steps) -> _Backend` | 어댑터 | `ValueError` | `__all__` 에 있으나 패키지 재수출 안 함 |
| `BipopResult` | dataclass `(hist_x, hist_values, hist_keys, memo, restarts)` | | | `best_index/key/value/payload`, `uniq`, `curve`, `top` |
| `bipop` | `(evaluate, space=None, *, budget, seed, x0=None, x_restart=None, sigma0=0.3, stall=True, backend="cmawm", canonical=None, keyfn=None, n_cont=None, disc_sizes=None) -> BipopResult` | | `ValueError`(backend·차원 정보·평가 길이), `ImportError` | **최대화** |

## 3. 함수·클래스별 상세

### `_cmaes()` — `optim.py:42-48`
`import cmaes` 실패 시 설치 안내 `ImportError`.

### `_chi2_ppf_bisect(q)` — `optim.py:55-78`
`cmaes._stats.chi2_ppf`(df=1) 스칼라 원본과 같은 연산 순서의 100회 이분법. `q<0.9` 는 `erf(sqrt(m/2)) < q`, 그 외 `erfc(...) > 1-q` 로 판정.
`q==0` → 0, `q==1` → inf. 범위 [0, 100] 밖 근은 100 근처로 수렴(원본과 같음).

### `_jit_chi2(chi_py)` — `optim.py:81-93`
numba 가 있으면 `njit(_chi2_ppf_bisect)` 를 만들고, 고정 시드 `20261011` 의 q 806개(균등 400, 1 근처 200, 0 근처 200, 경계 6)에서 원본과
`!=` 비교 — 하나라도 다르면 `None`(원본 사용). 첫 호출 때 컴파일 + 806회 이분법 비용.

### `_STATS` / `_fast_stats()` — `optim.py:96-136`
프로세스 전역 1회 생성.
- `chi2_ppf(q)` (`:112-123`): 배열을 원소별로 memo(`dict[float,float]`, 4096 초과 시 비움) 조회 후 계산. 0-d 입력이면 스칼라.
- `norm_cdf(x, loc, scale)` (`:125-133`): 브로드캐스트 후 원소별 `cdf_py`. memo 없음.
- 엣지: NaN q 는 dict 키로 매번 miss(NaN ≠ NaN)라 memo 에 계속 쌓이다가 4096 에서 비워진다.

### `_ask_k(opt, k)` — `optim.py:139-142`
라이브러리 `ask()` k 번 → `(평가용 x 배열, tell 용 원 x 배열)`.

### `_make_fast_cls()` — `optim.py:145-265`
`cmaes.__version__ in ("0.13.1",)` 를 `FAST` 로, scipy 부재(`_cmawm.chi2_ppf is _stats.chi2_ppf`)를 `no_scipy` 로 판정해 내부 클래스
`_FastCMAwM` 을 정의한다. 버전이 다르면 `RuntimeWarning` 후 라이브러리 경로.

#### `_FastCMAwM.ask_batch(k)` — `optim.py:157-212`
`FAST` 가 아니면 `_ask_k`. 아니면:
1. `B, D = cma._eigen_decomposition()`, `BD = B.dot(diag(D))` — 라이브러리가 표본마다 하던 것을 한 번(`:169-170`).
2. 난수 상태 저장(`:176`). 블록 크기 `max(64, 8k)`.
3. 표본 s 마다: 필요하면 `Z = rng.randn(block, n)` 을 뽑고 근사 `C = (mean + sigma·Z@BD.T)[:, ci]` 로 상대 허용 `1e-9·(1+|C|)` 밖인 행을
   **확실히 범위 밖**(`bad`)으로 표시(`:185-190`).
4. `tries == n_max_resampling` 이면 라이브러리처럼 한 번 더 뽑아 `_repair_continuous_params` 로 고침(`:194-197`).
5. 아니면 `bad` 행은 건너뛰고(시도 수만 증가), 후보 행은 **라이브러리와 같은 `BD.dot(z)`** 로 다시 계산해 정확히 판정(`:198-204`).
6. 끝나면 상태를 되감고 `rng.randn(used, n)` 으로 쓴 만큼만 전진(`:206-207`) — 레거시 `RandomState` 의 가우스 캐시까지 같은 상태.
7. 이산 축은 `_encode_discrete_params` 로 일괄 부호화(`:209-211`).
- 불변: 근사 판정은 걸러내기에만 쓰고 수용 판정은 정확한 곱으로 하므로, 허용폭이 부동소수 합 순서 오차보다 크면 라이브러리와 같은 행을 받는다.
- 복잡도: 세대당 O(block·n²) 행렬곱 + 수용 행 O(k·n²).

#### `_FastCMAwM.tell(solutions)` — `optim.py:214-260`
`cmaes.CMAwM.tell`(0.13.1) 코드 사본. `FAST` 가 아니면 `super().tell`. scipy 가 없으면 `_fast_stats` 판 `chi2_ppf`·`norm_cdf`, 있으면 라이브러리
전역(`:221`). 이산 축의 평균 보정·`_A` 갱신 식은 원본과 같은 순서(`:228-260`). 라이브러리 모듈 전역을 패치하지 않는다(`test_evolve_optim.py:148`).

### `FastCMAwM(*args, **kwargs)` / `_FAST_CLS` — `optim.py:268-276`
첫 호출에 클래스를 만들어 전역 캐시. 이후 인스턴스화.

### `_Backend.tell(tokens, values)` / `should_stop()` — `optim.py:284-298`
`(token, -value)` 목록을 라이브러리에 넘기고(최소화 규약), 라이브러리가 **제자리 정렬한** 목록 위 파이썬 `min` 의 부호 반전을 세대 최고로 돌려준다
— NaN 이 섞여도 swing-it 과 같은 위치 의존(`:288-295`).

### `_CMAwMBackend` — `optim.py:301-308`
`ask_batch` 가 있으면 쓰고 없으면(`cmawm_lib`) `_ask_k`. 토큰 = 원 x 행 리스트.

### `_CatBackend` — `optim.py:311-346`
- `__init__` (`:314-328`): Real → `x_space=[[0,1]]`, Ordinal → `z_space=range(k)`, Choice → `c_space=max(2,k)`(1수준 Choice 는 2범주로). 평균은
  Real·Ordinal 부분만, 공분산 `diag(scale²)`.
- `ask_batch` (`:330-346`): 표본마다 `ask()`, Real 을 x 에, Choice 원핫을 로짓 자리에(1수준이면 1.0), Ordinal 을 z 에. 토큰 = 해 객체.

### `make_backend(...)` — `optim.py:349-359`
`cmawm`/`cmawm_lib` → `FastCMAwM`/`cmaes.CMAwM(mean, sigma, bounds, steps, seed, population_size=lam, cov=cov0.copy())`; `catcmawm` → `_CatBackend`
(`bounds`·`steps`·`cov0` 무시); 그 밖 `ValueError`.

### `BipopResult` — `optim.py:366-405`
- `best_index` = `np.argmax(hist_values)` — 이력 순서 첫 최대(`:377-379`).
- `best_key`, `best_value`, `best_payload`(= memo 의 payload) (`:381-391`), `uniq = len(memo)` (`:393-395`).
- `curve(marks)` = 누적 최대의 표식 지점 값 + 마지막(`:397-400`).
- `top(k)` = memo 값 내림차순 안정 정렬 상위 k `(값, payload)` (`:402-405`).
- 엣지: `hist_values` 에 NaN 이 있으면 `np.argmax` 가 **첫 NaN 위치**를 고른다(소견 1). 이력이 비면(`budget<=0`) `best_*` 는 `ValueError`, `curve` 는
  `IndexError`(`ms=[0]` → `c[-1]`).

### `_default_keyfn(space, canonical)` — `optim.py:408-414`
`decode` → (있으면) `canonical(G)`(제자리 수정 허용) → `keys(G).tolist()`, payload = `list(G)` (G 행 뷰).

### `bipop(...)` — `optim.py:417-532`
준비(`:433-457`):
1. backend 검증, `space` 가 있으면 `n_cont, disc_sizes` 를 거기서; 없으면 인자 필수(`:433-438`).
2. `keyfn` 없으면 `space` 필수, 기본 keyfn(`:439-442`).
3. `bounds, steps = layout(...)`, `dim`, `scale`, `cov0 = diag(scale²)` (`:443-446`).
4. `dim_eff` = catcmawm 이면 유전자 수, 아니면 배치 차원(`:449`). `lam0 = 4 + int(3·ln(dim_eff))` (`:451`).
5. `rng = default_rng(seed)`, 상태 초기화(`:450-457`).

`run_batch(XE)` (`:459-478`): keyfn → 배치 안에서 memo 에 없는 키의 **첫 등장 위치** 목록 → `evaluate(payloads)`(값 또는 `(값, 진입 수)`) → 길이 검사 →
memo 기록 → 배치 전체의 값·진입 수를 memo 에서 조회, `hk` 에 키 추가.

재시작 루프(`:480-531`):
1. 평균 = 경계 안 균등(`rng.random(dim)`) — `x_restart` 가 있으면 그 풀에서 하나(`rng.integers`)로 **덮어씀**(난수는 항상 소비) (`:481-484`).
2. 첫 런: `lam0`, `sigma0`, `x0` 가 있으면 평균 = `x0`(클립) (`:485-488`).
3. 이후: `small_used < large_used` 면 small(`lam = max(2, int(lam0·(0.5·large_pop/lam0)^(u²)))`, `sig = sigma0·10^(−2·U)`), 아니면 large(`large_pop *= 2`)
   (`:489-496`).
4. 백엔드 생성, 백엔드 시드 = `rng.integers(2³¹−1)` (`:497-499`).
5. 세대 루프: `should_stop` → 정체(`since >= 10 + ceil(30·dim_eff/lam)`) → `k = min(popsize, 남은 예산)` → `ask_batch` → `run_batch` → 이력 추가 →
   `k < popsize` 면 tell 없이 종료(마지막 부분 세대) → `tell` → 개선(`> run_best + 1e-12`) 여부로 `since` 갱신(`:500-525`).
6. 재시작 기록 `{regime, popsize, sigma, evals, gens, why, zero_frac}`, small/large 사용량 누적(`:526-531`). 첫 런은 large 로 센다.
- 엣지 케이스:
  - `budget` 은 **물은 표본 수**(memo 적중 포함)다 — 고유 평가 수는 `uniq`.
  - `evaluate` 가 튜플을 돌려주면 `(값, 진입 수)` 로 해석한다(`:468`) — 값을 튜플로 돌려주는 소비자는 오해된다(소견 3).
  - `evaluate` 가 `n` 개 대신 다른 수를 돌려주면 `ValueError` (`:471-472`); 진입 수 길이가 다르면 `zip(strict=True)` 의 `ValueError`.
  - `dim_eff == 0`(유전자 없음) → `math.log(0)` `ValueError`.
  - 새 백엔드가 첫 검사에서 바로 `should_stop` 이면 `used=0` 인 재시작이 기록되고 large 쪽이 계속 두 배가 된다 — 진행 보장 장치가 없다(현실적 트리거는 확인
    못 함, Info).
- 복잡도: 평가 횟수 = `uniq`; 이력 O(budget·dim) 메모리.

## 4. 데이터 흐름 명세

```
seed ─ default_rng ─┬─ 재시작마다: 평균(균등 | x_restart 풀 | x0), regime(first/small/large), λ, σ, 백엔드 시드
                    │
                    └─> make_backend ── FastCMAwM / CMAwM / CatCMAwM
세대: ask_batch(k) ──> XE (k, dim) ──keyfn──> keys, payloads
                                  │ memo 미적중(첫 등장 순) ──> evaluate(payloads) ──> (vals[, counts]) ──> memo[key]=(v, c, payload)
                                  └ 배치 전체 값 = memo 조회 ──> hist_x / hist_values / hist_keys
      tell(tokens, vals) ──(−v 최소화, 라이브러리 정렬)──> 세대 최고 ──> 정체 카운터
종료(budget/should_stop/stall) ──> restarts[...] ──> BipopResult(hist, memo(처음 본 순), restarts)
      best_index = argmax(hist_values) · top(k) = memo 안정 정렬
```

## 5. 상태·동시성·I/O

- 파일·환경변수 직접 접근 없음. numba 디스크 캐시는 `_jit.njit` 를 통해(`_chi2_ppf_bisect` 컴파일본).
- 전역: `_STATS`(chi2/cdf 함수와 memo dict), `_FAST_CLS`. 여러 스레드가 동시에 첫 생성하면 두 번 만들어질 수 있으나 결과는 같다. memo dict 의 동시
  변경은 CPython 에서 안전하지만 값 계산이 중복될 수 있다.
- RNG: `bipop` 의 `np.random.default_rng(seed)`(재시작 결정), 백엔드는 각자 `seed=rng.integers(...)` 로 레거시 `RandomState`(cmaes 내부). `ask_batch` 는
  그 상태를 저장·복원·전진시켜 라이브러리와 같은 상태를 유지한다.
- 경고: cmaes 판이 다르면 `RuntimeWarning`(`:262-264`).

## 6. 불변 조건과 계약

- `FastCMAwM` 은 cmaes 0.13.1 에서 라이브러리 `CMAwM` 과 **비트 동일한 궤적**(ask 값·tell 후 평균·`_A`·σ·난수 상태)을 낸다(`test_evolve_optim.py:123`, `:279`).
- `bipop` 은 swing-it `cma_bipop_x0` 과 같은 `hist_x`·`hist_values`·memo 순서·재시작 기록을 낸다(백엔드 `cmawm`·`cmawm_lib`, `:163`; NaN 적합도 포함 `:245`).
- `evaluate` 는 memo 에 없는 표현형만, 처음 나온 순서로 받는다 — 같은 표현형을 두 번 평가하지 않는다.
- 이력 길이 = `budget`(정확히).

## 7. 리뷰 소견

1. **[Medium] 적합도에 NaN 이 있으면 `best_*` 가 NaN 행을 "최고" 로 고른다** — `optim.py:377-379`, 연쇄 `:381-391`, `:397-405`.
   트리거: 소비자 `evaluate` 가 진입 0건 등으로 어떤 표현형에 NaN 을 돌려준다(테스트 `test_evolve_optim.py:245` 가 이런 적합도를 정상 입력으로 다룬다).
   `np.argmax` 는 NaN 을 최대로 취급해 첫 NaN 위치를 돌려주므로 `best_value` 가 NaN, `best_payload` 가 NaN 표현형이 된다. `curve` 는
   `np.maximum.accumulate` 가 NaN 을 전파해 NaN 이후 전부 NaN, `top` 은 NaN 키가 섞인 정렬이라 순서가 입력 순서에 의존한다. 이력·재시작은 swing-it 과
   같아도(비트 동일 계약 유지) 결과 요약이 무의미해진다. 제안: 기존 property 는 그대로 두고(swing-it 동일성 보존) `best_index_finite`·`top(k,
   skip_nan=True)` 같은 새 API 를 추가하거나, 최소한 `best_value` 가 NaN 이면 경고.
2. **[Low] numba chi2 사용 여부를 표본 806개로만 판정한다** — `optim.py:81-93`.
   트리거: numba 의 `math.erf`/`erfc` 구현이 CPython 과 특정 인수에서 1ulp 다르면, 이분법의 비교(`erf(...) < q`)가 그 지점에서 다른 가지로 가고 결과가
   달라진다. 표본에 그 q 가 없으면 `_jit_chi2` 는 numba 판을 채택하고 `tell` 의 `_A`·평균이 라이브러리와 미세하게 갈라질 수 있다(비트 동일 계약). 실제
   사용 q 는 `1−2·margin` 과 `1−2·modified_cdf`(`[2e-10, 1−2e-10]`)다. 현재 CI 의 비트 동일 테스트(`:123`, 3 시드 × 150 세대)가 그 경로를 지나지만 소비 레포의
   다른 공간·마진 값은 덮지 않는다. 제안: chi2 호출 빈도가 세대당 몇 번뿐이므로(memo 포함) 이득 대비 위험을 다시 재 보고, 유지한다면 numba 판의 결과를
   memo 미적중 때마다 원본과 대조하는 디버그 플래그를 둔다.
3. **[Low] `evaluate` 의 튜플 반환이 "(값, 진입 수)" 로 고정 해석된다** — `optim.py:467-468`.
   트리거: 소비자가 `return tuple(fits)` 로 값만 돌려준다. 새 표현형이 2개면 `vals, cnts = fits[0], fits[1]` 로 풀려 `len(np.asarray(fits[0]))` 에서
   `TypeError: len() of unsized object`, 그 밖 개수면 언패킹 `ValueError` — 원인과 먼 메시지다. 제안: `isinstance(out, tuple) and len(out) == 2 and
   np.ndim(out[0]) == 1` 일 때만 쌍으로 해석하고, 아니면 "값 배열 또는 (값, 진입 수) 쌍을 돌려줘야 한다" 는 `TypeError`.
4. **[Info] `budget` 의미가 docstring 에 없다** — `optim.py:417-432`, `:510`, `:515`. 예산은 memo 적중을 포함한 물은 표본 수다(`test_evolve_optim.py:203` 이 고정).
   고유 평가 수(`uniq`)와 다르다는 점을 docstring 에 적는 것이 좋다(비용 추정 때 혼동).
5. **[Info] 진행 없는 재시작에 대한 방어가 없다** — `optim.py:503-506`, `:480`. 갓 만든 백엔드가 즉시 `should_stop` 이면 `n_eval` 이 늘지 않은 채 재시작이
   반복되고 large 쪽 `large_pop` 이 두 배씩 커진다. 현재 백엔드·σ 범위(`sigma0·10^[−2,0]`)에서 실제로 발생하는 입력은 확인하지 못했다. `used == 0` 인 재시작이
   연속 N 번이면 `RuntimeError` 를 내는 방어를 제안한다(정상 경로 불변).
6. **[Info] `make_backend` 공개 여부 불분명** — `optim.py:36` 의 `__all__` 에는 있고 패키지 `__init__` 에는 없다.

## 8. 테스트 커버리지

- `tests/research/test_evolve_optim.py` — `FastCMAwM` 과 라이브러리 비트 동일(ask·tell·평균·`_A`·σ, `:123`), 라이브러리 전역 미패치(`:148`), swing-it 기준
  `bipop` 동일(이력·memo 순서·재시작·`best_index`·`top`, 백엔드 2 × 시드 2, `:163`), 예산 정확·사용자 keyfn(`:203`), catcmawm 개선 스모크(`:222`)·1수준 Choice(`:237`),
  NaN 적합도에서 이력·재시작 동일(`:245`), 진입 수 None(`:273`), 재표본 한도 소진 가지 비트 동일(`:279`).
- 모듈 전체가 `importorskip("cmaes")` 아래다 — `cmaes==0.13.1` 이 `[dev]` 에 있어 CI 에서 돈다.
- 미검증: NaN 이 있을 때 `best_*`·`curve`·`top`(소견 1), cmaes 다른 판의 폴백 경고 경로, scipy 가 있는 환경의 `tell`(`:221` 의 라이브러리 함수 가지 —
  `[portfolio]` CI 잡에서 cvxpy 가 scipy 를 끌어오면 간접 실행), 튜플 반환 evaluate, `budget<=0`, `dim_eff==0`.
