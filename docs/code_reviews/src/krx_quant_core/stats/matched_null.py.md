# `src/krx_quant_core/stats/matched_null.py` — 심층 리뷰

> 기준 커밋 c25c58d · 260줄 · 매치드 널 대조: 트레이드마다 같은 층(strata)의 풀에서 대조군을 뽑고(`matched_control`), alpha = 트레이드 평균 − 대조 평균을 **날짜 클러스터 부트스트랩** CI 와 함께 낸다(`matched_alpha`). 범용 클러스터 부트스트랩 두 개 포함.

## 1. 역할과 위치

- 검증 통계층의 "우위 판정 축" 4번(`docs/guide.md` "우위 판정 축"). 신호가 정의상 특정 국면(고변동 순간 등)에서만 켜지면 무작위 대조군을 이기는 게 당연할 수 있다 — 창 안 최댓값은 σ√H 로 커지기 때문(`matched_null.py:3-6`). 그래서 대조군을 같은 층(날짜×분×변동성 분위×거래대금 분위 등)에서 뽑아 층 안에서만 비교한다.
- scalp-it 101번 A 에서 출발. `cluster_bootstrap_diff_ci` 는 daytrade-it `rr_entry_filter.diff_ci` 를 대신한다(같은 시드에서 같은 숫자, `:131-132`).
- 판정하지 않는다 — "CI 하한 > 0" 같은 기준은 사전등록 문서 몫(`:12`).
- 의존: numpy, pandas.
- 사용처: `stats/__init__.py:30-36`. src 의 다른 모듈은 쓰지 않는다. 테스트: `tests/stats/test_stats_matched_null.py`, `tests/data/test_data_review_fixes.py:18`.

## 2. 공개 API 표

`__all__` (`:24-30`) 5개.

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `matched_control` | `(trades, pool, *, strata: Sequence[str], n_per=1, seed=0, exclude_self=True) -> DataFrame` (`:33`) | `[trade_idx, control_idx, *strata]` + `attrs["unmatched"]` | `KeyError`(strata 열) | 복원 추출 |
| `cluster_bootstrap_ci` | `(values, clusters, *, n_boot=2000, seed=0, ci=0.95, weights=None) -> tuple[float, float, ndarray]` (`:81`) | `(lo, hi, boot_means)` | | 클러스터 <2 → NaN |
| `cluster_bootstrap_diff_ci` | `(a, a_clusters, b, b_clusters, *, n_boot=2000, seed=0, ci=0.95) -> tuple[float, float, float, ndarray]` (`:116`) | `(차, lo, hi, boot)` | | 한쪽 비면 NaN |
| `MatchedAlpha` | `@dataclass` (`:177-191`) | | | 10 필드 + `by_stratum` |
| `matched_alpha` | `(trades, pool, controls, *, value, cluster="date", n_boot=2000, seed=0, ci=0.95) -> MatchedAlpha` (`:194`) | | `KeyError` | |
| `_cluster_keys` | private (`:163`) | 문자열 키 2개 | | 날짜형 정규화 |

## 3. 함수·클래스별 상세

### 3.1 `matched_control(trades, pool, *, strata, n_per=1, seed=0, exclude_self=True)` (`:33-78`)
- 목적: 트레이드마다 같은 strata 키 조합의 풀 행을 `n_per` 개 무작위 **복원** 추출.
- 단계:
  1. strata 열이 trades/pool 에 없으면 열 이름을 담은 `KeyError` (`:49-54`).
  2. `rng = default_rng(seed)` (`:55`).
  3. 풀을 `groupby(strata, sort=False, dropna=True)` → `{키: pool index 배열}` (`:56`).
  4. 트레이드를 같은 방식으로 groupby(등장 순서, `:59`); 각 트레이드 `tidx` 에 대해 후보 `cand_all` (`:60`); `exclude_self` 면 `cand != tidx` 로 자기 자신 제거(`:63-64`); 후보가 없으면 `unmatched` (`:65-67`); 있으면 `rng.choice(cand, n_per, replace=True)` (`:68`) 결과마다 `{trade_idx, control_idx, **strata}` 행(`:69-73`).
  5. strata 에 NaN 이 있는 트레이드(groupby `dropna` 로 빠진 것)를 `unmatched` 끝에 덧붙인다(`:74-75`).
  6. `DataFrame(rows, columns=[trade_idx, control_idx, *strata])`, `attrs["unmatched"] = unmatched` (`:76-78`).
