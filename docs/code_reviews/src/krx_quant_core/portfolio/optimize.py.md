# `src/krx_quant_core/portfolio/optimize.py` — 심층 리뷰

> 기준 커밋 c25c58d · 437줄 · 팩터 위험모델 위의 제약 평균-분산 리밸런스 한 번(cvxpy, 선형 + 3/2 제곱 충격 비용, Clarabel 재시도)

## 1. 역할과 위치

- 층: `portfolio/` 의 최적화층이다. `costs/impact.py`(비용식)와 위험모델(`risk/factor_model.RiskModel` 또는 같은 속성을 가진 객체) 위에 있다. 위험모델은 import 하지 않는다. `X`·`F`·`D`·`names` 속성만 덕타이핑으로 읽는다(`optimize.py:21-22`, `:242-252`).
- import: `numpy`, `krx_quant_core.costs.impact.{participation, sqrt_impact_bp, trade_cost_bp}`(`:37`). cvxpy 는 `optimize()` 안에서 지연 import 한다(`:188-195`, `:237`). scipy 는 cvxpy 의존성이라 cvxpy 가 있으면 있다고 보고 함수 안에서 import 한다(`:304`).
- 선택 의존성: `pyproject.toml:50` `portfolio = ["cvxpy>=1.5"]`. 상한이 없다. CI `ci.yml:44` 는 `[dev,fast,portfolio]` 잡에서만 cvxpy 를 설치한다. `[dev]` 잡에서는 `pytest.importorskip("cvxpy")`(`tests/portfolio/test_optimize.py:26`)로 skip 된다.
- 재수출: `portfolio/__init__.py:7` 이 `Constraints`, `CostParams`, `OptResult`, `optimize` 를 다시 낸다.
- 이 모듈을 쓰는 곳(grep `src/ tests/ scripts/`): `tests/portfolio/test_optimize.py` 뿐이다. `costs/impact.py:72` 는 docstring 에서 참조만 한다. src·scripts 안에 호출부가 없고, 소비 레포(swing-it PEAD 최적화 연구, spec §7)가 쓴다.
- 설계: `docs/superpowers/specs/2026-11-01-portfolio-layer-design.md` §3.3.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `CostParams` | dataclass frozen `(trade_date: date, market, half_spread_bp, y=1.0)` | — | — | `y=1.0` 은 보정 전 자리표시값 |
| `Constraints` | dataclass frozen, 14개 필드(§3.3) | — | — | 기본값 = `Σw=1`, `w≥0` |
| `OptResult` | dataclass frozen `(weights, expected_alpha, expected_risk, est_cost, turnover, exposures={}, status="optimal", solver="")` + `ok` 프로퍼티 | — | — | 실패해도 같은 모양, `weights=w_prev` 사본 |
| `optimize` | `(alpha, model, w_prev, *, aum=None, adv_value=None, daily_vol=None, cost_params=None, constraints=None, risk_aversion=1.0, solver="CLARABEL", solver_opts=None)` | `OptResult` | `ImportError`(cvxpy 없음), `ValueError`(모양·NaN·F 비반정부호·필요 입력 누락·범위 하한>상한·`costs.impact` 단위 가드) | infeasible·솔버 실패는 예외가 아니라 `status` |

## 3. 함수·클래스별 상세

### 3.0 모듈 상수 — `:41-53`

- `_BP = 1e4`: bp ↔ 분수.
- `_OK = "optimal"`: 성공 상태 문자열. cvxpy `OPTIMAL` 값과 같다.
- `_POW_CONE_SOLVERS = {"CLARABEL","SCS","MOSEK"}` (`:44`): 3차원 거듭제곱 원뿔을 직접 받는 솔버. 이 솔버면 충격 항을 `PowCone3D` 로 쓰고, 다른 솔버면 `cp.power` 로 분해한다.
- `_CLARABEL_ATTEMPTS` (`:47-51`): `(원뿔 눈금 s, 옵션)` = `(1.0, msf 0.8)`, `(1.0, msf 0.7)`, `(0.01, msf 0.8)`. 근거는 `:409-414` 주석의 실측이다(무작위 685 문제, msf 0.8·0.7 에서 solver_error 0개).
- `Bounds = tuple[float|None, float|None]` (`:53`).

