# `src/krx_quant_core/stats/cv.py` — 심층 리뷰

> 기준 커밋 c25c58d · 296줄 · 워크포워드 검증: 동결 롤링 폴드, 진입일 기준 no-lookahead 슬라이스, purge/embargo(AFML §7.4, opt-in), 고정 params OOS 평가, fold 별 fit→평가, R-분포 요약, TRAIN 분위 임계값의 폴드 일관성.

## 1. 역할과 위치

- 검증 통계층. swing-it `validation/walkforward.py` 의 수치 동일 이식(`cv.py:3-5`). 원본이 이미 시그널 무관(수익·진입일 배열과 `simulate(params)` 콜러블만)이라 시장·전략에 묶인 것이 없다.
- **옮기지 않은 것**: swing-it 모듈 상수 `FOLDS`(= `rolling_folds()`) — 동결값은 규율을 지키는 레포가 든다(`:7-10`).
- 설계 규칙 두 개(`:12-17`): (1) 폴드는 동결 기본값이지 손잡이가 아니다(fold-shopping 금지), (2) TRAIN 에서만 fit, OOS 에서만 평가, `train_hi <= test_lo`.
- 날짜는 **ISO 문자열**(사전식 = 시간 순)을 기본으로 한다(`:19`).
- 의존: numpy 만.
- 사용처: `stats/__init__.py:7-20` 재수출. src 의 다른 모듈은 쓰지 않는다 — 소비 레포(swing-it 게이트 등) 전용.

## 2. 공개 API 표

`__all__` (`:29-43`) 13개(`Simulate` 포함, 패키지 레벨 재수출은 12개).

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `Simulate` | `Callable[[dict], tuple[ndarray, ndarray]]` (`:45`) | | | 타입 별칭 |
| `Fold` | `NamedTuple(train_lo, train_hi, test_lo, test_hi: str)` (`:48-56`) | | | 4-튜플과 `==` |
| `rolling_folds` | `(*, first_test_year=2020, last_test_year=2025, train_years=3, test_years=1, final_test_hi="2027-01-01") -> tuple[Fold, ...]` (`:59`) | | | swing-it 6-fold |
| `entry_mask` | `(edates, lo=None, hi=None) -> ndarray[bool]` (`:90`) | `[lo, hi)` | | 사전식 비교 |
| `slice_by_entry` | `(rets, edates, lo=None, hi=None) -> ndarray` (`:100`) | | | |
| `FoldMask` | `NamedTuple(train, test: ndarray)` (`:105-112`) | | | |
| `resolve_exit_dates` | `(entry_dates, *, exit_dates=None, max_hold=None) -> ndarray[datetime64[D]]` (`:115`) | | `ValueError` | |
| `purge_embargo` | `(entry_dates, fold, *, exit_dates=None, max_hold=None, embargo_days=0) -> FoldMask` (`:136`) | | `ValueError` | 기본 무개입 |
| `oos_fixed` | `(folds, simulate, params, *, stat=_expectancy) -> ndarray` (`:176`) | fold 별 OOS | | sim 1회 |
| `walk_forward` | `(folds, simulate, fit, *, stat=_expectancy) -> list` (`:191`) | 레코드 | | fold 마다 sim |
| `rdist` | `(R) -> dict` (`:216`) | `{n, expR, tail3, payoff}` | | |
| `fold_slices` | `(entry, feature, value, fold, frac, *, min_train=40, exit_dates=None, max_hold=None, embargo_days=0)` (`:225`) | `(theta, base, sel)` 또는 `None` | `ValueError`(frac) | |
| `fold_consistency` | `(entry, feature, value, folds, frac, *, min_train=40, min_sel=15, exit_dates=None, max_hold=None, embargo_days=0) -> dict` (`:258`) | `{valid, bent, rows}` | | |
| `_expectancy` | private (`:84`) | 평균 | | 기본 stat |

## 3. 함수·클래스별 상세

### 3.1 `Fold` (`:48-56`)
- 네 ISO 날짜 문자열. NamedTuple 이라 기존 튜플 폴드와 `==` 호환(`:50-51`).