- 결정성: 난수 소비 순서는 trades groupby 의 등장 순서 × 그룹 안 index 순서에 따른다. 같은 입력·시드면 같은 결과.
- 엣지:
  - `exclude_self` 는 **index 라벨 값**으로 비교한다 — trades 와 pool 이 다른 index 공간(예: 둘 다 `reset_index()` 된 0..n)인데 기본값 `True` 로 부르면, 라벨이 우연히 같은 풀 행이 후보에서 빠진다(소견 2).
  - `n_per=0` → `pick` 이 비어 행이 생기지 않고 `unmatched` 에도 들어가지 않는다(트레이드가 조용히 사라짐). `n_per<0` → `rng.choice` 의 `ValueError`.
  - 단일 strata 열이면 pandas groupby 키가 1-튜플 또는 스칼라일 수 있어 `key if isinstance(key, tuple) else (key,)` 로 맞춘다(`:69`). 풀과 트레이드가 같은 방식으로 groupby 되므로 dict 조회 키 형태가 일치한다.
- 복잡도: O(P + T·(후보 수 + n_per)). `exclude_self` 마스크가 트레이드마다 후보 배열을 복사한다(큰 층에서 O(T·층 크기)).

### 3.2 `cluster_bootstrap_ci(values, clusters, *, n_boot, seed, ci, weights)` (`:81-113`)
- 목적: 클러스터(날짜)를 복원 추출해 **가중 평균**의 분포.
- 단계: `values` float, `w` = 1 또는 주어진 가중치(`:95-97`); `np.unique(clusters, return_inverse=True)` (`:98`); 클러스터 <2 → `(nan, nan, empty)` (`:100-101`); 클러스터별 `Σ(v·w)`, `Σw` 를 `bincount` (`:103-104`); `draw = integers(0, k, (n_boot, k))` (`:106`); 회차 평균 `Σs[draw]/Σn[draw]` (`:107-110`); `nanpercentile` 로 `(1−ci)/2·100`, `(1+ci)/2·100` 분위(`:111-113`, 반올림 없음).
- 엣지: `values` 에 NaN 이 있으면 해당 클러스터 합이 NaN → 그 클러스터를 뽑은 회차가 전부 NaN → `nanpercentile` 이 그 회차들을 **버린다**(소견 1). 가중치 합 0 회차 → NaN(경고 억제). `clusters` 가 NaN 을 포함한 float 배열이면 `np.unique` 의 NaN 처리(최근 numpy 는 하나로 합침)에 따른다.
- 복잡도 O(n + n_boot·k) 시간, O(n_boot·k) 메모리.

