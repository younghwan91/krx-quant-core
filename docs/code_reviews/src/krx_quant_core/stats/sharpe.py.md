# `src/krx_quant_core/stats/sharpe.py` — 심층 리뷰

> 기준 커밋 c25c58d · 184줄 · 다중검정 보정 수치: Deflated Sharpe(Bailey & López de Prado 2014), PSR, Harvey-Liu 식 Bonferroni t-haircut, 평균의 i.i.d. 부트스트랩 CI. 판정 없이 숫자만.

## 1. 역할과 위치

- 검증 통계층. swing-it `diagnostics/gate_report.py` 에서 **계산 부분만** 옮겼다(`sharpe.py:3-6`). 이식 대응표(`:8-14`): `_bootstrap_ci→bootstrap_mean_ci`, `_expected_max_sharpe_h0→expected_max_sharpe_h0`, `_prob_sharpe→probabilistic_sharpe`, `_t_haircut→t_haircut`, `deflated_sharpe→deflated_sharpe`, `_deflation_block→deflated_sharpe_from_sample`.
- 존재 이유: 같은 N 개 시행에 대해 레포마다 다른 SR0 가 나오면 비교가 무의미하다(`:5-6`).
- 의존: `math.e`, `statistics.NormalDist`(scipy 없음, `:25`), numpy.
- 사용처: `research/sweep.py:48` → `:192`(`deflated_sharpe_from_sample(row[returns_key], self.n_trials)`), `stats/__init__.py:57-64`. 소비 레포(swing-it 게이트 리포트 등).

## 2. 공개 API 표

`__all__` (`:35-42`) 6개.

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `bootstrap_mean_ci` | `(R, *, n_boot: int, seed: int, ci: float) -> tuple[float, float]` (`:50`) | `(lo, hi)` | `n_boot=0` 이면 numpy 예외 가능 | 유한 표본 <2 → NaN 쌍 |
| `expected_max_sharpe_h0` | `(n_trials: int, sr_std: float) -> float` (`:69`) | SR0 | `StatisticsError`(극단 N) | N≤1·sr_std 비유한 → 0.0 |
| `probabilistic_sharpe` | `(sharpe, benchmark, n_obs, skew, kurtosis) -> float` (`:86`) | 확률 | — | 퇴화 → NaN |
| `t_haircut` | `(n_trials: int, *, alpha=0.05) -> dict` (`:105`) | 5키 dict | `StatisticsError`(alpha 범위 밖) | `method` 는 문자열 |
| `deflated_sharpe` | `(sharpe, n_trials, n_obs, skew, kurtosis, *, sr_std=None) -> dict` (`:124`) | 7키 dict | `TypeError`(`n_trials=None`) | |
| `deflated_sharpe_from_sample` | `(R, n_trials) -> dict` (`:162`) | 7키 dict | — | std<1e-12 퇴화 |
| `NAN`, `_EULER_MASCHERONI`, `_NORM` | 모듈 상수 (`:44,46,47`) | | | γ=0.5772156649015329 |

## 3. 함수·클래스별 상세

### 3.1 `bootstrap_mean_ci(R, *, n_boot, seed, ci)` (`:50-66`)
- 목적: 평균의 i.i.d. 부트스트랩 신뢰구간.
- 단계:
  1. `R = asarray(R, float)[isfinite]` (`:58-59`); 길이 <2 → `(nan, nan)` (`:60-61`).
  2. `rng = default_rng(seed)` (`:62`); 인덱스 행렬 `rng.integers(0, n, size=(n_boot, n))` 로 한 번에 재표본 → 행 평균(`:63`).
  3. 분위 `(1-ci)/2·100`, `(1+ci)/2·100` (`:64-65`) — `ci=0.95` 여도 정확히 2.5 가 아님(2.5000000000000022). swing-it 과 비트 동일을 위해 **반올림하지 않는다**(`:55-56`). `np.percentile` 기본(linear) 보간(`:66`).