### 3.1 `CostParams` — `:56-72`

- `trade_date`: 매도세율 결정일(`costs.tax.sell_tax_rate` 로 간다). `market`: `Market.parse` 입력, 스칼라 또는 `(N,)`. `half_spread_bp`: 스칼라 또는 `(N,)`, **기본값 없음**(빠뜨리면 낙관 편향이 생기므로 일부러 없다). `y`: 제곱근 충격 계수, 0 이면 충격 없이 선형만.
- 검증은 `trade_cost_bp`/`sqrt_impact_bp` 에 맡긴다(`half_spread_bp < 0`, `y < 0` 은 `ValueError`). **NaN 은 검사하지 않는다**(§7 소견 5).

### 3.2 `Constraints` — `:75-118`

| 필드 | 기본 | 의미 | 켜지는 조건 |
|---|---|---|---|
| `budget` | `1.0` | `Σw = budget` | `None` 이면 끔 |
| `allow_cash` | `False` | 참이면 `Σw ≤ budget` | budget 이 있을 때 |
| `long_only` | `True` | `w ≥ 0` | — |
| `max_weight` | `None` | `w ≤ max_weight` (스칼라/`(N,)`) | 값이 있을 때 |
| `sector`, `sector_band`, `benchmark` | `None` | `|S w − S b| ≤ band` (업종별) | `sector_band` 가 있을 때. sector·benchmark 가 없으면 `ValueError` |
| `beta`, `beta_bounds` | `None` | `lo ≤ βᵀw ≤ hi` | `beta_bounds` 가 있을 때. `beta` 가 없으면 `Σb/(bᵀΣb)`(benchmark 필요) |
| `style_bounds` | `None` | `lo ≤ (Xᵀw)_k ≤ hi` | 이름이 `model.names` 에 없으면 `ValueError` |
| `max_turnover` | `None` | `Σ|Δw_free| ≤ T` | — |
| `max_participation` | `None` | `|Δw_i|·AUM ≤ mp·ADV_i` | `aum`·`adv_value` 필요 |
| `no_buy` | `None` | `Δw_i ≤ 0` | — |
| `no_trade` | `None` | `Δw_i = 0` (변수에서 뺀다) | — |

- `frozen=True` 라 필드 재할당은 막지만 배열 필드는 가변이다(`test_constraints_is_frozen_dataclass`).

### 3.3 `OptResult` — `:121-151`

- 실패 때도 같은 모양이다: `weights = w_prev.copy()` 이고 나머지 지표는 그 비중에서 잰 값이다(`:430-431`).
- `ok` (`:148-151`): `status == "optimal"`. `optimal_inaccurate` 는 실패로 본다(제약 위반 가능성이 있어 거래하지 않는다, `:133-135`).

### 3.4 `_vec(x, n, name, *, dtype=float64)` — `:154-163`

- 스칼라는 길이 n 으로 브로드캐스트한다(`:156-157`). `(n,)` 이 아니면 `ValueError`(`:158-159`).
- dtype 이 float64 일 때만 NaN/inf 를 막는다(`:160-162`). `dtype is np.float64` 비교라 호출부가 `dtype=float` 을 넘기면 검사를 건너뛴다. 내부 호출은 전부 기본값이나 `bool` 이라 문제가 없다.
- bool 변환은 `np.asarray(x, dtype=bool)` 다. float NaN 은 `True` 가 된다. `no_trade`·`no_buy` 에 NaN 이 섞인 float 배열을 넘기면 보수적으로 그 종목을 막는 쪽이 된다.

### 3.5 `_factor_root(F)` — `:166-173`

- 목적: `GᵀG = F` 인 `G (K,K)` 를 만든다.
- 단계: `sym = (F+Fᵀ)/2` → `eigh` → `scale = max(max|λ|, 1)` → `λ_min < −1e-10·scale` 이면 `ValueError` → `G = diag(√max(λ,0)) Vᵀ` (`:168-173`).
- 검증: `GᵀG = V diag(λ₊) Vᵀ = F₊`. 음의 고유값을 0 으로 자르므로, 허용 범위 안의 음수는 F 를 미세하게 바꾼다.
- 허용오차가 **절대값**이다. 일간 F(원소 1e-4 대)에서는 `scale = 1` 이라 `−1e-10` 만 넘어도 거부한다. `factor_model.build_risk_model` 의 F 는 반정부호가 보장되지 않는다(`factor_model.py.md` §7 소견 1). §7 소견 2 참고.
- 복잡도: O(K³).

