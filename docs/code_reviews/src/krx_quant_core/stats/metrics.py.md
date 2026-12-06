# `src/krx_quant_core/stats/metrics.py` — 심층 리뷰

> 기준 커밋 c25c58d · 267줄 · 백테스트 성과 지표: 연환산 Sharpe·CAGR·최대낙폭·Newey-West t·리밸런스 기간 요약·Spearman·분위 요약·국면 버킷, 그리고 의미가 다른 두 페어드 부트스트랩(블록 ΔSharpe / 날짜 i.i.d. 평균차).

## 1. 역할과 위치

- 검증 통계층의 성과 지표 정본. swing-it `engine/metrics.py` 를 **수치 동일**로 옮겼다(시그니처·기본값 그대로, `metrics.py:3-5`). `paired_date_bootstrap` 만 scalp-it `validate/compare.py` 의 `paired_bootstrap` 이식이다(`:14-16`).
- `PPY=12`(월간 수익열)는 swing-it 연구 관례 — 일간이면 호출부가 `ppy=252` 를 넘긴다. 기본값을 바꾸면 swing-it 발표 수치가 조용히 바뀐다(`:7-8`).
- 의존: numpy, pandas.
- 사용처(src): `backtest/crosssectional.py:21` → `:140,249`(`summarize_periods`), `:307,314`(`newey_west_t`, `rank_ic` 의 HAC t); `backtest/drift.py:20` → `:73`(`newey_west_t`); `stats/selection.py:26`(`spearman`); `stats/__init__.py:37-49`.

## 2. 공개 API 표

`__all__` (`:24-36`) 11개.

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `PPY` | `12` (`:38`) | int | | 월간 |
| `ann_sharpe` | `(r, ppy=PPY) -> float` (`:41`) | 연환산 SR | | ddof=0, 무위험 0 |
| `cagr` | `(r, ppy=PPY) -> float` (`:50`) | 연복리 | | |
| `max_drawdown` | `(r) -> float` (`:59`) | ≤0 | | 초기자본 1.0 peak |
| `newey_west_t` | `(x, lag: int) -> tuple[float, float]` (`:73`) | `(mean, t)` | | Bartlett HAC |
| `summarize_periods` | `(periods: DataFrame, horizon: int) -> dict` (`:93`) | 7/12키 dict | `KeyError`(열), `ZeroDivisionError`(horizon=0) | 252/horizon |
| `spearman` | `(a: Series, b: Series) -> float` (`:127`) | ρ | | 인덱스 정렬 |
| `quantile_summary` | `(merged: DataFrame, quantiles: int) -> DataFrame` (`:134`) | Q1=최고 | `KeyError`(열) | |
| `regime_buckets` | `(returns: Series, *, n=4) -> list[dict]` (`:153`) | n 개 dict | `ZeroDivisionError`(n=0) | `positive` bool |
| `paired_bootstrap` | `(ret_a, ret_b, *, block=6, n_boot=2000, seed=0, ppy=PPY) -> dict` (`:167`) | CI dict | 인덱스 중복 시 pandas 예외 | 블록, ΔSharpe·ΔCAGR |
| `paired_date_bootstrap` | `(a, b, *, n_boot=2000, seed=0) -> dict` (`:231`) | CI dict | `ValueError`(공통 날짜 없음) | i.i.d., 평균차 |

## 3. 함수·클래스별 상세

### 3.1 `ann_sharpe(r, ppy=PPY)` (`:41-47`)
- 단계: 유한값만(`:43-44`); `size < 2` 또는 `std(ddof=0) < 1e-12` → NaN (`:45-46`); `mean/std·√ppy` (`:47`).
- 단위: 기간 수익(분수). 무위험수익률 차감 없음. 퇴화 문턱 `1e-12` 는 `sharpe.deflated_sharpe_from_sample` 과 같다.

### 3.2 `cagr(r, ppy=PPY)` (`:50-56`)
- `∏(1+r) ** (ppy / n) − 1` (`:56`). 유한값 0개 → NaN. `1+r < 0`(−100% 초과 손실)이 섞여 곱이 음수가 되면 분수 거듭제곱이 NaN(파이썬 `float ** float` 가 음수 밑이면 complex 가 아니라 numpy 스칼라라 NaN + 경고). 곱이 0(−100%)이면 −1.

### 3.3 `max_drawdown(r)` (`:59-70`)
- 단계: 유한값(`:61-62`); 빈 → NaN; `equity = [1.0, cumprod(1+r)…]` (`:68`) — 초기자본을 첫 peak 로 세워 첫 구간 손실을 잡는다(반례 `[-0.20, +0.05, +0.05]` 가 예전에 0.0 이었음, `:65-67`); `peak = maximum.accumulate` (`:69`); `min(equity/peak − 1)` (`:70`).
- 출력: 음수 분수(예 −0.2), 상승만이면 0.