- 엣지: NaN/inf 는 제거. `ci` 범위 검사 없음(`ci>1` 이면 percentile 이 `ValueError`). `n_boot=0` → 빈 배열 percentile.
- 복잡도: 시간 O(n_boot·n), **메모리 O(n_boot·n)** int64 인덱스 + float 값(소견 2).
- 부수효과: 없음(로컬 RNG).

### 3.2 `expected_max_sharpe_h0(n_trials, sr_std)` (`:69-83`)
- 목적: H0(참 Sharpe=0)에서 N 개 독립 시행 중 최고 Sharpe 의 기댓값 = deflation 벤치마크 SR0.
- 식(`:75`): `SR0 ≈ sr_std · [(1−γ)·Φ⁻¹(1 − 1/N) + γ·Φ⁻¹(1 − 1/(N·e))]`.
- 단계: `n_trials is None or n_trials <= 1 or not isfinite(sr_std)` → `0.0` (`:79-80`); `z1`, `z2` 를 `NormalDist().inv_cdf` 로(`:81-82`); 결합(`:83`).
- 엣지: `sr_std` 가 NaN 이면 **0.0** 을 돌려준다(NaN 이 아님, 소견 1). `sr_std<0` 이면 음수 SR0. `n_trials` 가 약 9e15 이상이면 `1-1/N == 1.0` 이 되어 `inv_cdf(1.0)` 이 `StatisticsError`. float N 도 동작.
- 복잡도 O(1).

### 3.3 `probabilistic_sharpe(sharpe, benchmark, n_obs, skew, kurtosis)` (`:86-102`)
- 식(`:91`): `PSR = Φ((SR − SR*)·√(T−1) / √(1 − γ₃·SR + (γ₄−1)/4·SR²))`, `kurtosis` 는 비초과(정규=3).
- 단계: `n_obs < 2` 또는 비유한 `sharpe` → NaN (`:96-97`); 분모 `denom` (`:98`), `denom <= 0` → NaN (`:99-100`); `z` (`:101`); `Φ(z)` (`:102`).
- 엣지: `skew`/`kurtosis`/`benchmark` 가 NaN 이면 `denom` 또는 `z` 가 NaN → `NormalDist.cdf(nan)` = NaN(`erf(nan)`), 예외 없음. `sharpe` 는 **건당**(비연환산) 값이어야 `√(T−1)` 스케일이 맞다.
- 복잡도 O(1).

### 3.4 `t_haircut(n_trials, *, alpha=0.05)` (`:105-121`)
- 목적: Bonferroni 양측 — 단일 문턱 `t₀ = Φ⁻¹(1−α/2)` 를 `Φ⁻¹(1−α/(2N))` 로 올린다.
- 단계: `base` (`:112`); `n = max(int(n_trials), 1)` (`:113`) — 0·음수는 1로; `adj` (`:114`); dict(`:115-121`): `alpha`, `method="Bonferroni (two-sided)"`, `base_hurdle_t`, `adjusted_hurdle_t`, `haircut_multiple=adj/base`.
- 값 예: α=0.05 → base ≈ 1.95996; N=20 → adj ≈ 3.0233(docstring 의 "N≈20 이면 대략 3.0").
- 엣지: `alpha ≤ 0` 또는 `≥ 2` → `inv_cdf` 의 `StatisticsError`. `n_trials=None` → `int(None)` `TypeError`.
- 반환 dict 에 문자열 값(`method`)이 하나 있다 — 판정 키는 아니다.

### 3.5 `deflated_sharpe(sharpe, n_trials, n_obs, skew, kurtosis, *, sr_std=None)` (`:124-159`)
- 단계:
  1. `n_obs = int(n_obs)` (`:147`).
  2. `sr_std` 미지정이면 H0 하 Sharpe 추정량 표준오차 근사 `1/√(T−1)` (T>1), 아니면 NaN (`:148-149`).
  3. `sr0 = expected_max_sharpe_h0(n_trials, sr_std)` (`:150`).
  4. 반환 dict (`:151-159`): `n_trials`, `observed_sharpe`, `expected_max_sharpe_h0`, `deflated_sharpe = SR − SR0`, `prob_sharpe_gt0 = PSR(SR, 0)`, `prob_deflated_sharpe = PSR(SR, SR0)`(정통 DSR 확률), `t_haircut = t_haircut(n_trials)`.