### 3.2 `rolling_folds(...)` (`:59-81`)
- 단계: `y ∈ [first_test_year, last_test_year]` 마다 `Fold(f"{y-train_years}-01-01", f"{y}-01-01", f"{y}-01-01", f"{y+test_years}-01-01")` (`:73-77`) — `train_hi == test_lo`(인접); `final_test_hi` 가 있으면 마지막 폴드의 `test_hi` 를 그 값으로 연장(`:78-80`) — 마지막 test 연도 이후 잔여 데이터를 담는다.
- 기본값 = swing-it 동결 6-fold(2020~2025 test, 마지막 test 는 2025-01-01~2027-01-01) (`tests/stats/test_stats_cv.py:44`).
- 엣지: `first > last` → 빈 튜플(`folds` 가 비어 연장 생략). `test_years > 1` 이면 test 창이 서로 겹친다(test 연도는 1년씩 이동) — 금지하지 않는다.

### 3.3 `_expectancy(rets)` (`:84-87`)
- 유한값 평균, 비면 NaN. `oos_fixed`/`walk_forward` 의 기본 `stat`.

### 3.4 `entry_mask(edates, lo=None, hi=None)` (`:90-97`)
- `ones(len)` 에서 `edates >= lo`, `edates < hi` 를 차례로 AND. ISO 문자열 배열이면 사전식 비교 = 시간 비교. `edates` 가 `datetime64` 배열이고 `lo` 가 문자열이면 numpy 의 비교 규칙에 맡긴다(명시 변환 없음).
- 복잡도 O(n).

### 3.5 `slice_by_entry(rets, edates, lo, hi)` (`:100-102`)
- `rets[entry_mask(...)]`. no-lookahead 폴드 슬라이스의 기본 연산.

### 3.6 `FoldMask` (`:105-112`)
- `train`/`test` bool 배열. purge/embargo 미적용 시 `entry_mask` 결과와 정확히 같다(`:108-109`).

### 3.7 `resolve_exit_dates(entry_dates, *, exit_dates=None, max_hold=None)` (`:115-133`)
- 단계: 둘 다 주면 `ValueError` (`:124-125`); `exit_dates` 가 있으면 `datetime64[D]` 로(`:126-127`); 아니면 진입일을 `datetime64[D]` 로(`:128`), `max_hold` 가 있으면 음수 거부 후 `+max_hold` **달력일**(`:129-132`); 둘 다 없으면 청산 = 진입(보유 0, purge 퇴화, `:133`).
- 엣지: `max_hold` 는 달력일이라 거래일 상한을 쓰는 호출자는 넉넉히(주말 포함) 올려야 한다(`:120-121`). `exit_dates` 에 `NaT`(미청산)가 있으면 그대로 NaT.

### 3.8 `purge_embargo(entry_dates, fold, *, exit_dates, max_hold, embargo_days=0)` (`:136-173`)
- 목적: Purged K-fold + Embargo — 경계 직전 진입해 TEST 창 안에서 실현되는 TRAIN 트레이드(라벨 겹침)를 걷어낸다.
- 단계:
  1. `embargo_days < 0` → `ValueError` (`:157-158`).
  2. `train = entry_mask(entry, train_lo, train_hi)`, `test = entry_mask(entry, test_lo, test_hi)` (`:159-160`); `test_lo` 를 `datetime64[D]` 로(`:161`).
  3. **PURGE**: `exits = resolve_exit_dates(...)`; `train &= ~(exits >= test_lo)` (`:164-165`).
  4. **EMBARGO**: `embargo_days > 0` 이면 `[test_lo − embargo_days, test_lo)` 진입 TRAIN 제거(`:168-171`) — AFML embargo 의 TRAIN-앞-TEST 대칭형.
  5. `FoldMask(train, test)` — TEST 는 절대 줄이지 않는다(OOS 지표 불변, `:153`).
- 기본 무개입 계약(`:155-156`): 인자 없이 부르면 `exits == entry` 이고 `train` 은 이미 `entry < train_hi` 이므로, `train_hi <= test_lo` 인 폴드에서는 3단계가 아무것도 지우지 않는다. **`train_hi > test_lo` 인 사용자 폴드에서는 기본 호출도 TRAIN 을 줄인다**(소견 2).
- 엣지: `exits` 의 NaT 는 `NaT >= test_lo` 가 False 라 **purge 되지 않는다**(소견 1). `entry_dates` 가 `datetime64[D]` 로 변환될 수 없는 문자열(시각 포함 등)이면 numpy 변환 단계에서 예외가 날 수 있다.
- 복잡도 O(n).