### 3.4 `newey_west_t(x, lag)` (`:73-90`)
- 단계: 유한값(`:79-80`); `n < lag + 2` → `(nan, nan)` (`:82-83`); `d = x − μ`; `var = d·d/n` (`:86`); `k=1..lag` 에 Bartlett 가중 `2(1 − k/(lag+1))·(d[k:]·d[:-k])/n` 누적(`:87-88`); `se = √(var/n)` (`:89`); `(μ, μ/se)`, `se>0` 아니면 t=NaN (`:90`).
- 엣지: `lag=0` → 평범한 t(ddof=0 분산). 음수 `lag` → 루프 없음(평범한 t). Bartlett 가중이라 `var ≥ 0` 보장.
- 복잡도 O(n·lag).
- 하류: `rank_ic` 가 `lag=horizon` 으로 IC 열의 HAC t 를 낸다.

### 3.5 `summarize_periods(periods, horizon)` (`:93-124`)
- 입력: `net`(기간 순수익 분수)·`turnover` 열을 가진 기간표. `horizon` 은 거래일 단위 리밸런스 간격.
- 단계:
  1. 빈 프레임 → 7키 dict(`n=0`, 나머지 NaN) (`:98-101`).
  2. `net = periods["net"].to_numpy()`, `per_year = 252/horizon` (`:102-103`).
  3. `std = net.std()`(ddof=0), `ann = (1+mean)^per_year − 1` (`:104-105`).
  4. 승/패 평균, 손익비(`:106-109`, `:121`).
  5. 반환 12키(`:110-124`): `n`, `sharpe = ann / (std·√per_year)`, `t_stat = mean/(std/√n)`, `mean_net`, `hit_rate`, `cum_net = ∏(1+net) − 1`, `avg_turnover`, `avg_win`, `avg_loss`, `payoff_ratio`, `best`, `worst`.
- 엣지: 비어 있지 않을 때와 비었을 때 **키 집합이 다르다**(소견 1). NaN 을 거르지 않는다 — `net` 에 NaN 이 있으면 `std`·`mean`·`cum_net`·`best`·`worst` 가 NaN, `hit_rate` 는 NaN 을 패배로 센다(소견 3). `horizon=0` → `ZeroDivisionError`.
- `sharpe` 정의는 **복리 연수익 / 연변동성**으로 `ann_sharpe`(산술 평균 기반)와 다르다(소견 5).

### 3.6 `spearman(a, b)` (`:127-131`)
- `len(a) < 2` → NaN; `a.rank().corr(b.rank())` — pandas 평균 순위 + Pearson. **인덱스로 정렬**된 뒤 상관을 잰다(위치가 아님). NaN 은 쌍 단위로 제외.

### 3.7 `quantile_summary(merged, quantiles)` (`:134-150`)
- 단계: 행 수 < `quantiles` → 빈 프레임(열만, `:137-138`); `score` 의 내림차순 `rank(method="first")` 에 `qcut(labels=False)+1` (`:140-141`) — Q1 = 최고 점수, 동점은 등장 순으로 끊어 분위 경계 중복을 피한다; `_q` 별 `n`, `mean_fwd`, `hit_rate`(`fwd_ret>0` 비율) (`:142-149`).
- 엣지: `score` NaN → 순위 NaN → 분위 NaN → groupby 에서 제외. `quantiles=0` → `qcut` 예외.

### 3.8 `regime_buckets(returns, *, n=4)` (`:153-164`)
- 시간순 n 등분(마지막 버킷이 나머지 흡수, `:161`), 버킷마다 `{"start": 첫 인덱스, "mean": nanmean, "positive": mean>0}`.
- 엣지: `len < n` → `[]`. `n ≤ 0` → `len(r) < n` 이 False 이고 `len(r)//0` 에서 `ZeroDivisionError`. 전부 NaN 버킷 → `nanmean` 경고 + NaN, `positive=False`.
- `positive` 는 bool 값 — "숫자만" 원칙의 경계 사례(소견 4).

