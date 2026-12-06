# `src/krx_quant_core/risk/factor_model.py` — 심층 리뷰

> 기준 커밋 c25c58d · 749줄 · Barra 류 횡단면 팩터 위험모델(노출 표준화 → 제약 WLS 팩터 수익 → EWMA+NW 팩터 공분산 → 특이분산 수축·VRA → `RiskModel`)과 바이어스 검증 통계

## 1. 역할과 위치

- 층: `risk/` 의 순수 numpy 계산층이다. DB·파일·네트워크·환경변수를 보지 않는다. 의존성은 `numpy` 와 표준 라이브러리(`collections.abc`, `dataclasses`)뿐이다(`factor_model.py:21-26`).
- 설계 문서: `docs/superpowers/specs/2026-11-01-portfolio-layer-design.md` §3.1(v0.9.0 포트폴리오 층), §6(실데이터 바이어스 결과, v2→v3 수정), §7(v4 특이위험 VRA 선택지).
- 재수출: `risk/__init__.py:18-31` 이 공개 이름 12개(`FactorReturns`, `RiskModel`, `bias_statistic`, `build_risk_model`, `cross_section_regression`, `ewma_cov`, `factor_returns`, `industry_dummies`, `specific_var`, `specific_var_history`, `specific_vra`, `standardize`)를 그대로 다시 낸다. `MARKET`·`_MAD_TO_SD` 와 `_` 접두 헬퍼는 내보내지 않는다.
- 이 모듈을 import 하는 곳(grep `src/ tests/ scripts/`):
  - `scripts/validate_risk_model.py:26` — `bias_statistic`, `build_risk_model`, `standardize`. 월말 asof 마다 `build_risk_model(R, Xs, lab, cap, msk, a, codes=np.arange(R.shape[0]))` 를 부르고(`scripts/validate_risk_model.py:86`) `m.var(w)` 로 예측 표준편차를 낸다.
  - `tests/risk/test_factor_model.py` — 직접 테스트.
  - `src/` 안에서는 이 모듈을 import 하는 코드가 없다. `data/risk_inputs.py:3` 은 docstring 에서 "이 모듈이 받는 패널을 만든다"고만 적는다. `portfolio/optimize.py:21-22` 는 `RiskModel` 에 묶이지 않고 `X`·`F`·`D`·`names` 속성만 덕타이핑으로 읽는다. `risk/attribution.py` 도 `FactorReturns` 와 같은 모양을 받지만 import 하지 않는다(`attribution.py:10`).
- 소비 레포 쪽: spec §7 기준 swing-it PEAD 최적화 연구(PO-2/PO-3)가 `build_risk_model(..., spec_vra_half_life=...)` 를 쓴다. 이 레포 안에서는 확인할 수 없다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `standardize` | `(raw, cap, mask=None, *, clip=3.0)` | `ndarray (N,)` | `ValueError`: raw·cap 이 1차원·같은 길이가 아님(`:75-76`), mask 길이 불일치(`:80-81`) | 유효 2개 미만이면 전부 NaN, 표준편차 0 이면 유효 자리 0 |
| `industry_dummies` | `(labels)` | `(ndarray (N,G), list[str])` | `ValueError`: labels 가 1차원이 아님(`:134-135`) | 문자열이 아니거나 `""` 인 라벨은 행 전체 0 |
| `cross_section_regression` | `(r, X_style, X_ind, w, *, cap=None)` | `(f (1+G+S,), u (N,))` | `ValueError`: w·cap 길이 불일치(`:190-191`), `_as_2d` 행 수 불일치(`:149-150`) | 유효 행 ≤ 계수 수이면 전부 NaN |
| `FactorReturns` | dataclass `(f, u, names)` frozen, `eq=False` | — | — | `f (T,K)`, `u (N,T)`, `f[0]` 은 항상 NaN |
| `factor_returns` | `(R, X_style, ind_labels, cap, mask=None)` | `FactorReturns` | `ValueError`: R 2차원 아님·cap/mask 모양·스타일 이름 `"market"` 충돌·스타일 패널 모양·라벨 모양(`:294-302`, `:252-256`, `:265-269`) | 날짜 루프 |
| `ewma_cov` | `(F, *, half_life, nw_lags=0)` | `ndarray (K,K)` | `ValueError`: F 2차원 아님(`:345-346`), `nw_lags<0`(`:348-349`), `half_life<=0`(`:328-329`) | 쌍별 결측 처리, 함께 관측 안 된 쌍은 NaN |
| `specific_var` | `(U, *, half_life, shrink=0.3, size=None, n_groups=10)` | `ndarray (N,)` | `ValueError`: U 2차원 아님, shrink ∉ [0,1], size 길이, half_life ≤ 0 | 사전값을 낼 종목이 없으면 전부 NaN |
| `specific_var_history` | `(U, *, half_life, shrink=0.3, size=None, n_groups=10)` | `ndarray (N,T)` | `ValueError`: U 2차원 아님, shrink, size 모양 `(N,T)`, half_life | 열 t = `specific_var(U[:, :t+1], size=size[:, t])` (1e-12) |
| `specific_vra` | `(U, D_hist, weight, *, half_life)` | `float` | `ValueError`: 세 패널 모양 불일치(`:529-530`), half_life ≤ 0 | `T<2` 또는 `B_t` 가 하루도 없으면 NaN |
| `RiskModel` | dataclass `(codes, names, X, F, D)` frozen, `eq=False` | — | `ValueError`: 모양 불일치(`:570-573`) | 메서드 `cov()`, `var(w)`, `decompose(w)` |
| `build_risk_model` | `(R, X_style, ind_labels, cap, mask, asof_index, *, codes=None, cov_half_life=90, spec_half_life=90, nw_lags=2, spec_shrink=0.3, n_groups=10, spec_vra_half_life=None)` | `RiskModel` | `ValueError`: asof 범위(`:647-648`), codes 길이(`:692-693`), 하위 함수 예외 | asof 뒤 열을 먼저 잘라낸다 |
| `bias_statistic` | `(pred_sd, realized, *, window=None)` | `dict{mean,q05,q95,n}` | `ValueError`: 모양(`:720-721`), `window<2`(`:731-732`) | 판정 키 없음 |

## 3. 함수·클래스별 상세

### 3.0 모듈 상수

- `MARKET = "market"` (`:43`): 팩터 이름 첫 자리. `_style_items` 가 스타일 이름과의 충돌을 막는다(`:252-253`).
- `_MAD_TO_SD = 1.4826` (`:44`): 정규분포에서 MAD → σ 환산 계수(1/Φ⁻¹(0.75)).

### 3.1 `standardize(raw, cap, mask=None, *, clip=3.0)` — `:50-97`