### 3.3 `cluster_bootstrap_diff_ci(a, a_clusters, b, b_clusters, *, n_boot, seed, ci)` (`:116-160`)
- 목적: `mean(a) − mean(b)` 를 클러스터를 **같이** 재추출해 — 같은 날의 공통 충격이 차이에서 상쇄된다(`:130-132`). scalp-it `tick_sanity.bootstrap_diff_ci`(관측 i.i.d.)보다 보수적.
- 단계: 한쪽이 비면 NaN 튜플(`:141-142`); `_cluster_keys` 로 두 클러스터 배열을 같은 문자열 키로(`:143`); 합집합 `uniq`(문자열 정렬, `:144-145`); `searchsorted` 로 위치(`:146-147`); 클러스터별 합·개수(`:148-151`); `draw` (`:153`); `boot = Σsa/Σna − Σsb/Σnb` (`:154-155`); 분위를 `round(…, 9)` 로 반올림 — `(1-0.95)/2*100 = 2.5000000000000022` 를 손 루프들이 쓰는 2.5 와 맞춘다(`:156-158`); `point = a.mean() − b.mean()` (`:159`); `nanpercentile` (`:160`).
- 엣지: 한쪽 표본에만 있는 클러스터가 있으면 그 표본이 없는 클러스터만 뽑힌 회차는 `0/0 = NaN` 이고 버려진다. **클러스터가 1개면** 모든 회차가 같은 값이라 CI 폭 0(`lo = hi = point`) — `cluster_bootstrap_ci` 는 같은 상황에서 NaN 을 낸다(소견 3). NaN 값 처리는 3.2 와 같은 편향, 게다가 `point` 는 NaN(`a.mean()`)이라 점추정과 CI 가 엇갈린다.
- 복잡도 O(n log k + n_boot·k).

### 3.4 `_cluster_keys(a, b)` (`:163-174`)
- 각 배열이 `datetime64`(`kind == "M"`) 이거나 첫 원소가 `date`/`datetime` 인 object 배열이면 `pd.to_datetime(...).strftime("%Y-%m-%d")` 로, 아니면 `astype(str)` (`:166-173`).
- 엣지: 판정을 **첫 원소**로만 한다 — object 배열 첫 원소가 `None` 이고 나머지가 날짜면 문자열 경로(`"2024-01-02 00:00:00"` 같은 `str(datetime)` 표현)로 가서 다른 쪽의 `"2024-01-02"` 와 짝이 안 맞을 수 있다. 문자열 날짜 `"20240102"` 와 `date` 객체는 짝이 안 맞는다(형식이 다름). NaT → `strftime` 결과 NaN → `"nan"` 문자열 키.

### 3.5 `MatchedAlpha` (`:177-191`)
- 필드: `alpha`, `ci_low`, `ci_high`, `p_greater`(부트스트랩 중 alpha>0 비율), `trade_mean`, `control_mean`, `n_trades`, `n_controls`, `n_clusters`, `n_unmatched`, `by_stratum`(DataFrame, `repr=False`).
- 가변 dataclass(frozen 아님).

### 3.6 `matched_alpha(trades, pool, controls, *, value, cluster="date", n_boot, seed, ci)` (`:194-260`)
- 목적: alpha = 트레이드 `value` 평균 − 매치드 대조 `value` 평균, 클러스터 부트스트랩 CI.
- 단계:
  1. 대조가 0행이면 NaN 6개 + `0,0,0` + `n_unmatched` (`:211-213`).
  2. `strata` = controls 의 나머지 열(`:214`); 매칭된 트레이드 고유 index(`:215`); `tv`(트레이드 값), `tc`(트레이드 클러스터) (`:216-217`); `cv`(대조 값, `:218`); 트레이드별 대조 수 `per` → 대조 가중치 `cw = 1/per` (`:219-220`) — 트레이드 1 : 대조 1; 대조의 클러스터는 **짝지은 트레이드의** 클러스터(`:221`).
  3. 값·가중치·부호(+1 트레이드, −1 대조)·클러스터를 이어 붙인다(`:223-226`).
  4. `cluster_bootstrap_ci(sign·vals, clus, weights=wts)` (`:229-231`) — 트레이드 쪽 가중 합 = 대조 쪽 가중 합 = `n_trades` 라 `(sign·v)` 의 가중 평균 ×2 가 alpha 다(`:227-228`). 대조가 트레이드의 클러스터를 따르므로 **어느 재표본에서도** 두 쪽 가중 합이 같아 ×2 스케일이 유지된다.
  5. 점추정 `alpha = tv.mean() − average(cv, weights=cw)` (`:233`).
  6. strata 별 `alpha`·`n_trades`·`n_controls` (`:235-247`, `sort=True`).
  7. `MatchedAlpha(…, ci_low=lo·2, ci_high=hi·2, p_greater=P(means>0), n_clusters = pd.unique(clus).size, …)` (`:248-260`).
