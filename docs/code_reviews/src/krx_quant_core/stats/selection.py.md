# `src/krx_quant_core/stats/selection.py` — 심층 리뷰

> 기준 커밋 c25c58d · 204줄 · 후보 선택편향 기술(description): m 개 후보 중 검증 최대를 고를 때 실력 없이 오르는 몫을 순서통계량 조합 가중치로 **정확히** 계산하고, 선택 규칙·거래 수와 점수의 관계를 보고한다.

## 1. 역할과 위치

- 검증 통계층의 "우위 판정 축" 2번(`docs/guide.md`). 체크포인트·시드·파라미터 후보 m 개 중 검증 점수 최대를 고르면 후보가 전부 같은 잡음이어도 뽑힌 값이 풀 평균보다 높다(`selection.py:3-6`). scalp-it rl92 사례: 후보 24개·풀 sd 58bp 에서 선택 프리미엄 +166bp, 풀링 평균 −17.5bp.
- scalp-it `scripts/selection_98/selection_bias.py` 와 같은 숫자를 내도록 필터·순회 순서·동점 처리(strict `>`, 먼저 만난 쪽 승)를 그대로 두었다(`:12-14`).
- 판정 아님 — 문턱은 사전등록 문서(`:8-10`). 입력 열 기본값은 scalp-it `val_log.json`(`val_n`·`val_daymean_bp`·`val_mean_bp`).
- 의존: numpy, pandas, `.metrics.spearman` (`:26`).
- 사용처: `stats/__init__.py:50-56`. src 의 다른 모듈은 쓰지 않는다.

## 2. 공개 API 표

`__all__` (`:28-34`) 5개.

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `expected_max_of_m` | `(values, m: int) -> float` (`:42`) | E[max of m] | `OverflowError`(큰 n) | 비복원, 정확 |
| `eligible_rows` | `(rows, *, key, n_key, min_n) -> list[Row]` (`:59`) | 필터된 행 | `TypeError`(비교 불가) | |
| `argmax_first` | `(rows, key) -> Row | None` (`:71`) | 최대 행 | `KeyError` 가능 | strict `>` |
| `SelectionBiasReport` | `@dataclass` (`:83-114`) | | | `to_dict()` |
| `selection_bias_report` | `(rows, *, key="val_daymean_bp", pooled_key="val_mean_bp", n_key="val_n", min_n=30, curve_m=DEFAULT_CURVE_M) -> SelectionBiasReport` (`:117`) | | `TypeError`/`KeyError`(소견 1) | |
| `Row` | `Mapping[str, object]` (`:36`) | | | 재수출 안 됨 |
| `DEFAULT_CURVE_M` | `(1, 2, 3, 5, 10, 20)` (`:39`) | | | 재수출 안 됨 |

## 3. 함수·클래스별 상세

### 3.1 `expected_max_of_m(values, m)` (`:42-56`)
- 목적: 후보 n 개에서 비복원으로 m 개를 뽑을 때 최댓값의 기댓값.
- 식: 정렬값 `v(0) ≤ … ≤ v(n−1)` 에서 `P(v(i) 가 최대) = C(i, m−1) / C(n, m)` (`:45`).
- 단계: 정렬(`:48`); `n == 0` 또는 `m < 1` → NaN (`:50-51`); `m ≥ n` → 최댓값(`:52-53`); `tot = comb(n, m)` (정확 정수, `:54`); `w = array([comb(i, m−1) for i in range(n)], float64) / tot` (`:55`); `Σ v·w` (`:56`).
- 성질: `m=1` → 평균, `m=n` → 최댓값. 시드 무관(표본 시뮬레이션이 아님).
- 엣지: 정수 → float64 변환에서 `comb` 값이 1.8e308 을 넘으면 `OverflowError: int too large to convert to float` — 대략 `n ≳ 1030` 이고 `m ≈ n/2` 근처(소견 2). NaN 값이 섞이면 정렬 끝으로 가서 가중치가 붙은 위치면 NaN 결과(호출부 `eligible_rows` 가 NaN 키를 거른다).
- 복잡도 O(n log n + n·comb 비용).