### 3.9 `paired_bootstrap(ret_a, ret_b, *, block=6, n_boot=2000, seed=0, ppy=PPY)` (`:167-228`)
- 목적: A−B 의 ΔSharpe·ΔCAGR 을 **같은 블록**을 함께 뽑아(짝·자기상관 보존) 재계산, 2.5/97.5 분위 CI 와 P(A>B).
- 단계:
  1. `a = ret_a.reindex(ret_b.index)`, `b = ret_b` → 둘 다 유한한 위치만(`:185-188`). `ret_b` 의 인덱스 순서를 시간 순서로 가정.
  2. `n < block + 1` → NaN 결과(`:190-192`).
  3. `n_blocks = ceil(n/block)`; 회차마다 `rng.integers(0, n−block+1, size=n_blocks)` 를 **순서대로** 뽑아 `starts` 에 채운다(`:193-197`) — 원본의 난수 소비 순서를 보존.
  4. 회차를 `step = max(1, 2^22 // n)` 덩어리로 나눠(임시 배열 ~32MB, `:202-205`) `idx = starts[:, :, None] + offs` 를 펴서 앞 n 개(`:206`); `ab`, `bb` 행렬.
  5. ΔSharpe: 행별 `std(ddof=0)`, `std ≥ 1e-12` 일 때만 `mean/std·√ppy` 아니면 NaN (`:209-214`) — `ann_sharpe` 와 같은 정의.
  6. ΔCAGR: **행마다 `cagr()` 호출**(`:217`) — `prod(axis=1)`·배열 `**` 는 CPU SIMD 경로(AVX-512 곱 축약·SVML pow)에 따라 끝자리가 원본과 달랐다(`:215-216`, CI test-no-numba 에서 발견).
  7. 유한값만 남겨 분위·확률(`:218-228`).
- 엣지: `ret_a`/`ret_b` 인덱스에 중복이 있으면 `reindex` 가 예외. `n_boot=0` → NaN CI. 블록은 순환하지 않는다(시작점이 `[0, n−block]`).
- 복잡도: O(n_boot·n) 시간, 덩어리당 O(step·n) 메모리.

### 3.10 `paired_date_bootstrap(a, b, *, n_boot=2000, seed=0)` (`:231-267`)
- 목적: 같은 날짜의 두 포트폴리오 `mean_excess` 차이의 평균을 i.i.d. 재표본(시장 공통 변동 상쇄).
- 단계: `a.merge(b, on="date", suffixes=("_a","_b"))` (`:253`) — 내부 조인; `diff = mean_excess_a − mean_excess_b` (`:254`); `n == 0` → `ValueError`(폴드 어긋남, 조용한 NaN 금지, `:256-257`); `rng.integers(0, n, size=(n_boot, n))` 로 평균 분포(`:259-260`); `mean_diff`, `ci_low`/`ci_high`(2.5/97.5), `p_greater = P(boot>0)`, `n_dates` (`:261-267`).
- 엣지: NaN 을 거르지 않는다 — NaN 이 하나라도 있으면 그 날을 뽑은 회차는 NaN, `np.percentile` 은 NaN, `p_greater` 는 NaN 을 0 으로 세어 **편향된 숫자**(소견 2). 날짜 중복이 있으면 `merge` 가 데카르트 곱을 만들어 `n_dates` 가 부풀고 같은 날이 여러 번 표본이 된다.
- 메모리 O(n_boot·n).

## 4. 데이터 흐름 명세

```
기간 수익열 r (분수, 월간 기본 PPY=12 | 일간 ppy=252) ─→ ann_sharpe / cagr / max_drawdown ─→ float
IC·일간 수익 x + lag ─→ newey_west_t ─→ (mean, HAC t) ─→ backtest.crosssectional.rank_ic, backtest.drift
backtest.crosssectional 기간표[net, turnover] + horizon(거래일) ─→ summarize_periods ─→ dict(연환산 252/horizon)
Series a, b ─→ spearman ─→ ρ ─→ stats.selection
DataFrame[score, fwd_ret] ─→ quantile_summary ─→ DataFrame[quantile, n, mean_fwd, hit_rate]
Series(시간 인덱스) ─→ regime_buckets ─→ list[{start, mean, positive}]
Series ret_a, ret_b(같은 인덱스) ─→ paired_bootstrap ─→ {d_sharpe_ci, d_cagr_ci, prob_a_better_sharpe, n}
DataFrame[date, mean_excess] ×2 ─→ paired_date_bootstrap ─→ {mean_diff, ci_low, ci_high, p_greater, n_dates}
```

## 5. 상태·동시성·I/O

순수 함수. RNG 는 호출마다 `default_rng(seed)`. I/O 없음. `regime_buckets` 는 전부 NaN 버킷에서 `RuntimeWarning` 을 낸다.

## 6. 불변 조건과 계약

- swing-it/scalp-it 원본과 **수치 동일**(`tests/test_vectorize_parity.py:174` 가 `paired_bootstrap` 을 원본 루프와 대조). `paired_bootstrap` 의 ΔCAGR 은 행별 `cagr()` 호출을 유지해야 한다 — 벡터화하면 CPU 에 따라 끝자리가 바뀐다(`:215-216`). 난수 소비 순서(회차별 `rng.integers`)도 보존.
- `PPY=12` 기본값 불변.
- `max_drawdown` 의 초기자본 1.0 peak 는 버그 수정으로 들어간 계약(`tests/stats/test_stats_metrics.py:213`).
- 퇴화 문턱 `1e-12` 는 `ann_sharpe`·`paired_bootstrap`·`sharpe` 모듈이 공유.