### 3.6 `_bounded(expr, bounds, name)` — `:176-185`

- `(lo, hi)` → cvxpy 제약 리스트. 둘 다 있고 `lo > hi` 면 `ValueError`. `None` 쪽은 열어 둔다.
- `build()` 안에서 불리므로, 범위 오류는 첫 `build` 에서 예외로 나간다. `try` 밖이라 `status` 로 삼켜지지 않는다(`:421`).

### 3.7 `_import_cvxpy()` — `:188-195`

- `import cvxpy` 가 실패하면 `"pip install krx-quant-core[portfolio]"` 안내를 담은 `ImportError` 를 체인으로 던진다. 테스트는 `sys.modules["cvxpy"] = None` 으로 확인한다(`test_missing_cvxpy_gives_install_hint`).

### 3.8 `optimize(...)` — `:198-437`

#### 목적함수

```
max_w  αᵀw − (λ/2)·(‖G y‖² + Σ D_i w_i²) − Σ_i [c_i|Δw_i| + h_i Δw_i] − Σ_i k_i |Δw_i|^{3/2}
s.t.   y = Xᵀw,  w = w_prev + P d   (d = 거래 가능 종목의 Δw)
```

- `c_i = (b_i+s_i)/2`, `h_i = (b_i−s_i)/2`. 여기서 `b_i`, `s_i` 는 대금 0 에서의 매수·매도 bp/1e4 다(`:275-279`). `b·max(Δw,0) + s·max(−Δw,0) = c|Δw| + hΔw` 는 정확한 항등식이다. `h_i = −(매도세)/2 ≤ 0` 이다. 볼록성은 `c ≥ |h|` 에서 나오는데, `b, s ≥ 0` 이면 성립한다.
- `k_i = sqrt_impact_bp(AUM, ADV_i, σ_i, y)/1e4 = y·σ_i·√(AUM/ADV_i)` (`:280`). 원화 비용/AUM = `|Δw|·y·σ·√(|Δw|·AUM/ADV) = k|Δw|^{3/2}`. `trade_cost_bp` 의 충격 항과 같은 식이다(`test_est_cost_agrees_with_trade_cost_bp`).

#### 단계