### 3.9 `oos_fixed(folds, simulate, params, *, stat)` (`:176-188`)
- `simulate(params)` **한 번** → fold 마다 TEST 슬라이스에 `stat` (`:186-188`). params 고정이라 결과는 fold 마다 sim 한 것과 같다(`:185`).
- 출력: `np.array([...])` — `stat` 이 float 이면 float64 배열.

### 3.10 `walk_forward(folds, simulate, fit, *, stat)` (`:191-213`)
- fold 마다 `params = fit(train_lo, train_hi)` (TRAIN 경계만 본다, `:205`) → `simulate(params)` → IS(TRAIN 슬라이스)·OOS(TEST 슬라이스) `stat` 레코드(`:207-212`).
- `fit` 이 TRAIN 경계 밖 데이터를 보는지는 호출부 책임(함수가 막을 수 없다). 이 함수는 purge 를 적용하지 않는다 — IS 통계에 TEST 로 넘어가는 라벨이 포함될 수 있다.
- 복잡도: fold 수 × (fit + simulate).

### 3.11 `rdist(R)` (`:216-222`)
- `n`, `expR = mean`, `tail3 = P(R ≥ 3.0)`, `payoff = mean(wins) / −mean(losses)`(둘 다 있을 때). 빈 → NaN 들.
- 엣지: NaN 을 거르지 않는다(호출부 `fold_slices` 가 유한값만 넘긴다). `payoff` 는 `np.float64` 그대로, 다른 필드는 파이썬 `float`/`int`(타입 혼재). `3.0` 문턱 하드코딩.

### 3.12 `fold_slices(entry, feature, value, fold, frac, *, min_train, exit_dates, max_hold, embargo_days)` (`:225-255`)
- 목적: TRAIN 에서 feature 의 `(1−frac)` 분위 θ 를 학습해 TEST 에 그대로 적용(look-ahead 없음). θ 를 TRAIN 에서 *학습*하므로 purge 가 필요한 자리다(`:239-242`).
- 단계: `fin = isfinite(feature) & isfinite(value)` (`:245`); `purge_embargo` 마스크(`:246-247`); `tr`, `te` (`:248-249`); `tr.sum() < min_train` → `None` (`:250-251`); `theta = quantile(feature[tr], 1−frac)` (`:252`); `base = value[te]`, `sel = value[te & feature >= theta]` (`:253-254`).
- 엣지: `frac ∉ [0,1]` → `np.quantile` 의 `ValueError`. `frac=0` → θ=TRAIN 최댓값.

### 3.13 `fold_consistency(...)` (`:258-296`)
- fold 마다 `fold_slices` → `None` 이면 `status="train_short"`; `len(sel) < min_sel` 이면 `status="sparse"`(θ·base 요약 포함); 아니면 `valid += 1`, `bent += (sel.expR > base.expR)`, `status="ok"` 행에 `bent: bool` (`:276-295`).
- 출력: `{"valid": int, "bent": int, "rows": [...]}` — "결정론 판정 아님"(`:271`)이라지만 행에 bool `bent` 와 `status` 문자열이 있다(소견 3).

## 4. 데이터 흐름 명세

```
simulate(params) ─→ (rets: float 배열, edates: ISO str 배열) ─┐
rolling_folds() ─→ Fold(train_lo, train_hi, test_lo, test_hi) ─┤
                                                            ├→ entry_mask/slice_by_entry ─→ oos_fixed: ndarray[stat]
fit(train_lo, train_hi) ─→ params ───────────────────────────┘   walk_forward: [{fold, params, is, oos}]
entry(ISO) + exit_dates(datetime64[D]) | max_hold(달력일) ─→ resolve_exit_dates ─→ exits
   └→ purge_embargo(fold, embargo_days) ─→ FoldMask(train, test)
feature, value(R-멀티플) + FoldMask ─→ fold_slices ─→ θ(TRAIN 분위), base(TEST), sel(TEST ∧ feature≥θ)
   └→ fold_consistency ─→ {valid, bent, rows[{status, theta, base: rdist, sel: rdist, bent}]}
```