## 7. 리뷰 소견

1. **[Low] `summarize_periods` 의 빈 입력 반환 스키마가 다르다** — `metrics.py:98-101` vs `:110-124`. 트리거: 기간이 하나도 생기지 않은 백테스트(`backtest/crosssectional.py:140,249`)에서 `summary["payoff_ratio"]`·`["best"]`·`["avg_win"]` 을 읽는 소비자가 `KeyError`. 제안: 빈 경우에도 12키를 모두 NaN 으로 채운다 — 비어 있지 않은 경우의 숫자는 바뀌지 않으므로 수치 동일성과 충돌하지 않는다(빈 경우에 키가 **추가**될 뿐).
2. **[Low] `paired_date_bootstrap` 이 NaN 을 거르지 않아 `p_greater` 가 편향된다** — `metrics.py:254,260,265`. 트리거: n=250 일 중 하루의 `mean_excess_a` 가 NaN → 그날을 한 번이라도 뽑은 회차(약 63%)가 NaN → `ci_low`/`ci_high` 는 NaN 이지만 `p_greater = (means > 0).mean()` 은 NaN 을 False 로 세어 최대 ≈0.37 로 눌린다. `mean_diff` 도 NaN. CI 가 NaN 이라 완전히 숨지는 않지만 `p_greater` 만 보는 소비자는 "B 가 낫다" 로 오독할 수 있다. 제안: 머지 후 `diff` 의 비유한값을 제거하고 제거 개수를 반환에 싣거나, NaN 이 있으면 `ValueError`(공통 날짜 없음과 같은 "조용히 넘기지 않는다" 규약). 원본에 NaN 이 없는 입력의 숫자는 불변. 날짜 중복도 같은 자리에서 검사(`a["date"].is_unique`).
3. **[Low] `summarize_periods` 의 NaN 처리 불일치** — `metrics.py:102-117`. 같은 모듈의 다른 함수는 `isfinite` 로 거르지만 여기는 거르지 않는다. NaN 하나로 `sharpe`·`t_stat`·`mean_net`·`cum_net` 이 NaN, `hit_rate` 는 NaN 을 패배로 셈. 원본 동작이면 docstring 에 "net 은 NaN 이 없어야 한다" 를 명시하고, 호출부(`backtest.crosssectional`)가 보장하는지 확인한다.
4. **[Info] `regime_buckets` 가 bool `positive` 를 돌려준다** — `metrics.py:163`. CLAUDE.md "통계 함수는 숫자만" 의 판정 금지 테스트(`_assert_no_boolean_verdict`)를 이 결과에 적용하면 실패한다. docstring 의 "3+/4 양수 기대" 는 문턱 같은 판정 기준까지 암시한다. 이식 출력이라 지우지 말고, 판정 키 테스트에 허용 목록으로 기록한다.
5. **[Info] `summarize_periods.sharpe` 는 비표준 정의** — `metrics.py:105,112`. 분자가 복리 연수익 `(1+μ)^k − 1`, 분모가 `σ·√k`. `ann_sharpe`(`μ/σ·√ppy`)와 같은 수익열에서도 값이 다르다(특히 μ 가 클수록). 키 이름이 같아 레포 간 비교 시 혼동 여지가 있으므로 docstring 에 식을 적는다.
6. **[Info] `cagr` 의 −100% 초과 손실** — `metrics.py:56`. 레버리지 수익열에서 `1+r<0` 이면 곱의 부호에 따라 NaN 이 된다. 경계 동작을 docstring 에 적는 정도로 충분하다.

## 8. 테스트 커버리지

- `tests/stats/test_stats_metrics.py` — `ann_sharpe` 알려진 값·0 분산·빈·단일·NaN·ppy(`:35-53`), `cagr`(`:60-73`), `max_drawdown`(`:80-89`, 첫 구간 손실 `:213`), `newey_west_t` lag0·부족·NaN(`:95-108`), `summarize_periods` 빈·필드·손익비(`:118-133`), `spearman`(`:144-151`), `quantile_summary`(`:163-170`), `paired_bootstrap` 승자·동률·짧음(`:179-194`), `regime_buckets`(`:202-209`), `paired_date_bootstrap` 차이·동일·날짜 짝·불일치 예외·결정성(`:230-262`).
- `tests/test_vectorize_parity.py:174` — `paired_bootstrap` 원본 대조.
- 미검증: `summarize_periods` 빈 경우의 누락 키, NaN 이 섞인 `paired_date_bootstrap`, 날짜 중복, `regime_buckets(n=0)`, `cagr` 음수 곱.