1. cvxpy 를 import 한다(`:237`). `constraints` 기본값을 채운다(`:238`). `risk_aversion > 0` 이 아니면 `ValueError`(NaN 도 막힌다, `:239-240`).
2. 모델 검증(`:242-254`): X 2차원, F `(K,K)`, `len(names)==K`, X·F 유한, D `(N,)` 유한·비음수.
3. `a = alpha (N,)` 유한(`:255`). `w0 = 0` 또는 `w_prev` 유한(`:256`). `G = _factor_root(F)` (`:257`).
4. 헬퍼(`:259-265`): `cov_times(v) = X(F(Xᵀv)) + D∘v` (N×N 없이 Σv). `need(value, what, why)` 는 `None` 이면 `ValueError` 다.
5. 비용 계수(`:268-280`, `cost_params` 가 있을 때만): `aum`·`adv_value`·`daily_vol` 이 필요하다. `trade_cost_bp("BUY"/"SELL", 0.0, …)` 로 매수·매도 단가를 내고 `np.broadcast_to(…,(n,))` 한다. `c_abs`, `h_lin` 을 만들고 `k_imp = sqrt_impact_bp(aum, adv, vol, y)/1e4` 다. ADV < 1e6 원이나 vol ∉ [0,1] 이면 `costs.impact` 가 `ValueError` 를 낸다.
6. `realized_cost(dw)` (`:282-286`): `c·|dw| + h·dw + k·|dw|^{1.5}`. 비용이 없으면 0 이다.
7. `result(w, status, solver)` (`:288-301`): `dw = w − w0`, `q = Xᵀw`, `var = qᵀFq + D·w²`, `expected_risk = √max(var,0)`, `turnover = Σ|dw|`, `exposures = {names[k]: q_k}`.
8. 상수 준비(`:304-356`):
   - `frozen = no_trade` 마스크, `free = ¬frozen` 위치, `m = |free|`, `pos` (전체 → free 순번), `P` = `(n, max(m,1))` 희소 선택행렬(`:312-319`). 주석 `:306-311` 은 거래 불가 종목을 등식으로 묶지 않고 변수에서 빼는 이유를 실측으로 남긴다(120 문제 중 15 solver_error).
   - `max_w`, `bench` 는 `_vec` 로 검증한다(`:321-322`).
   - sector(`:323-331`): `labels` 는 `(n,)` object 다. `np.unique(labels.astype(str), return_inverse=True)` 로 그룹을 만든다. `S` (G×n) 희소 소속행렬과 `S @ b` (업종 벤치 합)를 만든다.
   - beta(`:332-339`): 명시 `beta` 또는 예측 베타 `Σb / (bᵀΣb)` (`cov_times` 사용).
   - `style_idx` (`:340-344`): 이름 → `names.index`. 없는 이름이면 `ValueError`.
   - `part_cap` (`:345-350`): `mp / participation(aum, adv)` = `mp·ADV/AUM`, free 만 남긴다.
   - `nb_pos` (`:351-353`): no_buy ∧ ¬frozen 의 free 순번.
   - `kf = k_imp[free]`, `has_impact = kf 존재 ∧ m>0 ∧ any(kf>0)`, `use_cone = has_impact ∧ solver.upper() ∈ _POW_CONE_SOLVERS` (`:354-356`).
9. 목적함수 스케일(`:361-362`): `avg_var = mean_i(‖G x_i‖² + D_i)` (= 평균 총분산 `diag(Σ)` 평균, `(X Gᵀ)²` 행 합 = `x_iᵀ F x_i`). `scale = 1/(λ·avg_var)`. argmax 는 그대로이고 솔버 허용오차가 비중 오차로 번지는 것을 줄인다(주석 `:358-360` 실측).
10. `build(cone_scale)` (`:364-407`):
    - 변수 `y (k)`. `m>0` 이면 `d (m)`, `w = w0 + P d`. 아니면 `w = Constant(w0)`, `d=None`.
    - 제약 `y == Xᵀw`. 위험 = `sum_squares(G y) + sum_squares(√D ∘ w)`. 목적 = `aᵀw − ½λ·risk`.
    - 비용(`:375-386`): `− (c_free·|d| + h_free·d)`. 원뿔 경로: `t (m)` 변수, `PowCone3D(t, s·1, d, 2/3)` ⇔ `t^{2/3} s^{1/3} ≥ |d|` ⇔ `√s·t ≥ |d|^{3/2}`. 목적에서 `−(kf·√s)ᵀt` 를 뺀다. 최적에서 등호가 성립하므로 `= −kfᵀ|d|^{3/2}` 다. 비원뿔 솔버면 `−kf·power(|d|, 1.5)`.
    - 제약(`:388-406`): budget(`==` 또는 `≤`), long_only `w ≥ 0`, `w ≤ max_w`, `|S w − Sb| ≤ band`, `_bounded(βᵀw)`, `_bounded(y_j)`. `m>0` 일 때만 turnover `Σ|d| ≤ T`, `|d| ≤ part_cap`, `d[nb_pos] ≤ 0`.
    - `Problem(Maximize(scale·objective), cons)` 와 `d` 를 돌려준다.
11. 시도 루프(`:415-429`): 원뿔 + CLARABEL 이면 `_CLARABEL_ATTEMPTS` 3회, 아니면 `(1.0, {})` 1회. 매 시도마다 문제를 새로 만든다. `prob.solve(solver=solver, **{기본옵션, **solver_opts})` 로 호출부 옵션이 기본을 덮는다. `cp.error.SolverError` 면 `"solver_error"` 로 두고 다음 시도로 간다. 상태가 `optimal` 또는 `infeasible` 이면 멈춘다(infeasible 은 증명서라 재시도하지 않는다).
12. 종료(`:430-437`): `optimal` 이 아니면 `result(w0.copy(), status, solver)`. `optimal` 인데 `d.value is None` 이면 `"solver_error"`. 아니면 `w_opt[free] += d.value` 다.