단위: 날짜는 ISO `"YYYY-MM-DD"` 문자열(비교) 또는 `datetime64[D]`(purge). 수익·R 은 분수/R 배수.

## 5. 상태·동시성·I/O

순수 함수. `simulate`/`fit` 콜러블의 부수효과는 호출부 몫. I/O 없음.

## 6. 불변 조건과 계약

- swing-it 과 수치 동일. `rolling_folds()` 기본 인자 = swing-it 동결 6-fold(회귀 고정).
- purge/embargo 는 **opt-in** — 인자 없이 부르면 `entry_mask` 소속과 정확히 같다(`tests/stats/test_stats_cv.py:165` 가 고정). 발표 수치가 그 경로에 묶여 있다(`:240-241`).
- TEST 슬라이스는 어떤 경우에도 줄이지 않는다(`:153`, `tests/stats/test_stats_cv.py:207`).
- `train_hi <= test_lo` (설계 규칙 2).

## 7. 리뷰 소견

1. **[Low] 미청산(NaT) 트레이드는 purge 되지 않는다** — `cv.py:165`. 트리거: `exit_dates` 에 아직 청산되지 않은 포지션을 `NaT` 로 넣으면 `NaT >= test_lo` 가 False 라 TRAIN 에 남는다. 보유가 TEST 창 끝까지 이어질 수 있는 트레이드라 오히려 가장 먼저 걷어내야 할 대상이다. 제안: `exits` 의 NaT 를 `+inf` 로 보고 purge(`train &= ~((exits >= test_lo) | np.isnat(exits))`). NaT 가 없는 입력의 결과는 불변.
2. **[Info] 기본 무개입 계약은 `train_hi <= test_lo` 에 기댄다** — `cv.py:159-165`. 사용자 폴드가 겹치면(`train_hi > test_lo`) 인자 없는 호출도 `entry >= test_lo` 인 TRAIN 트레이드를 지운다. 설계 규칙 2 위반 폴드이므로 결과가 바뀌는 것은 오히려 안전한 쪽이지만, docstring 의 "정확히 동일" 은 조건부다. `Fold` 생성 시 `train_hi <= test_lo` 를 검증(또는 `rolling_folds` 밖의 폴드에 경고)하는 것을 검토한다.
3. **[Info] `fold_consistency` 행에 bool `bent` 와 `status` 문자열** — `cv.py:294-295`. "판정 아님" 규약의 경계 사례. 이식 출력이라 그대로 두고, 판정 키 테스트에 허용 목록으로 기록한다(`stats/__init__.py` 리뷰 소견 2 참조).
4. **[Info] `rdist.payoff` 만 `np.float64`** — `cv.py:221-222`. 다른 필드는 `float()` 로 감싸는데 `payoff` 는 numpy 스칼라 그대로다. JSON 직렬화(`json.dumps`)는 `np.float64` 가 float 하위형이라 통과하지만 타입 일관성을 위해 `float()` 로 감싸면 좋다(값 동일).
5. **[Info] `walk_forward` 는 purge 를 적용하지 않는다** — `cv.py:210`. IS 통계(`"is"`)는 TEST 에서 실현되는 라벨을 포함할 수 있다. IS 는 과최적 진단(IS≫OOS)용이라 영향이 제한적이지만, `fold_slices` 와 달리 purge 옵션이 없다는 점을 docstring 에 적는다.

## 8. 테스트 커버리지

- `tests/stats/test_stats_cv.py` — 동결 폴드 재현(`:44`), 일반화(`:51`), no-lookahead 분할(`:61`), 슬라이스 = 마스크(`:78`), θ 를 TRAIN 에서만 학습(`:90`), `oos_fixed`(`:110`), 경계 걸친 TRAIN purge(`:125`), embargo(`:147`), 기본값 = `entry_mask`(`:165`), `fold_slices` purge·TEST 불변·인자 없음 불변(`:196,207,216`), `fold_consistency` 인자 전달(`:227`), `resolve_exit_dates` 거부(`:236`), `walk_forward` TRAIN 경계(`:247`), `rdist`(`:266`), train_short/sparse(`:273`).
- 미검증: NaT 청산일, 겹치는 사용자 폴드, `datetime64` `edates` 와 문자열 경계 비교, `frac` 범위 밖.