- 목적: 한 날짜의 원시 스타일 값(예: log 시총, 모멘텀)을 노출로 바꾼다. 시총가중 평균 0, 동일가중 표준편차 1.
- 입력: `raw (N,)` float, `cap (N,)` 시총(단위 무관, 가중에만 쓴다), `mask (N,)` bool 또는 `None`, `clip` 은 σ̂ 배수.
- 출력: `(N,)` float64. 유효하지 않은 자리는 NaN.
- 알고리즘:
  1. `x`, `c` 를 float64 로 바꾸고 1차원·같은 모양인지 확인한다(`:73-76`).
  2. 유효 집합 `ok = isfinite(x) & isfinite(c) & (c > 0)`, mask 가 있으면 `& mask` 한다(`:77-82`).
  3. `out` 을 NaN 으로 채운다. `ok.sum() < 2` 면 그대로 돌려준다(`:83-85`).
  4. `clip > 0` 이면 `med = median(v)`, `mad = median(|v − med|)` 를 구한다. `mad > 0` 일 때만 `v ← clip(v, med ± clip·1.4826·mad)` 로 윈저한다(`:87-92`).
  5. 시총가중 평균을 뺀다: `v ← v − (cᵀv)/Σc` (`:93-94`).
  6. `sd = v.std()` (ddof=0, **v 자신의 동일가중 평균 둘레**)로 나눈다. `sd == 0` 이면 유효 자리를 0 으로 채운다(`:95-96`).
- 수식: `e_i = (ṽ_i − Σ_j c_j ṽ_j / Σ_j c_j) / sd(ṽ − μ_c)`. 출력의 동일가중 평균은 0 이 아니고(시총가중 평균이 0), 표준편차 1 은 동일가중 평균 둘레의 값이다. Barra USE4 관례와 같다.
- 엣지 케이스:
  - 유효 2개 미만이면 전부 NaN(`:84-85`). 테스트 `test_standardize_degenerate`.
  - 유효값이 모두 같으면 MAD 0 → 윈저를 건너뛰고, 표준편차 0 → 유효 자리 0(`:96`).
  - 절반 넘게 같은 값이면 MAD 가 0 이 되어 윈저가 꺼진다(`:90`). 이산형 스타일(0/1)에서는 의도와 다를 수 있다.
  - `cap` 이 NaN 이거나 0 이하인 종목은 raw 가 유한해도 NaN 이 된다(`:77`).
- 복잡도: median 두 번 O(n)(평균), 그 밖에 O(N).
- 부수효과: 없음. 입력을 바꾸지 않는다(`np.asarray` 뒤 새 배열을 만든다. `np.clip`·뺄셈이 새 배열을 만든다).

### 3.2 `_label_ok(x)` — `:100-101`

- `isinstance(x, str) and x != ""`. `np.str_` 는 `str` 의 서브클래스라 통과한다. `None`·`float('nan')`·정수·`bytes` 는 탈락한다.
- 결과적으로 **정수 업종 코드**는 업종 없음으로 취급된다(§7 소견 4).

### 3.3 `_industry_names(labels)` — `:104-105`

- 라벨 배열(모양 무관, `ravel`)에서 `_label_ok` 인 값의 집합을 정렬한 리스트를 돌려준다.
- 복잡도: O(N·T) 파이썬 반복(집합 컴프리헨션). 정렬 O(G log G).
- `factor_returns` 에서는 `(N, T)` 전체의 합집합이므로, `build_risk_model` 이 먼저 잘라야 asof 뒤 라벨이 이름에 섞이지 않는다(`:655` 이 그렇게 한다).

### 3.4 `_label_index(labels, names)` — `:108-113`

- 라벨 → `names` 안의 위치(int64), 없거나 무효면 -1. 입력과 같은 모양.
- 구현: `np.frompyfunc` 로 원소별 파이썬 람다 `pos.get(x, -1) if _label_ok(x) else -1` 를 부른다(`:112`). 결과 object 배열을 int64 로 바꾸고 `reshape(lab.shape)` 한다(`:113`).
- 복잡도: O(N·T) 파이썬 호출. N=2,500·T=1,000 이면 250만 번이다. `factor_returns` 에서 한 번만 부른다(`:308`).

### 3.5 `_dummies_from_index(idx, G)` — `:116-120`

- `idx (N,)` int → `(N, G)` 0/1 더미. `idx >= 0` 인 행만 1 을 놓는다(fancy indexing, `:118-119`).
- `idx` 가 1차원이라고 가정한다(`idx.shape[0]`). 호출부는 `gidx[:, p]`(`:315`)와 `_label_index(1차원)`(`:124`)뿐이다.

### 3.6 `_dummies(labels, names)` — `:123-124`

- `_dummies_from_index(_label_index(labels, names), len(names))`. `industry_dummies`(`:137`)와 `build_risk_model` 의 asof 노출(`:674`)에서 쓴다.

### 3.7 `industry_dummies(labels)` — `:127-137`

- 공개 헬퍼. 1차원 라벨만 받는다(`:134-135`). 이름은 정렬 순서다. 무효 라벨 행은 전부 0 이다.
- `cross_section_regression` 은 `Xi.sum(axis=1) == 1.0` 이 아닌 행을 뺀다(`:199`). 그래서 업종 없는 종목은 업종이 있는 회귀에서 자동으로 빠진다.

### 3.8 `_as_2d(a, n)` — `:143-151`

- `None` → `(n, 0)` 0 열 행렬. 1차원 → `(n, 1)`. 행 수가 `n` 이 아니면 `ValueError`.
- 3차원 이상 입력은 막지 않는다. 이 경우 뒤의 `np.isfinite(Xs).all(axis=1)`(`:197`)이 2차원 bool 을 만들어 `ok &=` 에서 브로드캐스트 오류가 난다. 내부 호출에서는 일어나지 않는다.

### 3.9 `cross_section_regression(r, X_style, X_ind, w, *, cap=None)` — `:154-230`