#### 엣지 케이스

- **infeasible**: `status="infeasible"`, `weights = w_prev` 사본, `turnover = 0`, `est_cost = 0`(`test_infeasible_returns_status_and_w_prev`).
- **전 종목 no_trade (`m=0`)**: 변수는 `y` 뿐이고 제약은 상수 검사가 된다. 상수가 제약을 만족하면 optimal 이고 `w_prev` 를 돌려준다. 어기면 infeasible(`test_infeasible_no_trade_vs_budget`).
- **no_trade 종목이 개별 제약을 어긴 상태**: 상수 행이 제약을 어겨 문제 전체가 infeasible 이 된다(§7 소견 1).
- **`optimal_inaccurate`**: Clarabel 원뿔 경로에서는 다음 시도로 넘어간다. 마지막까지 그러면 `w_prev` 를 돌려준다. 비원뿔·비Clarabel 경로에서는 1회 시도 뒤 `w_prev` 다.
- **unbounded**: `long_only=False`, `budget=None`, D 일부 0, F 특이 같은 조합에서 생길 수 있다. 상태 문자열을 그대로 돌려주고 `w_prev` 다.
- **cvxpy 의 다른 예외**(`DCPError`, 문제 데이터 오류 등): `SolverError` 만 잡으므로 그대로 전파된다.
- **비용 입력 NaN**: `adv_value`·`daily_vol` 은 `_vec` 가 막는다. `half_spread_bp`·`market` 은 막지 않는다(§7 소견 5).
- **F 비반정부호**: `_factor_root` 의 `ValueError`(§7 소견 2).

#### 복잡도

- 전처리: `eigh` O(K³), `X Gᵀ` O(NK²), 예측 베타 O(NK).
- 문제 크기: 변수 `k + m (+ m)`, 제약은 등식 k개, 부등식 O(N + G_sector + K). N×N 행렬은 어디서도 만들지 않는다. 2,500 종목·K=35 에서 5초 이내다(`test_perf_2500_names_k35`, `KQC_SKIP_PERF` 로 생략 가능).
- 재시도는 최대 3회 build+solve 다.

#### 부수효과

- 입력을 바꾸지 않는다(`w0.copy()`, `_vec` 가 새 배열을 만들거나 원본을 읽기만 한다). `np.asarray(model.X)` 는 원본 뷰일 수 있지만 쓰지 않는다.
- 솔버가 stdout 에 쓸 수 있다(`solver_opts={"verbose": True}` 일 때).

## 4. 데이터 흐름 명세

```
alpha (N,) ─────────────┐   (Σ 와 같은 지평, 예: 일간)
model.X (N,K)·F (K,K)·D (N,)·names ─► 검증 ─► G = eigh-root(F)  [비반정부호면 ValueError]
w_prev (N,) | None ─────┤
                        │
cost_params + aum + adv_value(원) + daily_vol(분수)
   └► costs.impact.trade_cost_bp(BUY/SELL, 대금 0) / 1e4 → b, s → c=(b+s)/2, h=(b−s)/2
   └► costs.impact.sqrt_impact_bp(AUM, ADV, σ, y) / 1e4 → k
constraints
   ├ no_trade → free 인덱스, P (희소 선택)
   ├ sector(+benchmark) → S, S·b
   ├ beta | Σb/(bᵀΣb)
   ├ style_bounds → names 인덱스
   └ max_participation → part_cap = mp·ADV/AUM (costs.impact.participation)
                        │
                        ▼
build(s): cvxpy Problem(Maximize(scale·obj), cons)   ← 시도마다 새로
   └ Clarabel(msf .8) → (msf .7) → (s=.01, msf .8)   [원뿔+Clarabel 일 때]
                        │
            status == optimal ? w = w_prev + P·d : w_prev
                        ▼
OptResult(weights, αᵀw, √(wᵀΣw), est_cost(선형+충격), Σ|Δw|, {name:(Xᵀw)_k}, status, solver)
   └► 소비 레포(백테스트·리밸런스): status 를 기록하고, ok 가 아니면 직전 북 유지
```