### 3.2 `eligible_rows(rows, *, key, n_key, min_n)` (`:59-68`)
- `n = r.get(n_key, 0)`, `v = r.get(key)`; `n is None`·`n < min_n`·`v is None`·`v != v`(NaN) 이면 제외(`:63-66`).
- 엣지: `n_key` 가 없으면 0 → `min_n > 0` 이면 제외. `n` 이 문자열이면 `"40" < 30` 에서 `TypeError`. `pooled_key` 는 검사하지 않는다(소견 1).

### 3.3 `argmax_first(rows, key)` (`:71-80`)
- NaN/None 건너뛰고 strict `>` 로 최대 — 동점이면 먼저 만난 행(`:78`). 모든 값이 NaN/None 이면 `None`.

### 3.4 `SelectionBiasReport` (`:83-114`)
- 필드: `n_rows`, `n_eligible`, `min_n`, `note`, `pool`(요약 dict), `selected`, `selected_by_pooled`, `same_selection: bool | None`, `premium_vs_random`, `premium_vs_median`, `expected_max_curve: dict[int, float]`, `selected_gap`, `selected_gap_pctile`, `rho_n_vs_score`, `rho_n_vs_absdev`, `rho_n_vs_absgap`, `by_n_quartile`, `rule_delta`.
- `to_dict()` (`:111-114`): `asdict` 후 `expected_max_curve` 키를 문자열로(JSON 호환).

### 3.5 `selection_bias_report(rows, *, key, pooled_key, n_key, min_n, curve_m)` (`:117-204`)
- 단계:
  1. 적격 행 `el` (`:132`); 보고서 골격(`:133`); 2개 미만이면 `note` 를 달고 반환(`:134-136`).
  2. `score`, `pooled = float(r.get(pooled_key, nan))`, `nn`, `gaps = score − pooled` 배열(`:138-141`).
  3. 실제 규칙 `sel = argmax_first(el, key)`, 대안 규칙 `sel_pool = argmax_first(el, pooled_key)` (`:143-144`); `same_selection = sel_pool is sel` (동일 객체 비교, `:148`).
  4. 풀 요약: 평균·중앙·sd(ddof=1)·최대, 풀링 평균·중앙, gap 중앙·p90(유한값 있을 때만, `:150-160`).
  5. 선택 프리미엄: `sel_score − mean`, `sel_score − median` (`:161-163`).
  6. 곡선: `curve_m ∪ {len(el)}` 정렬, `1 ≤ m ≤ len(el)` 인 것만 `expected_max_of_m` (`:164-165`).
  7. 선택 행의 gap 과 그 백분위(`gaps ≤ sel_gap` 비율, `:167-170`).
  8. Spearman: `n` vs 점수, `n` vs |점수−중앙|, (gap 이 전부 유한하면) `n` vs |gap| (`:172-177`). `metrics.spearman` 은 pandas 평균 순위 + Pearson.
  9. `n` 사분위 버킷: 경계 `[min−1, q25, q50, q75, max+1]`, 구간 `(lo, hi]` 마다 k·평균·sd·최대·|gap| 중앙(`:179-197`) — 빈 버킷은 건너뜀(분위 중복 시).
  10. 대안 규칙 − 실제 규칙 차이(`score`, `pooled`, `n`) (`:198-203`).
- 엣지(코드로 확인):
  - 적격 행의 `pooled_key` 값이 `None` 이면 `float(None)` 에서 `TypeError` (`:139`).
  - `sel`(key 최대 행)에 `pooled_key` 가 **없고** 다른 행에는 유한 `pooled` 가 있으면 `sel_pool` 이 존재해 `:201` 의 `sel[pooled_key]` 가 `KeyError` — 같은 값을 `:167` 은 `.get(…, nan)` 으로 안전하게 읽는다(소견 1).
  - `nn` 이 전부 같으면 Spearman NaN(경고 억제), 사분위 버킷은 하나.
- 복잡도 O(n log n).

## 4. 데이터 흐름 명세

```
후보 행 list[Mapping] (val_log.json: val_n, val_daymean_bp, val_mean_bp, 식별 열…)
  └─ eligible_rows(n_key ≥ min_n, key 유한) ─→ el
       ├─ score[], pooled[], nn[], gaps = score − pooled
       ├─ argmax_first(key) = sel ; argmax_first(pooled_key) = sel_pool
       ├─ 풀 요약·프리미엄(sel − mean/median)
       ├─ expected_max_of_m(score, m) for m ∈ curve_m ∪ {n}
       ├─ spearman(nn, score / |score−med| / |gap|)  ← stats.metrics
       └─ n 사분위 버킷, rule_delta
  ─→ SelectionBiasReport ─ to_dict() ─→ JSON
```