- 목적: 한 날짜의 제약 WLS. 시장(전부 1) + 업종 더미 + 스타일에 대해 `min Σ_i w_i u_i²`, 제약은 `Σ_g s_g f_g = 0` 이다(`s_g` = 업종 g 유효 종목 시총 합).
- 입력: `r (N,)` 수익(분수), `X_style (N,S)` 또는 `None`, `X_ind (N,G)` 또는 `None`, `w (N,)` 회귀 가중(관례는 √시총), `cap (N,)` 제약 가중(`None` 이면 `w²`).
- 출력: `f (1+G+S,)` = `[market, 업종…, 스타일…]`, `u (N,)` 잔차(유효 행 밖은 NaN).
- 알고리즘:
  1. 형 변환. `c = w*w` 또는 `cap`(`:184-189`). `w`·`c` 모양을 확인한다(`:190-191`). **`r` 의 차원은 확인하지 않는다.** `n = r.shape[0]` 만 쓴다.
  2. `f`, `u` 를 NaN 으로 초기화한다(`:193-194`).
  3. 유효 행: `r`·`w`·`c` 유한, `w>0`, `c>0`, 스타일 전부 유한, (G>0 이면) 업종 행이 유한하고 합이 정확히 1(`:196-199`).
  4. 유효 행이 없으면 NaN 을 돌려준다(`:200-202`).
  5. 설계행렬 `Z` 를 만든다(`:204-216`):
     - 절편(시장) 열 1.
     - G>0: `s = c[idx] @ Xio` (업종별 시총 합, `:208`). `present` = 유효 종목이 있는 업종(`:209`). `g0 = argmax_{present} s`(시총이 가장 큰 업종, `:210`). `free = present \ {g0}`, `ratio = s_free / s_g0`(`:211-212`). 치환 열 `X_free − X_g0 · ratio` 를 붙인다(`:213`). 근거: `f_g0 = −Σ_{g∈free} (s_g/s_g0) f_g` 를 대입하면 `X_g f_g + X_g0 f_g0 = Σ_{g∈free} (X_g − X_g0 · s_g/s_g0) f_g` 이다.
     - 스타일 열 `Xs[idx]`.
  6. 유효 행 수 ≤ 열 수이면 NaN 을 돌려준다(`:217-218`). 자유도 0 인 정확 적합도 막는다.
  7. 가중: `sw = √w[idx]`, `lstsq(Z·sw, r·sw, rcond=None)` 를 푼다(`:220-221`). 목적함수 `Σ w_i (r_i − Z_i β)²` 와 같다. 즉 실효 가중은 √시총이고, 행 스케일은 시총^{1/4} 이다.
  8. 계수를 되돌린다: `f[0]=β_0`. `f[1+free] = β_{1..nf}`, `f[1+g0] = −ratio·β_free`. `f[1+G:] = β_{1+nf:}`(`:223-228`). 유효 종목이 없는 업종(`present` 밖)은 NaN 으로 남는다.
  9. 잔차 `u[idx] = r − Zβ`(비가중, `:229`).
- 수학적 성질: 치환은 제약을 정확히 소거하므로 해가 KKT 해와 같다(`test_cross_section_constraint_exact_and_matches_kkt`). 같은 이유로 `Σ_{g∈present} s_g f_g = 0` 이 부동소수 정밀도로 성립한다.
- 엣지 케이스:
  - 스타일끼리 공선, 또는 스타일이 시장·업종과 공선(예: 전부 0 인 스타일): `lstsq` 의 최소노름 해(`:221`). 경고는 없다.
  - 업종이 하나만 있으면 `free` 가 비어 업종 열이 추가되지 않고 `f[1+g0] = −(빈 ratio @ 빈 fi) = 0` 이다. 시장 = 그 업종이다.
  - `X_ind` 가 0/1 이 아니어도(분수 소속, 행 합 1) 막지 않는다. 치환식은 여전히 성립한다.
  - `cap` 을 따로 주고 `w` 가 √cap 이 아니면 회귀 가중과 제약 가중이 달라진다. 의도된 자유도다.
- 복잡도: `lstsq`(SVD) O(n·K²), K = 1+nf+S.
- 부수효과: 없음.

### 3.10 `FactorReturns` — `:233-245`

- `frozen=True, eq=False` dataclass다. 필드 `f (T,K)`, `u (N,T)`, `names`. 배열 자체는 가변이라 frozen 은 속성 재할당만 막는다.
- `eq=False` 는 numpy 배열 비교에서 `__eq__` 가 모호한 bool 을 내는 문제를 피한다.

### 3.11 `_style_items(X_style, shape)` — `:248-257`

- 빈 dict 또는 `None` → `([], zeros((0, N, T)))`(`:249-250`).
- 이름은 `str(k)` 이고 dict 순서를 유지한다(`:251`). `"market"` 이 있으면 `ValueError`(`:252-253`).
- `np.stack` 으로 `(S, N, T)` 를 만든 뒤 `arr.shape[1:] != shape` 이면 `ValueError`(`:254-256`). 패널마다 모양이 다르면 `np.stack` 자체가 `ValueError` 를 낸다.
- 메모리: `(S, N, T)` float64 사본. S=10·N=2,500·T=1,250 이면 약 250MB 다.

### 3.12 `_labels_2d(ind_labels, shape)` — `:260-270`

- `None` → `None`. 1차원 `(N,)` 은 T 열로 반복한다(`np.repeat`, `:264-267`). 결과가 `(N, T)` 가 아니면 `ValueError`(`:268-269`).
- 1차원 고정 라벨은 모든 과거 날짜에 **현재 라벨**을 쓴다. 이 방식이 미래 정보를 담는지는 호출부가 책임진다(모듈 docstring `:13` "로더 책임").

### 3.13 `factor_returns(R, X_style, ind_labels, cap, mask=None)` — `:273-321`

- 목적: `t = 1..T−1` 마다 `R[:, t]` 를 `t−1` 열의 노출·업종·시총·마스크로 회귀한다.
- 입력: `R (N,T)` 일간 수익(분수, `R[:, t]` = t−1 종가 → t 종가), `X_style` 이름 → `(N,T)` **이미 표준화된** 패널, `ind_labels (N,)` 또는 `(N,T)`, `cap (N,T)`, `mask (N,T)` bool.
- 출력: `FactorReturns(f (T,K), u (N,T), names)`. `f[0]`·`u[:,0]` 은 NaN 이다.
- 알고리즘:
  1. 모양을 검증한다(`:293-302`).
  2. 스타일 `(S,N,T)` 를 쌓고(`:303`) 라벨을 `(N,T)` 로 만든다(`:304`). 업종 이름 = 전 기간 라벨의 정렬 합집합(`:305`). `names = [market, *업종, *스타일]`(`:306`).
  3. `gidx = _label_index(lab, ind_names)` 를 한 번 만든다(`:308`).
  4. `t = 1..T−1` 마다 `p = t−1` 로 둔다(`:312-313`):
     - `r = R[:, t]` 에서 `mask[:, p]` 가 거짓인 자리를 NaN 으로 바꾼다(`:314`).
     - `xi` = `gidx[:, p]` 의 더미(`:315`). `xs = Xs[:, :, p].T` (N,S)(`:316`). `cp = cap[:, p]`, `w = √cp`(음수 → NaN, errstate 로 경고를 끈다, `:317-319`).
     - `cross_section_regression(r, xs, xi, w, cap=cp)` (`:320`).