- 엣지: `tv.mean()` 은 pandas(`skipna=True`) — 트레이드 값 NaN 을 **건너뛴다**; `np.average(cv, …)` 는 NaN 을 **전파한다**; 부트스트랩은 NaN 클러스터 회차를 **버린다** — 세 경로의 NaN 의미가 다르다(소견 1). `trades` index 가 중복이면 `.loc` 가 여러 행을 돌려 길이가 어긋난다. `controls.attrs` 는 pandas 연산(concat·필터)에서 사라질 수 있어 `n_unmatched=0` 으로 보일 수 있다.
- 복잡도 O(T·n_per + n_boot·k).

## 4. 데이터 흐름 명세

```
trades DataFrame[index=트레이드 id, strata…, value, cluster(date)] ─┐
pool   DataFrame[index=후보 id,   strata…, value]                 ─┴→ matched_control(strata, n_per, seed)
        └→ controls DataFrame[trade_idx, control_idx, strata…] + attrs["unmatched"]
controls + trades + pool ─→ matched_alpha(value, cluster)
   tv(트레이드 값, w=1, +1) ∪ cv(대조 값, w=1/n_per, −1), 클러스터 = 트레이드 날짜
   └→ cluster_bootstrap_ci(sign·v, clus, w) ─→ (lo, hi, means) ×2 ─→ MatchedAlpha{alpha, ci_low, ci_high, p_greater, …, by_stratum}
a, b (+ 클러스터: date|datetime64|Timestamp|str) ─→ _cluster_keys("YYYY-MM-DD") ─→ cluster_bootstrap_diff_ci ─→ (point, lo, hi, boot)
```

단위: `value` 는 호출부 단위 그대로(예 `net_bp`). 확률은 [0,1].

## 5. 상태·동시성·I/O

순수 함수(RNG 는 로컬 `default_rng(seed)`). `controls.attrs` 를 메타데이터 채널로 쓴다(pandas `attrs` 는 실험적 기능이라 연산 간 전파가 보장되지 않는다).

## 6. 불변 조건과 계약

- 판정하지 않는다(숫자만).
- `cluster_bootstrap_diff_ci` 는 daytrade-it `diff_ci` 와 같은 시드에서 같은 숫자(`tests/stats/test_stats_matched_null.py:106`) — 분위 `round(…, 9)` 와 문자열 정렬 클러스터 순서가 그 계약의 일부다.
- `matched_alpha` 의 ×2 스케일은 "대조 가중 합 = 트레이드 수" 와 "대조가 트레이드 클러스터를 따른다" 두 성질에 기댄다 — 둘 중 하나를 바꾸면 CI 가 틀린다.

## 7. 리뷰 소견

