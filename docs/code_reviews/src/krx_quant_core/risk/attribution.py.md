# `src/krx_quant_core/risk/attribution.py` — 심층 리뷰

> 기준 커밋 c25c58d · 100줄 · 날짜별 포트 수익을 팩터 기여 `(wᵀX_{t−1})_k f_{t,k}` 와 특이 기여 `wᵀu_t` 로 정확히 분해한다

## 1. 역할과 위치

- 층: `risk/` 의 순수 계산 함수 하나다(numpy + pandas, `:25-30`). 위험모델 모듈을 import 하지 않고 `FactorReturns` 와 같은 모양의 배열을 받는다(`:10`).
- 설계: `docs/superpowers/specs/2026-11-01-portfolio-layer-design.md` §3.4 ("total 은 실제 포트 수익과 1e-12 안에서 같다", 항등식 테스트).
- 재수출: **`risk/__init__.py` 는 이 모듈을 재수출하지 않는다**(`risk/__init__.py:3-39` 에 `attribution` 이 없다). `from krx_quant_core.risk.attribution import factor_attribution` 으로만 쓸 수 있다. README.md:85 는 `risk/` 의 구성원으로 `attribution` 을 적는다.
- 쓰는 곳(grep `src/ tests/ scripts/`): `tests/risk/test_attribution.py` 뿐이다. src·scripts 안 호출부는 없다(소비 레포의 사후 보고용).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `factor_attribution` | `(w, X, f, u, *, names, dates)` | `pd.DataFrame[date, <names…>, specific, total]` (T행) | `ValueError`: w 2차원 아님, X `[T,N,K]` 아님, f `[T,K]` 아님, u `[N,T]` 아님, names 길이·중복·예약어, dates 길이(`:66-84`) | 숫자만, 판정 키 없음 |

## 3. 함수·클래스별 상세

### 3.1 `_RESERVED = ("date", "specific", "total")` — `:34`

- 출력 열 이름과 충돌하는 팩터 이름을 막는다(`:80-82`).

### 3.2 `factor_attribution(w, X, f, u, *, names, dates)` — `:37-100`

- 목적: 날짜 t 의 포트 수익 `Σ_i w_{i,t} r_{i,t} = Σ_k (w_tᵀ X_{t−1})_k f_{t,k} + w_tᵀ u_t` 의 우변을 열별로 낸다(`:3-8`).
- 입력:
  - `w [N,T]`: 열 t = 날짜 t 동안 **쥔** 비중(t−1 마감에 정한 것). NaN 은 안 쥠(0)이다.
  - `X [T,N,K]` 또는 길이 T 의 `[N,K]` 시퀀스: 슬롯 t = `X_{t−1}`(전일 마감 노출). **함수는 밀지 않는다**(`:13-15`). 호출부가 정렬을 맞춘다.
  - `f [T,K]`: 날짜 t 의 팩터 수익(`factor_model.FactorReturns.f` 와 같은 정렬).
  - `u [N,T]`: 특이 수익.
  - `names` 길이 K, `dates` 길이 T.
- 알고리즘:
  1. 모두 float 배열로 바꾼다(`:59-64`). 시퀀스 X 는 `np.asarray` 가 `[T,N,K]` 로 쌓는다. 원소 모양이 다르면 numpy 가 `ValueError` 를 낸다.
  2. 모양·이름 검증(`:66-84`).
  3. `Wz = nan_to_zero(W)`, `held = Wz ≠ 0` (`:86-87`).
  4. 안 쥔 종목의 X·u 를 0 으로 가린다: `Xz = where(held.T[:,:,None], Xa, 0)`, `Uz = where(held, U, 0)` (`:88-89`). 쥔 종목의 NaN 은 그대로 남는다.
  5. 포트 노출 `expo[t,k] = Σ_n Xz[t,n,k]·Wz[n,t]` (`einsum "tnk,nt->tk"`, `:91`).
  6. 팩터 기여 `contrib = expo ∘ F` (`:92`). 특이 기여 `specific[t] = Σ_n Wz·Uz` (`:93`). `total = Σ_k contrib + specific` (`:94`).
  7. `DataFrame(contrib, columns=names)` 앞에 `date` 열을 끼우고 `specific`·`total` 을 붙인다(`:96-100`).
- 수학적 성질: `X`·`f`·`u` 가 `r = X f + u` 를 정확히 만족하면 `total = wᵀr` 이 부동소수 반올림(≲1e-12) 안에서 성립한다(`test_total_equals_actual_portfolio_return_1e12`).
- 결측 의미:
  - 비중 0·NaN 종목의 X·u 결측: 무시한다.
  - 쥔 종목의 X_k 결측: 그날 `k` 열과 `total` 이 NaN.
  - 쥔 종목의 u 결측: 그날 `specific`·`total` 이 NaN.
  - **f 결측**: 노출이 0 이어도 `0·NaN = NaN` 이라 그 열과 `total` 이 NaN 이다(§7 소견 1).
- 엣지: `T=0` 이면 빈 DataFrame. `K=0` 이면 `specific`·`total` 만 남는다. 음수 비중(숏)도 `held` 로 센다.
- 복잡도: 시간 O(T·N·K). 메모리는 `Xa` 와 `Xz` 두 벌의 `[T,N,K]` float64 다(§7 소견 2).
- 부수효과: 없음. 입력을 바꾸지 않는다(`np.where` 가 새 배열을 만든다).

## 4. 데이터 흐름 명세