- 정렬 규약: f_t 는 X_{t−1} 로 설명한 r_t 다. 날짜 t 회귀가 쓰는 정보는 t−1 열의 노출과 t 열의 수익뿐이다.
- 엣지 케이스:
  - `T == 1` 이면 루프가 없고 전부 NaN.
  - 한 날짜에 어떤 업종의 유효 종목이 없으면 그 업종의 `f[t, j]` 는 NaN 이다. 이 NaN 은 `ewma_cov` 쌍별 처리와 `attribution` 으로 이어진다.
  - 업종 이름에는 전 기간에 등장한 업종이 다 들어간다. 그래서 특정 날짜에 업종이 하나도 없어도 열은 남는다.
  - `R` 이 NaN 인 종목은 그날 회귀에서 빠지고 `u` 도 NaN 이다. 잔차가 NaN 인 날은 `specific_var` 의 관측 수에 들어가지 않는다.
- 복잡도: T × O(n·K²) lstsq, 그리고 매 날짜 `_dummies_from_index` O(N·G) 할당. 메모리 `f (T,K)` + `u (N,T)`.
- 부수효과: 없음.

### 3.14 `_ewma_weights(T, half_life)` — `:327-331`

- `half_life > 0` 이 아니면(NaN 포함, `not NaN > 0` 이 참) `ValueError`(`:328-329`).
- `λ = 0.5^{1/half_life}`, `w = λ^{T−1−t}` (t=0..T−1). 마지막 관측 가중이 1 이다.
- `T == 0` 이면 빈 배열이다.

### 3.15 `ewma_cov(F, *, half_life, nw_lags=0)` — `:334-372`

- 목적: 팩터 수익 `(T,K)` 의 지수가중 공분산에 Newey-West(Bartlett) 자기상관 보정을 더한다. 일 단위다.
- 알고리즘:
  1. `L = int(nw_lags)`. 음수면 `ValueError`(`:347-349`). 실수 2.7 은 조용히 2 로 잘린다.
  2. `wt = _ewma_weights(T, half_life)`, `M = isfinite(F)`, `Fz` = 결측을 0 으로 채운 F, `sw = wtᵀM` (팩터별 관측 가중 합, `:351-354`).
  3. 팩터별 지수가중 평균 `μ_k = Σ_t w_t F_tk / Σ_{t:관측} w_t` (`:356`). 관측이 없는 팩터는 0/0 = NaN 이다.
  4. 편차 `A = F − μ`(관측 자리만, 나머지 0, `:357`). `μ` 가 NaN 인 팩터는 `M=0` 이라 0 으로 남는다.
  5. `gamma(lag)` (`:359-366`): `num = Σ_{t≥lag} w_t a_t a_{t−lag}ᵀ`, `den = Σ_{t≥lag} w_t m_t m_{t−lag}ᵀ`(쌍별 공동관측 가중 합). `den>0` 이면 `num/den`, 아니면 NaN. `lag ≥ T` 면 0 행렬.
  6. `S = Γ_0 + Σ_{l=1..L} (1 − l/(L+1)) (Γ_l + Γ_lᵀ)` (`:368-371`). 마지막에 `0.5(S + Sᵀ)` 로 대칭화한다(`:372`).
- 수식 주의: Γ_l 의 분모가 lag 마다 다르다(`Σ_{t≥l}` 가중만 센다). 쌍마다도 다르다(공동관측). 그래서 결과가 **반정부호라는 보장이 없다**(§7 소견 1).
- 엣지 케이스:
  - 첫 행 NaN(`factor_returns` 의 `f[0]`)은 쌍별 처리로 빠진다(`test_ewma_cov_leading_nan_row_is_ignored`).
  - 관측이 하나뿐인 팩터: 분산 0(편차 0).
  - 함께 관측된 적이 없는 쌍: NaN. 이력이 없는 팩터는 대각까지 NaN 이고, `build_risk_model` 이 이를 dead 로 처리한다.
  - `T == 0`: `wt` 가 빈 배열이고 `sw` 는 0 벡터, `μ` NaN, `gamma(0)` 은 `lag(0) >= T(0)` 이라 0 행렬을 돌려준다. 결과는 0 행렬이다(NaN 이 아니다).
- 복잡도: O((L+1)·T·K²). 메모리 O(T·K).
- 부수효과: 없음.

### 3.16 `specific_var(U, *, half_life, shrink=0.3, size=None, n_groups=10)` — `:375-429`

- 목적: 특이수익 `(N,T)` → 종목별 특이분산 `(N,)`. EWMA 원분산을 규모 그룹 평균 쪽으로 수축한다.
- 알고리즘:
  1. 검증: U 2차원, `0 ≤ shrink ≤ 1`(`:393-397`). half_life 는 `_ewma_weights` 가 검증한다(`:399`).
  2. `M = isfinite(U)`, `nobs = M.sum(1)`, `raw_i = Σ_t w_t u²_it / Σ_{t:관측} w_t` (평균 0 가정, `:400-405`).
  3. `qual = (nobs ≥ half_life) & isfinite(raw)` (`:406`). 기본 half_life=90 이면 유한 잔차가 90개 이상이어야 한다.
  4. qual 이 하나도 없으면 전부 NaN 을 돌려준다(`:408-409`).
  5. 사전값: 전체 평균 `overall = mean(raw[qual])`(`:410-411`). `size` 가 있으면 유한 size 종목을 안정 정렬한다. 순위 r 에 대해 그룹 `⌊r·k/n⌋` 이다(`:418-421`, k = max(1, int(n_groups))). 그룹 안 qual 종목의 raw 평균이 그 그룹 **모든 멤버**의 사전값이다(`:422-426`). qual 이 없는 그룹이나 size 가 NaN 인 종목은 `overall` 로 남는다.
  6. `out = prior`. qual 종목은 `(1−shrink)·raw + shrink·prior` 다(`:427-428`).
- 엣지 케이스:
  - **짧은 이력**: 모든 종목의 `nobs < half_life` 이면 전부 NaN 이다. `build_risk_model` 에서 모든 종목이 `ok` 에서 빠져 빈 모델이 된다(§7 소견 5).
  - 비-qual 종목(nobs < half_life)은 원분산 정보를 버리고 그룹 사전값을 그대로 받는다. 관측이 0개인 종목(예: 상장 전)도 사전값을 받는다. 이 종목들은 `build_risk_model` 에서 `D` 유한 조건을 통과한다. 모델에 남느냐는 마스크·스타일·업종이 정한다.
  - `size` 그룹은 `size` 가 유한한 **전 종목**(유니버스 밖 포함)으로 경계를 정한다.
  - 사전값은 σ² 의 산술평균이라 오른쪽 꼬리에 끌린다. spec §6 M2 가 이미 기록한 한계다(수축 방식은 바꾸지 않았다).
- 복잡도: O(N·T) + 정렬 O(N log N) + O(k·N).
- 부수효과: 없음.

### 3.17 `_shrink_to_size_groups(raw, qual, size, shrink, n_groups)` — `:432-453`