1. **[Medium] NaN 값이 부트스트랩 CI 를 조용히 편향시키고 점추정과 엇갈린다** — `matched_null.py:103,113`(→`matched_alpha` `:216-233`), `:148-160`. 트리거: 트레이드 하나의 `net_bp` 가 NaN(체결가 결측 등)이고 클러스터(날짜)가 k=60 개면, 그 날의 클러스터 합이 NaN 이 되어 그 날을 한 번이라도 뽑은 회차(≈1−(1−1/60)^60 ≈ 64%)가 NaN → `nanpercentile` 이 버린다. 남은 36% 는 **그 날을 한 번도 뽑지 않은** 회차라 CI 가 그 날 없는 표본의 분포로 바뀐다(경고 없음). 동시에 점추정 `alpha` 는 `tv.mean()`(pandas skipna)로 NaN 트레이드만 빼고 계산되고, 대조 값에 NaN 이 있으면 `np.average` 로 `alpha=NaN` 인데 CI 는 유한하다. `cluster_bootstrap_diff_ci` 도 `point=NaN`·CI 유한 조합을 낸다. 제안: 함수 입구에서 비유한 값을 명시적으로 제거(그리고 제거 개수를 반환/`MatchedAlpha` 필드에 싣기)하거나 `ValueError`. NaN 이 없는 입력의 결과는 바뀌지 않으므로 이식 동일성 계약과 충돌하지 않는다.
2. **[Low] `exclude_self=True` 기본값이 index 공간이 다른 입력에서 후보를 잘못 뺀다** — `matched_null.py:40,63-64`. 트리거: `trades = df_t.reset_index(drop=True)`, `pool = df_p.reset_index(drop=True)` (서로 다른 표) → 트레이드 7 의 층에 풀 행 7 이 있으면 "자기 자신" 으로 보고 제외. 그 층 후보가 그것 하나면 트레이드가 `unmatched` 로 빠진다. docstring 은 "같은 index 공간일 때" 라고 조건을 달았지만 기본값이 `True` 라 다른 공간에서 조용히 작동한다. 제안: `exclude_self` 를 기본 `None` 으로 바꿔 `trades.index` 가 `pool.index` 의 부분집합일 때만 켜는 것은 출력 변경 가능성이 있어 새 옵션으로; 최소한 docstring 에 "서로 다른 표면 `exclude_self=False` 필수" 를 굵게 적는다.
3. **[Low] 클러스터 1개일 때 두 부트스트랩의 반환이 다르다** — `matched_null.py:100-101` vs `:144-160`. `cluster_bootstrap_ci` 는 k<2 면 NaN, `cluster_bootstrap_diff_ci` 는 k=1 이면 `lo = hi = point` 인 폭 0 CI 를 낸다 — 하루치 데이터로 만든 차이가 "정확히 알려진 값" 처럼 보인다. 제안: `k < 2` 가드를 추가하는 것은 daytrade-it `diff_ci` 와의 동일성(단일 클러스터 입력)에 영향이 있으므로 원본 동작을 확인한 뒤 결정하고, 그 전에는 docstring 에 명시한다.
4. **[Low] `n_per=0` 이면 트레이드가 결과에서도 `unmatched` 에서도 사라진다** — `matched_null.py:68-73`. `n_per < 1` 을 `ValueError` 로 막으면 정상 입력 결과는 불변.
5. **[Info] 분위 반올림 규칙이 함수마다 다르다** — `matched_null.py:111-112`(반올림 없음) vs `:157-158`(`round(…, 9)`), 그리고 `sharpe.bootstrap_mean_ci`(반올림 없음, 원본 비트 동일 때문). 각각 이식 원본에 맞춘 결과라 바꾸면 안 되지만, 같은 `ci=0.95` 가 함수마다 2.5000000000000022 / 2.5 분위로 다르게 해석된다는 사실을 모듈 docstring 에 적어 둔다.
6. **[Info] `_cluster_keys` 가 첫 원소로 날짜형을 판정** — `matched_null.py:169`. 첫 원소가 `None` 인 object 배열은 날짜 정규화를 건너뛴다. `pd.api.types.infer_dtype` 등으로 판정하면 견고해진다(정상 입력 결과 불변).

## 8. 테스트 커버리지

- `tests/stats/test_stats_matched_null.py` — strata 준수·unmatched 보고(`:28`), 국면 효과 제거와 진짜 엣지 검출(`:46`), 클러스터 CI 가 i.i.d. 보다 넓음(`:65`), 빈 대조(`:78`), daytrade `diff_ci` 와 동일(`:106`).
- `tests/data/test_data_review_fixes.py:18` — `cluster_bootstrap_diff_ci` 의 날짜형 혼합 클러스터 짝짓기(데이터 층 리뷰 수정).
- 미검증: NaN 값, 다른 index 공간에서 `exclude_self`, 단일 클러스터 diff CI, `n_per=0`, `attrs` 유실, `by_stratum` 내용.