```
factor_model.factor_returns(...) ─► FactorReturns(f [T,K], u [N,T], names)
build 때의 노출 패널 → 호출부가 슬롯 t 에 X_{t-1} 을 넣어 X [T,N,K] 구성
보유 비중 w [N,T] (t-1 마감 결정, t 동안 보유)
        │
        ▼
factor_attribution(w, X, f, u, names=names, dates=dates)
   ├ Wz=nan→0, held=Wz≠0, 안 쥔 종목 X·u → 0
   ├ expo = wᵀX_{t-1}  [T,K]
   ├ contrib = expo∘f   specific = wᵀu   total = Σcontrib + specific
   ▼
DataFrame[date, market, <업종…>, <스타일…>, specific, total]
   └► 소비 레포 사후 보고·모니터링 (stats/ic.py 의 IC 모니터링과 함께, spec §3.4)
```

## 5. 상태·동시성·I/O

- 상태·I/O·환경변수가 없다. 순수 함수다. pandas DataFrame 생성 외에 외부 효과가 없다.

## 6. 불변 조건과 계약

1. `total == Σ names 열 + specific` (구성상 항상).
2. 같은 X·f·u 로 만든 실제 포트 수익과 `total` 이 1e-12 안에서 같다(spec 완료 조건, 테스트).
3. 0 으로 채워 틀린 귀속을 내지 않는다. 쥔 종목의 결측은 NaN 으로 드러낸다(`:19-20`).
4. 판정 키가 없다(숫자만, `:22`).
5. 정렬(X 슬롯 t = X_{t−1})은 호출부 책임이다. 함수는 검증할 수단이 없다.

## 7. 리뷰 소견

1. **[Low] 노출이 0 인 팩터의 수익이 NaN 이면 그날 `total` 이 NaN 이 된다** — `attribution.py:92`, `:94`
   - 문제: `contrib = expo * F` 에서 `expo[t,k] = 0`, `F[t,k] = NaN` 이면 `0·NaN = NaN` 이다. docstring(`:19-20`)은 "쥔 종목의 X·u NaN 만 전파한다"고 적는데, f 결측은 다루지 않는다. `factor_model.factor_returns` 는 유효 종목이 없던 날의 업종 수익을 NaN 으로 내고(`factor_model.py:209`, `:226-227`), 첫 행 `f[0]` 도 NaN 이다. 그래서 그 업종을 전혀 쥐지 않은 포트도 그날 `total` 이 NaN 이 된다.
   - 트리거: `f[t, j] = NaN`(업종 j 무유효)이고 포트가 업종 j 종목을 하나도 쥐지 않은 날 → `out.loc[t, "total"]` 이 NaN.
   - 현재 테스트: `_random` 이 만드는 f 는 전부 유한이라 이 경로를 보지 않는다.
   - 제안(미적용): `expo == 0` 인 자리의 기여를 0 으로 두는 동작을 새 키워드(예: `nan_factor_with_zero_exposure="zero"`)로 내고 기본값은 그대로 둔다. 최소한 docstring 에 f 결측 의미를 적는다.

2. **[Info] 메모리: `[T,N,K]` 를 두 벌 만든다** — `attribution.py:60`, `:88`
   - `Xa` 와 `Xz` 가 각각 `T·N·K·8` 바이트다. T=1,250·N=2,500·K=35 이면 한 벌 약 875MB, 합쳐 약 1.75GB 다(시퀀스 입력이면 원본 리스트까지 세 벌). 백테스트 호스트(simnode)는 라이브 데몬과 같이 돈다(CLAUDE.md). 날짜마다 `X[t]` 한 장(`[N,K]`)만 가려서 `Wz[:, t] @ X[t]` 를 계산하는 루프로 바꾸면 추가 메모리가 O(N·K)로 줄어든다. 다만 합산 순서가 바뀌면 비트 동일성이 깨질 수 있어 새 함수나 옵션으로 내야 한다.

3. **[Info] `risk/__init__.py` 에서 재수출하지 않는다** — `risk/__init__.py:3-39`
   - 다른 위험 함수는 `from krx_quant_core.risk import ...` 로 쓸 수 있는데 이 함수만 서브모듈 경로가 필요하다. 의도(pandas 의존을 패키지 import 에서 분리 등)라면 docstring 에 적고, 아니면 재수출을 추가한다(동작 불변). 단 pandas 는 기본 의존성(`pyproject.toml:36`)이므로 분리할 이유가 약하다.

4. **[Info] X 슬롯 정렬은 검증할 수 없다** — `attribution.py:13-15`
   - 호출부가 `X_t` 를 슬롯 t 에 넣어도 모양 검증을 통과하고, `total` 항등식도 그 X 로 계산한 r 에 대해서는 성립한다. 정렬 오류는 조용하다. 소비 레포가 `factor_returns` 에 쓴 것과 같은 노출 패널로 `X[t] = X_panel[:, :, t-1]` 를 만드는 헬퍼를 코어에 두면 실수를 줄일 수 있다.

## 8. 테스트 커버리지

`tests/risk/test_attribution.py` (90줄):

| 경로 | 테스트 |
|---|---|
| total = 실제 포트 수익 (1e-12, 여러 seed) | `test_total_equals_actual_portfolio_return_1e12` (`:25`) |
| 시퀀스 X = 쌓은 X | `test_sequence_of_per_date_exposures_matches_stacked` (`:37`) |
| 단일 팩터 손계산 | `test_single_factor_sanity` (`:44`) |
| f=0 이면 특이만 | `test_specific_only_when_factor_returns_zero` (`:57`) |
| 안 쥔 종목 결측 무시·쥔 종목 결측 전파 | `test_missing_on_unheld_names_ignored_on_held_propagates` (`:64`) |
| 모양·이름 검증 | `test_shape_and_name_validation` (`:81`) |

테스트하지 않는 경로:
- f 결측(소견 1), `T=0`·`K=0`, 숏 비중, 쥔 종목의 X 일부 팩터만 NaN 인 경우의 열별 전파.