- `specific_var` 단계 4~6 의 복제다. size 가 모두 NaN 이면 그룹 없이 `overall` 만 쓴다.
- `specific_var` 본문(`:410-428`)과 연산 순서가 같다. 두 경로의 1e-12 일치는 `test_specific_var_history_columns_match_specific_var` 가 지킨다. 코드 중복이라 갈라질 위험이 있다(§7 소견 6).

### 3.18 `specific_var_history(U, *, half_life, shrink=0.3, size=None, n_groups=10)` — `:456-499`

- 목적: 날짜마다 그날까지의 데이터만 쓴 `specific_var` 예측 `(N,T)`. `specific_vra` 의 하루 앞 예측용이다.
- 알고리즘:
  1. 검증: U 2차원, shrink 범위, `size` 가 `(N,T)`, `half_life > 0`(`:471-482`). 순서상 size 검사가 half_life 검사보다 먼저다.
  2. 점화식: `num_t = λ·num_{t−1} + u²_t·1[관측]`, `den_t = λ·den_{t−1} + 1[관측]`, `nobs_t += 1[관측]` (`:489-493`).
  3. `raw = num/den`, `qual = nobs ≥ half_life & isfinite(raw)`, `out[:, t] = _shrink_to_size_groups(raw, qual, size[:, t] or NaN, ...)` (`:494-498`).
- 등가성: `num_t/den_t` 는 `specific_var(U[:, :t+1])` 의 `(U2 @ wt)/den` 과 대수적으로 같다(양변의 λ^{T−1} 배율이 약분된다). 부동소수 순서 차이만 있다(docstring `:466-468`).
- 엣지 케이스: 관측이 한 번도 없는 종목은 `den = 0` 이고 `raw` 가 NaN 이라 qual 이 아니다. 사전값이 있으면 사전값을 받는다.
- 복잡도: O(T·(N + N log N + k·N)). `_shrink_to_size_groups` 안의 argsort 가 날짜마다 돈다. N=2,500·T=1,250·k=10 이면 파이썬 루프 1,250 × (그룹 10) 정도다.
- 부수효과: 없음.

### 3.19 `specific_vra(U, D_hist, weight, *, half_life)` — `:502-546`

- 목적: Barra USE4 특이 VRA 승수 `λ_S²` 를 낸다.
- 입력: `U (N,T)` 특이수익, `D_hist (N,T)` 날짜별 특이분산 예측, `weight (N,T)` 횡단면 가중(보통 시총), `half_life`(일).
- 알고리즘:
  1. 세 패널의 모양이 같은지 확인한다(`:529-530`). `T < 2` 면 NaN(`:531-533`).
  2. `z²_{i,t} = u²_{i,t} / D̂_{i,t−1}` (t=1..T−1, `:535`).
  3. 유효: z² 유한, `D̂_{t−1}` 유한 양수, `c_{t−1}` 유한 양수(`:537`).
  4. `B_t² = Σ_i c_{i,t−1} z²_{it} / Σ_i c_{i,t−1}` (`:538-541`). 분모가 0 인 날은 NaN 이다.
  5. 유효한 `B_t` 가 하루도 없으면 NaN(`:542-544`).
  6. `λ_S² = Σ_t w_t B_t² / Σ_t w_t`, `w = _ewma_weights(T−1, half_life)`, B 가 있는 날만 센다(`:545-546`).
- 정보 시점: 날짜 t 의 z 는 `D̂_{t−1}`(t−1 까지의 잔차로 만든 예측)과 `c_{t−1}` 만 쓴다. 미래 누출이 없다.
- 엣지 케이스: 가중이 전부 0 → NaN(`test_specific_vra...` 의 `np.zeros` 사례). `D_hist` 의 앞쪽 half_life 일은 NaN 이라 자연스럽게 빠진다.
- 복잡도: O(N·T).
- 부수효과: 없음.

### 3.20 `RiskModel` — `:552-605`

- 필드: `codes (N,)`, `names (K)`, `X (N,K)`, `F (K,K)`, `D (N,)`. `frozen=True, eq=False`.
- `__post_init__` (`:568-573`): `N, K = X.shape` 를 언팩한다(2차원이 아니면 언팩에서 `ValueError`). `F (K,K)`·`D (N,)`·`len(names)==K`·`len(codes)==N` 을 검증한다. 유한성은 **검증하지 않는다**. `build_risk_model` 이 유한성을 보장하지만, 직접 만든 `RiskModel` 에는 NaN 이 들어갈 수 있다.
- `cov()` (`:575-577`): `X F Xᵀ + diag(D)`. O(N²K) 시간, N² 메모리.
- `_w(w)` (`:579-583`): float64 로 바꾸고 `(N,)` 모양을 확인한다.
- `var(w)` (`:585-589`): `y = Xᵀw`, `yᵀFy + Σ w_i² D_i`. O(NK + K²). N×N 을 만들지 않는다.
- `decompose(w)` (`:591-605`): `factor_var = yᵀFy`, `specific_var = Σw²D`, `by_factor[k] = y_k (Fy)_k`(합 = factor_var, 음수 가능). `zip(..., strict=True)` 라 names 길이가 어긋나면 예외가 난다(`__post_init__` 이 먼저 막는다).
- 부수효과: 없음. 반환 dict 의 값은 파이썬 float 이다.

### 3.21 `build_risk_model(...)` — `:608-694`

- 목적: `asof_index` 열까지만 써서 `r_{asof+1}` 의 위험모델을 만든다.
- 입력 단위: R 일간 분수 수익, cap 원(로그·가중에만 쓴다), 반감기는 거래일 수.
- 알고리즘:
  1. `R` 을 float64 로 바꾸고 `N, T` 를 읽는다. `0 ≤ a < T` 가 아니면 `ValueError`(`:644-648`). **R 의 차원은 확인하지 않는다.** 1차원이면 `N, T = R.shape` 언팩에서 `ValueError` 가 난다.
  2. **먼저 자른다**: `sl = [0, a]`. `Rs`, `caps`, `ms`, `Xs`(각 스타일 `[:, sl]`), 라벨은 `_labels_2d(ind_labels, (N,T))` 뒤 `[:, sl]` (`:649-655`). 이 단계가 비트 단위 미래 차단의 핵심이다(`test_build_risk_model_no_lookahead` 가 asof 뒤를 전부 훼손해도 `_same` 이 참인지 본다).
  3. `fr = factor_returns(Rs, Xs, labs, caps, ms)` (`:657`).
  4. `F = ewma_cov(fr.f, half_life=cov_half_life, nw_lags=nw_lags)` (`:658`).
  5. 규모 `size = log(cap[:, a])` (cap ≤ 0 → NaN, `:659-660`). `D = specific_var(fr.u, half_life=spec_half_life, shrink=spec_shrink, size=size, n_groups=n_groups)` (`:661-662`).
  6. VRA(선택, `:663-668`): `size_hist = log(caps)` 전 열. `Dh = specific_var_history(fr.u, …)`. `D ← D · specific_vra(fr.u, Dh, caps, half_life=spec_vra_half_life)`. `None` 이면 이 블록을 통째로 건너뛰어 v3 와 비트 단위로 같다(`test_build_risk_model_vra_scales_only_D_and_default_is_v3`).
  7. 노출 X (asof 열): `[1, 업종 더미(labs[:, a]), 스타일 v[:, a]]` (`:670-677`). `G = len(names) − 1 − len(Xs)` (`:671`).
  8. 유효 종목 `ok` (`:679-686`):
     - X 전부 유한 & D 유한.
     - 마스크가 있으면 `ms[:, a]`.
     - G>0 이면 업종 더미 합 == 1(업종 없는 종목은 뺀다).
     - dead 팩터(대각이 유한하지 않음 = 이력 없음)에 0 이 아닌 노출을 가진 종목은 뺀다.
  9. F 정리: 비유한 원소 → 0, dead 행·열 → 0 (`:687-689`). **반정부호 복원은 하지 않는다.**
  10. `codes` 가 없으면 `arange(N)` 를 쓴다. 길이가 다르면 `ValueError`(`:691-693`). 이 검사는 모든 계산이 끝난 뒤에 돈다.
  11. `RiskModel(codes[ok], names, X[ok], F, D[ok])` (`:694`).