- 엣지: `n_obs ≤ 1` → `sr_std=NaN` → `sr0=0.0` → `deflated_sharpe = sharpe`(보정 없음), 두 PSR 은 NaN(`n_obs<2`). `sharpe` 가 NaN 이면 관련 필드 NaN, `t_haircut` 은 정상값(`tests/stats/test_stats_sharpe.py:107-112` 가 고정).
- 복잡도 O(1).

### 3.6 `deflated_sharpe_from_sample(R, n_trials)` (`:162-184`)
- 목적: 표본(건당 수익·R-멀티플)에서 SR·왜도·첨도를 계산해 `deflated_sharpe` 로.
- 단계:
  1. 유한값만(`:173-174`), `n = len(R)` (`:175`).
  2. `n < 2` 또는 `std(ddof=1) < 1e-12` → `sr = skew = kurt = NaN` (`:176-177`). 문턱 `1e-12` 는 swing-it 원본의 `== 0` 정확 비교를 고친 것이다 — 0.3 같은 이진 비표현 상수열의 반올림 잔차(≈1e-17)로 Sharpe 가 1e15 대로 폭주했다(`:169-171`, `metrics.ann_sharpe` 와 같은 문턱).
  3. 그 밖: `sr = mean / std(ddof=1)` (`:179-180`); 모집단 `sd = std(ddof=0)` (`:181`); `skew = E[(R−μ)³]/sd³` (`:182`); `kurt = E[(R−μ)⁴]/sd⁴`(비초과, `:183`).
  4. `deflated_sharpe(sr, n_trials, n, skew, kurt)` (`:184`) — `sr_std` 는 기본 근사.
- 엣지: NaN/inf 제거 후 계산(`tests/stats/test_stats_sharpe.py:93`). `std(ddof=1)` 를 두 번 계산(`:176`, `:180`) — 결과 동일, 미세 비용.
- 복잡도 O(n).

## 4. 데이터 흐름 명세

```
R (건당 수익/R-멀티플, float 배열, NaN/inf 허용)
  └─ isfinite 필터 ─→ n, mean, std(ddof=1) → SR(건당) ; std(ddof=0) → skew, kurt(비초과)
        └─ deflated_sharpe(SR, N, n, skew, kurt)
              ├─ sr_std = 1/√(n−1) ─→ expected_max_sharpe_h0(N, sr_std) = SR0
              ├─ probabilistic_sharpe(SR, 0, …)   → prob_sharpe_gt0
              ├─ probabilistic_sharpe(SR, SR0, …) → prob_deflated_sharpe
              └─ t_haircut(N)                      → {base/adjusted hurdle, multiple}
N (시행 수) ← stats.trials.count_trials (원장) ← research.sweep / research.optuna / runtime.runs
R ─→ bootstrap_mean_ci(n_boot, seed, ci) ─→ (lo, hi)
```

단위: SR 은 **비연환산 건당** Sharpe. 확률은 [0,1]. 첨도는 비초과(정규=3).

## 5. 상태·동시성·I/O

- 모듈 상수 `_NORM = NormalDist()` 공유(불변 객체). RNG 는 호출마다 `default_rng(seed)` 로 로컬 생성 — 전역 RNG 상태를 건드리지 않아 재현 가능.
- I/O·스레드 이슈 없음.

## 6. 불변 조건과 계약

- swing-it 원본과 **비트 동일**(이식 대응표 `:8-14`): 분위 식 `(1-ci)/2*100` 비반올림, 모집단 모멘트 관례, `1/√(T−1)` 근사, γ 상수. 예외는 퇴화 문턱(`== 0` → `< 1e-12`)이며 docstring 에 기록돼 있다.
- **판정 키 없음**: 반환 dict 에 `pass`/`fail`/`verdict` 나 bool 값이 없어야 한다(`tests/stats/test_stats_sharpe.py:101`).
- scipy 비의존(`statistics.NormalDist` 로 충분).