## 5. 상태·동시성·I/O

- 모듈 전역 가변 상태가 없다. 상수 튜플·frozenset 뿐이다.
- 파일·DB·네트워크·환경변수 I/O 가 없다. 환경변수는 테스트의 `KQC_SKIP_PERF` 뿐이고, 이 모듈은 읽지 않는다.
- cvxpy 객체는 호출마다 새로 만들고 클로저 안에만 있다. 스레드 사이 공유가 없다. 솔버 스레드 수는 솔버 기본값을 따른다(CLAUDE.md "장중 무거운 병렬 피함"은 호출부 운영 규칙이다).
- SQL 이 없다.

## 6. 불변 조건과 계약

1. **실패해도 거래하지 않는다**: `status != "optimal"` 이면 `weights` 는 `w_prev` 사본이다(호출부가 빈 북을 조용히 쥐지 않게 한다).
2. **입력 오류는 예외다**: 모양·NaN·필요 입력 누락은 `ValueError` 이고 infeasible 과 구분된다(`:232-235`).
3. **비용 정의를 다시 쓰지 않는다**: 선형·충격 계수는 `costs.impact` 함수에서만 나온다. 수수료는 정가다(CLAUDE.md "비용 모델 기본값은 정가").
4. **N×N 금지**: Σ 는 팩터 형태로만 쓴다.
5. **재시도는 같은 문제다**: 원뿔 눈금 s 는 조건수만 바꾼다(`test_every_retry_attempt_solves_the_same_problem`, 시도 사이 비중 차이 ≤ 2e-5 주석 `:413`).
6. **`optimal_inaccurate` 는 실패다.**
7. 단위: `alpha` 와 Σ 는 같은 지평이고, 비용은 리밸런스 1회분이다(AUM 대비 분수).
8. 수치 동일성: cvxpy·Clarabel 버전에 따라 해가 허용오차 안에서 달라질 수 있다. `cvxpy>=1.5` 만 고정되어 있어 소비 레포의 바이트 동일 재현은 솔버 버전에도 걸린다(§7 소견 8).

## 7. 리뷰 소견

1. **[Medium] 거래 불가(no_trade) 종목 하나가 개별 제약을 어기면 리밸런스 전체가 infeasible 이 되어 아무것도 거래하지 않는다** — `optimize.py:368`, `:390-393`, `:394-395`
   - 문제: frozen 종목의 `w_i = w0_i` 는 상수인데도 `w ≤ max_w`, `w ≥ 0`, 업종 밴드, 베타 범위에 그대로 들어간다. 거래정지 종목이 이미 상한 위에 있으면 그 상수 행이 제약을 어긴다. 그러면 솔버가 infeasible 을 증명하고 `w_prev` 를 돌려준다. 다른 종목의 매도·리밸런스도 전부 막힌다.
   - 트리거: `w_prev[i] = 0.12`, `Constraints(max_weight=0.10, no_trade=mask_i)` 이면 `status="infeasible"`, `weights == w_prev` 다. 시세 상승으로 상한을 넘긴 뒤 거래정지된 종목이 현실적인 경우다.
   - 현재 테스트: `test_infeasible_no_trade_vs_budget` 은 예산 위반만 보고, 이 동작을 "맞는 infeasible"로 다룬다.
   - 제안(미적용): `max_weight`·`long_only` 를 free 종목에만 걸거나, frozen 종목의 상한을 `max(max_w, w0)` 로 완화하는 옵션(`relax_frozen=False` 기본)을 둔다. 업종 밴드·베타는 frozen 기여를 상수로 빼고 밴드를 넓히는 방식을 문서화한다. 기본 동작을 바꾸면 현재 infeasible 사례의 출력이 바뀌므로 새 옵션으로 낸다.