- 엣지 케이스:
  - `asof_index = 0`: `factor_returns` 가 T=1 이라 f 가 전부 NaN이고, F 전부 dead, D 전부 NaN. 그래서 N=0 인 빈 `RiskModel` 이 된다. 예외는 없다.
  - asof 에 처음 생긴 업종: dead → F 행·열 0, 노출 종목 제외(`test_new_industry_without_history_is_excluded`).
  - 스타일 패널 길이 > T: `[:, sl]` 이 조용히 자른다. 길이 < a+1: `factor_returns` 의 모양 검사가 `(N, a+1)` 기준 메시지로 실패한다. `cap`·`mask` 도 같다(`:651-652`). 사전 모양 검사가 없다.
  - `X_style={}`: `not X_style` 이라 `Xs=None`. `G` 계산의 `0 if Xs is None` 분기로 간다(`:653`, `:671`).
  - `ind_labels` 가 전부 무효: `ind_names=[]`, G=0. 업종 없는 모델이 되고 업종 조건(`:682-683`)도 꺼진다. 오류는 없다.
- 복잡도: `factor_returns` 가 지배한다(T·n·K²). VRA 를 켜면 `specific_var_history` 의 T × 정렬이 더해진다.
- 부수효과: 없음.

### 3.22 `bias_statistic(pred_sd, realized, *, window=None)` — `:700-749`

- 목적: `z = realized/pred_sd` 의 표본 표준편차(ddof=1)를 포트·창마다 내고 그 분포를 요약한다.
- 알고리즘:
  1. 같은 모양이고 1차원 또는 2차원인지 확인한다(`:720-721`). 1차원은 `(1,T)` 로 바꾼다(`:722-723`).
  2. `z = r/p` (p ≤ 0 또는 NaN → NaN, `:725`).
  3. `win = T` 또는 `int(window)` (`< 2` 면 `ValueError`, `:727-732`).
  4. 포트마다, `s = 0..max(T−win,0)` 마다 `seg = z[s:s+win]` 의 유한값이 2개 이상이면 `std(ddof=1)` 를 모은다(`:734-739`).
  5. 값이 없으면 `{nan, nan, nan, 0}`. 있으면 평균·5%·95% 분위·개수(`:740-749`).
- 엣지 케이스:
  - **`window > T`**: `max(T−win,0)+1 = 1` 이라 창 하나 `z[0:win]` = 전체 T 길이를 쓴다. 요청한 창 길이보다 짧은 창이 조용히 한 개 들어간다(§7 소견 3).
  - 창은 한 칸씩 겹친다. 그래서 `n` 은 독립 표본 수가 아니고 q05·q95 는 자기상관된 값들의 분위다(문서 `:711-712` 에 "한 칸씩"이 적혀 있다).
- 복잡도: O(P·(T−win+1)·win) 파이썬 루프. P=1,000·T=1,000·win=21 이면 약 98만 번 반복이다.
- 부수효과: 없음. 판정 키가 없다(숫자만).

## 4. 데이터 흐름 명세

```
[data/risk_inputs.load_risk_inputs]  (로더: t 장 마감까지 알 수 있던 값만)
   ret (N,T) · cap (N,T) · mask (N,T) · sector (N,T, object: str|None) · raw style panels
        │
        ├─ 날짜별 standardize(raw[:,t], cap[:,t], mask[:,t])  → X_style{name: (N,T)}
        ▼
build_risk_model(R, X_style, ind_labels, cap, mask, asof)
   │ ① [:, :asof+1] 로 자름 (미래 차단)
   ▼
factor_returns ── t=1..asof: cross_section_regression(R[:,t] | X[:,t-1], 업종[:,t-1], √cap[:,t-1], cap[:,t-1])
   │                 (제약 Σ s_g f_g = 0 을 최대 업종 g0 치환으로 소거 → lstsq)
   ├─ f (T',K) ──► ewma_cov(half_life=cov_hl, nw_lags) ──► F (K,K) [쌍별 NaN]
   └─ u (N,T') ─┬► specific_var(size=log cap[:,asof]) ──► D (N,)
                └► (옵션) specific_var_history → specific_vra ──► λ_S² ──► D·λ_S²
   │
   ▼ asof 열 노출 X = [1 | 업종더미 | 스타일]
   ▼ ok 필터(마스크·유한·업종 1개·dead 팩터 노출 없음), F NaN→0, dead 행·열 0
RiskModel(codes[ok], names, X[ok], F, D[ok])   ── 일 단위
   │
   ├─► RiskModel.var / decompose / cov   (scripts/validate_risk_model.py: √(H·var))
   ├─► portfolio.optimize(alpha, model, w_prev, ...)   (X·F·D·names 덕타이핑; F 고유분해로 G)
   └─► risk.attribution.factor_attribution(w, X_{t-1}, f, u)   (FactorReturns 와 같은 모양)

검증: bias_statistic(pred_sd = √(H·var), realized = 실현 H일 수익) → {mean,q05,q95,n}
```

## 5. 상태·동시성·I/O