단위: 점수는 입력 단위(기본 bp). `n` 은 거래 수.

## 5. 상태·동시성·I/O

순수 함수. 입력 행을 복사해 보고서에 싣는다(`dict(sel)`, `:146-147`) — 원본 행을 변경하지 않는다.

## 6. 불변 조건과 계약

- scalp-it 원본과 같은 숫자: 필터 순서, strict `>` 와 먼저 만난 쪽 승리, 순회 순서(`tests/stats/test_stats_selection.py:73,84`).
- `expected_max_of_m` 은 정확한 조합 가중치(시드 무관) — 시뮬레이션으로 바꾸지 않는다.
- 판정 없음: 문턱·기각 기준을 넣지 않는다. 다만 `same_selection` 은 bool 필드다(판정이 아니라 사실 기술).

## 7. 리뷰 소견

1. **[Low] `pooled_key` 결측·`None` 에서 예외** — `selection.py:139,201`. 트리거 (a): 적격 행 하나의 `val_mean_bp` 가 `None`(JSON `null`) → `float(None)` 으로 `TypeError`. 트리거 (b): key 최대 행에 `val_mean_bp` 키가 없고 다른 행에는 있음 → `:201` `sel[pooled_key]` 로 `KeyError`. 같은 결측을 `:139` 는 `.get(…, nan)`(키 없음만), `:167` 은 `.get` 으로 다루어 함수 안에서도 처리가 엇갈린다. 원본과 같은 숫자를 내는 정상 입력에는 영향이 없으므로, `None` 을 NaN 으로 바꾸고 `:201` 을 `float(sel.get(pooled_key, math.nan))` 로 바꾸는 수정은 수치 동일성과 충돌하지 않는다.
2. **[Low] `expected_max_of_m` 이 큰 n 에서 `OverflowError`** — `selection.py:54-55`. 트리거: `expected_max_of_m(values_1100, 550)` — `comb(1099, 549)` 가 float64 범위를 넘는다. `selection_bias_report` 기본 곡선(m ≤ 20, 그리고 m=n 은 `:52` 단락)에서는 n 이 수십만이어도 넘치지 않으므로 사용자 `curve_m` 에 중간 m 을 넣을 때만 발생한다. 제안: `w_i = exp(lgamma(i+1) − lgamma(m) − lgamma(i−m+2) − log C(n,m))` 같은 로그 공간 계산, 또는 비율 점화식 `w_{i+1} = w_i · (i+1)/(i−m+2)`. 작은 n 에서 비트 동일인지 기존 테스트(`tests/stats/test_stats_selection.py:60`)로 확인해야 한다 — 차이가 나면 큰 n 에서만 로그 경로로 분기.
3. **[Info] Spearman 동점 서술이 보수적** — `selection.py:13-14`. "동점 없는 자료에선 같다" 고 했지만 pandas `rank()`(평균 순위) + Pearson 은 scipy `spearmanr` 의 정의(평균 순위의 Pearson)와 동점이 있어도 같은 식이다. 끝자리 부동소수 차이 가능성만 남는다. 문서 정확성 문제.
4. **[Info] `same_selection` 은 bool** — `selection.py:97,148`. 판정 키 금지 테스트의 bool 검사에 걸리는 필드다. 사실 기술이라 그대로 두되 판정 키 테스트의 허용 목록에 기록한다.

## 8. 테스트 커버리지

- `tests/stats/test_stats_selection.py` — `expected_max_of_m` 원본·전수 대조(`:60`), `eligible_rows`/`argmax_first` 동점 포함 원본 일치(`:73`), 보고서가 원본 숫자 재현(`:84`), 후보 2개 미만 note(`:107`), 순수 잡음에서 프리미엄 = 곡선 끝점(`:113`).
- 미검증: `pooled_key` 가 `None`/결측인 행, 큰 n·중간 m 곡선, `n_key` 비숫자, `to_dict` 직렬화.