2. **[Medium] `_factor_root` 의 절대 허용오차가 `build_risk_model` 의 F 와 맞물려 실모델에서 `ValueError` 가 날 수 있다** — `optimize.py:170-172`
   - 문제: `scale = max(max|λ|, 1.0)` 이라 일간 F(고유값 ≪ 1)에서는 허용오차가 절대 `1e-10` 이다. `factor_model.ewma_cov` 의 쌍별 결측 공분산과 `build_risk_model` 의 NaN→0 채움(`factor_model.py:687`)은 반정부호를 보장하지 않는다(반례: 상관 `[[1,.9,.9],[.9,1,0],[.9,0,1]]` 은 행렬식 −0.62). 이 경우 infeasible 처럼 `status` 로 오지 않고 예외로 터진다.
   - 트리거: 업종 이력이 창 안에서 부분적으로만 겹치는 패널로 만든 `RiskModel` 을 그대로 `optimize` 에 넣는 경우.
   - 현재 테스트: `StandInModel` 의 F 는 `AAᵀ + 1e-5·I`(`tests/portfolio/test_optimize.py:46-47`)로 항상 양정부호다.
   - 제안: 허용오차를 `1e-10·max|λ|`(상대)로 바꾸는 것은 출력 불변이 아니라 새 인자(`psd_tol`)로 낸다. 또는 `clip_negative_eigs=True` 옵션을 둔다. 실제 `build_risk_model` 출력으로 통합 테스트를 추가한다.

3. **[Low] 업종 라벨의 `None`·NaN 이 문자열 `"None"`·`"nan"` 가짜 업종으로 묶여 밴드 제약을 받는다** — `optimize.py:325-331`
   - 문제: `labels.astype(str)` 은 결측을 하나의 문자열 그룹으로 만든다. 업종을 모르는 종목들끼리 `|Σw − Σb| ≤ band` 가 걸린다.
   - 트리거: `sector = np.array(["G10", None, "G20", None, ...], dtype=object)` 를 넣으면 `"None"` 그룹이 생긴다.
   - 제안: 결측 라벨이 있으면 `ValueError` 를 내거나, 결측 종목을 밴드에서 빼는 옵션을 둔다.

4. **[Low] 예측 베타에서 `bᵀΣb = 0` 이면 0 나눗셈 결과가 검증 없이 cvxpy 로 간다** — `optimize.py:337-339`
   - 문제: `benchmark` 는 `_vec` 로 유한성만 검사한다. 전부 0 이면 `sb = 0`, `b @ sb = 0` 이라 `beta = 0/0 = NaN` 이고 RuntimeWarning 이 난다. 이 값이 `beta @ w` 제약으로 들어간다. 모듈 계약("입력 오류는 ValueError", `:234-235`)과 달리 cvxpy 내부 오류나 비정상 상태로 나간다.
   - 트리거: `Constraints(benchmark=np.zeros(n), beta_bounds=(0.9, 1.1))`.
   - 제안: `bᵀΣb > 0` 과 `benchmark ≥ 0` 을 검사하고 `ValueError` 를 낸다.

5. **[Low] `half_spread_bp`·`market` 의 NaN 이 걸러지지 않는다** — `optimize.py:274-279`
   - 문제: `trade_cost_bp` 의 `hs < 0` 검사는 NaN 을 통과시킨다(NaN 비교는 False). NaN 이 `c_abs`·`h_lin` 에 들어가 cvxpy 문제 데이터가 된다. `adv_value`·`daily_vol` 은 `_vec` 로 막는 것과 대조된다.
   - 트리거: `CostParams(..., half_spread_bp=np.array([5.0, np.nan, ...]))`.
   - 제안: `buy`·`sell` 을 계산한 뒤 `np.isfinite` 검사를 하고 `ValueError` 를 낸다(유한 입력에는 출력 불변).

6. **[Low] `aum ≤ 0` 을 검사하지 않는다** — `optimize.py:270`, `:347-350`
   - 문제: `aum = 0` 이면 `participation = 0` 이고 `part_cap = mp/0 = inf`(RuntimeWarning)다. `d ≤ inf` 가 cvxpy 에 들어간다. 음수 AUM 은 `participation`·`sqrt_impact_bp` 가 절댓값을 쓰므로 `|aum|` 로 조용히 해석된다.
   - 제안: `aum > 0` 이 아니면 `ValueError` 를 낸다.