- 전역 가변 상태가 없다. 모듈 상수 두 개뿐이다(`:43-44`).
- 파일·DB·네트워크·환경변수 I/O 가 없다. `np.errstate` 는 블록 범위 컨텍스트라 스레드 로컬이고 밖으로 새지 않는다(`:318`, `:355`, `:365`, `:404`, `:494`, `:534`, `:540`, `:659`, `:664`, `:724`).
- 입력 배열을 바꾸지 않는다. `build_risk_model` 의 `F[dead, :] = 0.0`(`:688`)은 `np.where` 가 새로 만든 배열(`:687`)에 쓴다.
- 반환 dataclass 는 frozen 이지만 배열은 가변이다. 호출부가 `model.F[...] = ...` 로 바꾸면 막지 못한다.
- 스레드 안전: 순수 함수라 동시 호출에 문제가 없다. numpy BLAS 스레드 수는 호출 환경을 따른다(CLAUDE.md "장중 무거운 작업 피함"은 운영 규칙이다).

## 6. 불변 조건과 계약

1. **미래 차단**: `build_risk_model` 의 결과는 `asof_index` 뒤 열의 값(R·스타일·라벨·cap·mask)과 무관하게 비트 단위로 같다(`:649-655`, 테스트로 고정).
2. **정렬**: `f[t]` 는 `X_{t−1}` 로 설명한 `r_t` 다. `f[0]` 은 NaN 이다.
3. **팩터 순서**: `["market", 정렬된 업종…, dict 순서 스타일…]`.
4. **업종 제약**: 유효 업종에 대해 `Σ_g s_g f_g = 0`(s = t−1 시총 합)이 기계 정밀도로 성립한다.
5. **단위**: 공분산·분산은 일 단위다. 연환산은 호출부가 한다(`:18`).
6. **build 결과 유효성**: `X`, `F`, `D` 에 NaN·inf 가 없다(`:679-689`). 반정부호는 **보장하지 않는다**.
7. **VRA 기본 끔**: `spec_vra_half_life=None` 이면 v3 와 비트 동일하다(spec §7, 테스트).
8. **판정 키 없음**: `bias_statistic` 은 숫자만 낸다(CLAUDE.md, `tests/stats/test_stats_sharpe.py` 규칙의 취지).
9. **결측 = 모름**: 표준화·회귀에서 결측은 0 으로 채우지 않고 행째 뺀다(`:17`).
10. 수치 동일성 계약(CLAUDE.md): 위 함수의 기본 출력을 바꾸는 변경은 새 인자·새 함수로 내야 한다.

## 7. 리뷰 소견

1. **[Medium] `F` 가 반정부호라는 보장이 없어 `portfolio.optimize` 가 `ValueError` 로 죽을 수 있다** — `factor_model.py:363-366`, `:687`, 연결 `portfolio/optimize.py:170-172`
   - 문제: `ewma_cov` 는 쌍마다 다른 공동관측 분모로 원소를 따로 추정한다(`:364-366`). `build_risk_model` 은 함께 관측된 적 없는 쌍의 NaN 을 0 으로 바꾼다(`:687`). 쌍별 결측 공분산과 0 채움은 둘 다 반정부호를 깨뜨릴 수 있다. 구체적 반례: 시장·업종A·업종B 의 상관 구조가 `[[1,.9,.9],[.9,1,0],[.9,0,1]]`(A·B 이력이 겹치지 않아 0 으로 채움) 이면 행렬식이 `1 − .81 − .81 = −0.62 < 0` 이라 음의 고유값이 있다. `optimize._factor_root` 는 `evals.min() < −1e-10·max(|evals|,1)` 이면 `ValueError` 를 던진다. 일간 F 원소가 1e-4 대라 scale 이 1 로 고정되고, 허용오차가 절대 1e-10 이다.
   - 트리거: WICS 업종 코드가 창 안에서 바뀌어 두 업종의 f 이력이 겹치지 않거나, 업종이 창 중간에 생겨 공동관측 구간이 팩터마다 다른 패널.
   - 현재 테스트: `test_build_risk_model_shapes_and_validity`(`tests/risk/test_factor_model.py:246`)는 라벨이 전 기간 고정이고 전 업종이 매일 관측되는 경우만 `eigvalsh > −1e-12` 를 본다. `tests/portfolio/test_optimize.py` 는 `StandInModel`(F = AAᵀ + εI, 항상 PD)만 쓴다. `build_risk_model` → `optimize` 경로 테스트가 없다.
   - 제안(미적용): `build_risk_model(..., psd_floor=None)` 같은 새 인자로 고유값 하한 클리핑을 선택할 수 있게 하고 기본은 그대로 둔다(수치 동일성 계약). 또는 `optimize` 쪽에 상대 허용오차와 클리핑 옵션을 둔다. 부분 이력 패널로 `build_risk_model` → `optimize` 를 잇는 통합 테스트를 추가한다.

2. **[Low] VRA 를 켜면 경계일에 정상 모델이 빈 모델로 바뀐다** — `factor_model.py:663-668`, `:542-544`, `:679`
   - 문제: `specific_vra` 가 NaN 을 돌려주면(`B_t` 가 하루도 없음) `D = D·NaN` 이 전부 NaN 이 된다. 그러면 `ok` 가 전부 거짓이라 N=0 인 `RiskModel` 이 예외 없이 나온다.
   - 트리거: asof 열에서 처음으로 어떤 종목의 유한 잔차 수가 `spec_half_life` 에 닿는 경우. `specific_var` 는 asof 에서 qual 종목이 생겨 D 가 유한하다. 하지만 `Dh[:, :a]`(열 0..a−1)는 전부 NaN 이라 `b2` 가 전부 NaN 이고, VRA 를 끄면 종목이 있던 모델이 켜면 비게 된다.
   - 제안: `λ_S²` 가 NaN 이면 `ValueError` 를 던지거나 승수를 적용하지 않는 동작을 새 옵션으로 내고, 문서에 명시한다.

3. **[Low] `bias_statistic(window > T)` 가 창을 건너뛰지 않고 전체 기간 한 값을 낸다** — `factor_model.py:735-736`
   - 문제: `range(0, max(T−win,0)+1)` 이 `s=0` 한 번을 돌고 `row[0:win]` 은 길이 T 로 잘린다. docstring(`:711-712`)은 "길이 `window` 이동 창"이라 적는다.
   - 트리거: `bias_statistic(p, r, window=24)` 에 `T=12` 를 넣으면 `n=1` 이고, 12개월 표준편차가 24개월 창 값처럼 나온다.
   - 제안: `win > T` 면 빈 결과(`n=0`)를 내거나 `ValueError` 를 낸다. 출력이 바뀌므로 새 인자 또는 명시적 오류로 낸다.