## 7. 리뷰 소견

1. **[Low] `sr_std` 가 NaN 이면 SR0 = 0 으로 보고되어 deflation 이 사라진다** — `sharpe.py:79-80` + `:148-150,155`. 트리거: `deflated_sharpe(sharpe=1.2, n_trials=200, n_obs=1, skew=0, kurtosis=3)` → `sr_std=NaN` → `expected_max_sharpe_h0=0.0`, `deflated_sharpe=1.2`(보정 0). 확률 필드는 NaN 이라 완전히 숨지는 않지만, `deflated_sharpe` 키만 읽는 소비자는 "200개 중 최고" 의 부풀림이 0 인 것처럼 본다. `deflated_sharpe_from_sample` 경로는 이때 `sr` 도 NaN 이라 영향이 없다 — 직접 호출 경로만 해당. 원본 동작이므로 기본값은 그대로 두고, `deflated_sharpe` 에서 `n_obs <= 1` 이면 `expected_max_sharpe_h0`/`deflated_sharpe` 를 NaN 으로 내는 것은 출력 변경이라 새 옵션으로만 가능하다. 최소한 docstring 에 "n_obs≤1 이면 SR0=0" 을 명시한다.
2. **[Low] `bootstrap_mean_ci` 메모리가 `n_boot × n` 에 비례** — `sharpe.py:63`. 트리거: 스캘핑 건당 수익 n=200,000, `n_boot=10,000` → 인덱스 행렬 int64 16GB + 값 행렬 16GB. 같은 패키지 `metrics.paired_bootstrap` 은 같은 문제를 회차 덩어리로 나눠 해결했다(`metrics.py:202-206`, 숫자 동일). 제안: 회차 덩어리 루프로 바꾼다 — `rng.integers(0, n, size=(n_boot, n))` 와 행 단위로 같은 난수열을 얻으려면 **같은 순서로** `size=(chunk, n)` 를 연속 호출하면 된다(Generator 의 정수 스트림은 행 우선 연속이라 동일하다는 것은 테스트로 확인해야 한다). 비트 동일 테스트를 함께 넣는다.
3. **[Info] `n_trials=None` 처리 불일치** — `sharpe.py:79` 는 `None` 을 받아 0.0 을 돌려주지만, `deflated_sharpe` 는 `int(n_trials)` (`:152`)와 `t_haircut` 의 `int(n_trials)` (`:113`)에서 `TypeError`. 원장이 없을 때 `None` 을 넘기는 호출부는 결국 실패한다(시끄러우므로 안전). docstring 에 `n_trials` 는 정수 필수라고 적는다.
4. **[Info] 극단 `n_trials` 에서 `StatisticsError`** — `sharpe.py:81-82`. N ≳ 9e15 면 `inv_cdf(1.0)`. 현실적 시행 수에서는 발생하지 않는다.
5. **[Info] `t_haircut` 반환에 문자열 `method`** — `sharpe.py:117`. 숫자만 낸다는 원칙의 경계 사례지만 판정이 아니라 메타데이터다. 현 테스트(`_assert_no_boolean_verdict`)도 통과한다.

## 8. 테스트 커버리지

- `tests/stats/test_stats_sharpe.py` — DSR < raw·N 단조(`:54`), PSR 범위(`:76`), 헬퍼 = 표본 블록(`:83`), 비유한 제거(`:93`), 판정 키 없음(`:101`), 퇴화 NaN 안전(`:107`), 분산 0(`:114`), 근사 0 분산(`:119`), SR0 닫힌 식(`:130`), PSR 정규 사례(`:138`), t-haircut 값(`:148`), 기본 `sr_std`(`:157`), 부트스트랩 결정성(`:166`), 작은 표본 NaN(`:175`).
- 간접: `tests/research/test_sweep.py`(`deflated_sharpe_from_sample` 경유).
- 미검증: `deflated_sharpe` 직접 호출에서 `n_obs≤1`, `ci` 범위 밖, `n_boot=0`, 큰 n 메모리.