7. **[Info] 예외 경계: `cp.error.SolverError` 만 잡는다** — `optimize.py:422-426`
   - 범위 하한>상한(`_bounded`), cvxpy 문제 데이터 오류 같은 다른 예외는 전파된다. 계약("입력 오류는 예외")과 맞다. 다만 소비 레포 루프가 `status` 만 보고 예외를 대비하지 않으면 리밸런스 루프가 죽는다. 이 경계를 docstring Raises 에 명시하면 좋다(현재는 "입력 모양·단위·NaN 오류"로만 적혀 있다).

8. **[Info] cvxpy·Clarabel 버전에 상한이 없다** — `pyproject.toml:50`
   - `_CLARABEL_ATTEMPTS` 의 `max_step_fraction` 값과 원뿔 형태 선택은 특정 버전의 실측(`:409-414`)에 기대고 있다. 솔버 버전이 바뀌면 solver_error 비율과 해의 소수점 이하가 달라질 수 있다. 수치 동일성 계약을 소비 레포 lock 으로 지키는지 확인하고, 실측 당시 버전을 주석에 남기는 것이 좋다.

9. **[Info] `expected_risk`·`exposures` 는 `w_prev` 에서 잰 값일 수 있다** — `optimize.py:430-431`
   - 실패 시 지표가 `w_prev` 기준이다. 문서화되어 있지만(`:123`), 로그에서 `ok` 와 함께 보지 않으면 최적해 지표로 오인하기 쉽다. 표시 규약 문제다.

## 8. 테스트 커버리지

`tests/portfolio/test_optimize.py` (462줄, `importorskip("cvxpy")` — CI `[dev,fast,portfolio]` 잡에서만 실행):

| 경로 | 테스트 |
|---|---|
| 무제약 해석해 `(1/λ)Σ⁻¹α` (λ=1,5,40) | `test_unconstrained_matches_analytic` (`:71`) |
| 예산만 — 라그랑주 해 | `test_budget_only_matches_lagrange` (`:91`) |
| 제약 11종 각각 활성·만족(allow_cash, max_weight, sector, beta_explicit, beta_predicted, style, industry_exposure, turnover, participation, no_buy, no_trade) | `test_each_constraint_active_and_satisfied` (`:196`) |
| 전 제약 동시 | `test_all_constraints_active_together` (`:218`) |
| infeasible → `w_prev` 사본·지표 | `test_infeasible_returns_status_and_w_prev` (`:264`), `test_infeasible_no_trade_vs_budget` (`:277`) |
| 입력 오류(benchmark 누락, style 이름, aum 누락, alpha NaN, 백만원 단위 ADV) | `test_input_errors_raise` (`:285`) |
| `est_cost` = `trade_cost_bp` 대조 | `test_est_cost_agrees_with_trade_cost_bp` (`:306`) |
| 비용↑ → 회전율↓ | `test_costs_shrink_turnover_monotonically` (`:335`) |
| 재시도 3단 모두 같은 해 | `test_every_retry_attempt_solves_the_same_problem` (`:357`) |
| 매도세는 매도에만 | `test_sell_tax_only_on_sells` (`:392`) |
| cvxpy 없음 → 안내 ImportError | `test_missing_cvxpy_gives_install_hint` (`:411`) |
| 2,500×35 속도 | `test_perf_2500_names_k35` (`:424`) |
| `Constraints` frozen | `test_constraints_is_frozen_dataclass` (`:459`) |

테스트하지 않는 경로:
- 실제 `build_risk_model` 출력(부분 이력 F)을 넣는 통합(소견 2). 모든 테스트가 `StandInModel` 이다.
- `_factor_root` 의 비반정부호 `ValueError` 분기, `model.D` 음수, `model.X/F` NaN 분기.
- frozen 종목이 상한·업종 밴드·베타를 어기는 infeasible(소견 1).
- 업종 라벨 결측(소견 3), 벤치 0(소견 4), `half_spread_bp` NaN(소견 5), `aum ≤ 0`(소견 6).
- 비원뿔 솔버 경로(`cp.power` 분해, `:385-386`)와 SCS/MOSEK 원뿔 경로.
- `optimal` 인데 `d.value is None` 인 분기(`:434-435`), 모든 시도 `SolverError` 분기(`:424-426`).
- `w_prev=None` 과 비용의 조합 일부, `allow_cash` + `budget=None`.