4. **[Low] 문자열이 아닌 업종 라벨이 조용히 "업종 없음"이 된다** — `factor_model.py:100-101`, `:105`, `:112`
   - 문제: `_label_ok` 는 `str` 만 받는다. 정수 코드(예: `np.array([10, 20, ...])`)를 넘기면 `ind_names=[]` 라 업종 없는 모델이 만들어진다. 경고도 예외도 없다.
   - 트리거: `build_risk_model(R, X, np.array([10,15,20,...]), cap, mask, a)` 는 names 가 `["market", 스타일…]` 이다.
   - 현재 로더 `data/risk_inputs._sector_panel` 은 object(str|None)를 내므로 실사용 경로에서는 트리거되지 않는다.
   - 제안: 유한한 비문자열 라벨이 있으면 `ValueError` 를 낸다(현재 그 입력은 "업종 없음" 결과를 내지만, 의미 있는 출력이 아니라 오류로 보는 것이 맞다).

5. **[Low] 이력이 `spec_half_life` 보다 짧으면 빈 `RiskModel` 이 예외 없이 나온다** — `factor_model.py:406-409`, `:679`
   - 문제: 유한 잔차 수가 `spec_half_life`(기본 90) 이상인 종목이 하나도 없으면 D 가 전부 NaN 이고 N=0 모델이 된다. 호출부가 `len(m.codes)` 를 확인하지 않으면 빈 북 최적화로 이어진다(`optimize` 에 n=0 입력).
   - 트리거: `build_risk_model(..., asof_index=60)` (기본 반감기 90).
   - 제안: docstring 에 명시하거나, 새 `min_names` 인자로 미달 시 예외를 내게 한다.

6. **[Info] 사전값·수축 로직이 두 곳에 복제돼 있다** — `factor_model.py:410-428` vs `:439-452`
   - 연산 순서가 같아 현재는 1e-12 테스트로 일치가 지켜진다. 한쪽만 고치면 `specific_var_history` 와 `specific_var` 가 갈라진다. `specific_var` 가 `_shrink_to_size_groups` 를 부르게 바꾸면 비트 동일하게 합칠 수 있다(같은 연산 순서). 바꾼 뒤에는 VRA·no-lookahead 테스트로 비트 동일성을 확인한다.

7. **[Info] `build_risk_model` 은 자르기 전에 입력 모양을 검사하지 않는다** — `factor_model.py:651-653`, `:691-693`
   - `cap`·`mask`·스타일 패널의 열 수가 T 보다 많으면 조용히 잘리고, 적으면 `factor_returns` 가 `(N, a+1)` 기준 메시지로 실패한다. `codes` 길이 검사는 전체 계산이 끝난 뒤(`:691`) 돈다. 진입부에서 `(N,T)` 검사를 먼저 하면 메시지가 명확하고 헛계산이 없다(출력 불변).

8. **[Info] 규모 그룹이 유니버스 밖 종목까지 포함한다** — `factor_model.py:660`, `:416-421`
   - `size = log cap[:, asof]` 는 마스크와 무관하다. 그래서 유니버스 밖 소형주가 분위 경계를 움직인다. 사전값 평균은 qual 종목으로만 내지만, qual 은 마스크가 아니라 잔차 관측 수로 정해진다. docstring 에 없는 동작이다. 의도라면 문서화하고, 아니면 새 옵션으로 마스크 기반 그룹을 둔다.

9. **[Info] `standardize` 의 표준편차는 동일가중 평균 둘레다** — `factor_model.py:95`
   - `v` 는 시총가중 평균 0 이고 `v.std()` 는 v 의 동일가중 평균 둘레 편차다. 따라서 출력의 `mean(e²)` 는 1 이 아니다(`1 + (동일가중 평균)²`). Barra 관례와 맞고 docstring("동일가중 표준편차 1")과도 맞는다. 다만 "RMS 1"로 오해하기 쉬워 기록해 둔다.

## 8. 테스트 커버리지

`tests/risk/test_factor_model.py` (476줄):

| 대상 | 테스트 |
|---|---|
| `factor_returns` 참값 복원 | `test_factor_returns_recovers_true_f` (`:86`) |
| `ewma_cov` 참 F 복원·수동 Bartlett 대조·선행 NaN | `test_ewma_cov_recovers_true_F` (`:98`), `test_ewma_cov_matches_manual_bartlett` (`:324`), `test_ewma_cov_leading_nan_row_is_ignored` (`:339`) |
| 제약 정확성·KKT 대조 | `test_cross_section_constraint_exact_and_matches_kkt` (`:124`), `test_factor_returns_constraint_every_date` (`:156`) |
| 업종 없는 WLS·행 부족 | `test_cross_section_without_industries_is_plain_wls` (`:166`), `test_cross_section_too_few_rows_is_nan` (`:179`) |
| 미래 차단·민감도 | `test_build_risk_model_no_lookahead` (`:209`) |
| 모양·유효성·PSD(전 업종 관측) | `test_build_risk_model_shapes_and_validity` (`:235`) |
| 새 업종 dead 처리 | `test_new_industry_without_history_is_excluded` (`:249`) |
| 분산 분해 | `test_decompose_sums_to_var_and_matches_cov` (`:264`) |
| `standardize` | `test_standardize_properties` (`:288`), `test_standardize_degenerate` (`:308`) |
| `industry_dummies` 결측 | `test_industry_dummies_missing_labels` (`:315`) |
| 특이분산 수축·짧은 이력 | `test_specific_var_shrink_and_short_history` (`:347`) |
| 이력 = 반복 `specific_var` (1e-12) | `test_specific_var_history_columns_match_specific_var` (`:372`) |
| VRA 정상상태 ≈ 1·국면 추적·가중 0 → NaN | `test_specific_vra_near_one_when_stationary_and_tracks_regime` (`:389`) |
| VRA 는 D 만 바꾸고 기본 = v3 | `test_build_risk_model_vra_scales_only_D_and_default_is_v3` (`:415`) |
| `bias_statistic` 알려진 배율·시뮬 ≈ 1 | `test_bias_statistic_known_scale` (`:440`), `test_bias_statistic_near_one_on_model_simulated_data` (`:453`) |

그 밖에 `scripts/validate_risk_model.py` 가 실데이터 바이어스 검증을 한다(DB 필요, CI 밖).

테스트하지 않는 경로:
- 부분 이력·라벨 변경 패널에서 `F` 의 반정부호성, 그리고 `build_risk_model` → `optimize` 통합(소견 1).
- `spec_vra_half_life` 를 켰을 때 `λ_S²` 가 NaN 인 경계(소견 2).
- `bias_statistic(window > T)`(소견 3), `window=None` 과 2차원 입력의 조합 일부.
- 비문자열 라벨(소견 4), `asof_index` 가 `spec_half_life` 보다 작은 빈 모델(소견 5), `asof_index=0`.
- `build_risk_model` 의 `X_style={}`/`None` + `ind_labels=None`(시장만) 조합, `codes` 길이 오류, `asof_index` 범위 오류.
- `_as_2d` 의 3차원 입력, `ewma_cov` 의 `nw_lags` 음수·`T < nw_lags` 분기(`:360-361`).
