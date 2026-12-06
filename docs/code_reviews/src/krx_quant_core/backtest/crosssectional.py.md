# `src/krx_quant_core/backtest/crosssectional.py` — 심층 리뷰

> 기준 커밋 c25c58d · 325줄 · `code × date` numpy 패널 위 횡단면 순위 틸트·분할 트랜치 백테스트와 일별 순위 IC

## 1. 역할과 위치

swing-it `engine/sim_crosssectional.py` 를 **수치 동일**로 옮겼다(루프·기본값 그대로, `crosssectional.py:1-11`). 원래 PEAD 전략에서 뽑은 회계 —
`t+1` 진입, ADV 하한, 회전율 비용, 대차 비용, 롱온리 초과수익 — 를 다른 횡단면 실험이 다시 유도하지 않고 쓰게 하려는 것이다. 기본값
(`start_index=130`, `adv_floor` 등)은 swing-it 연구 수치에 고정 — 바꾸면 발표 수치가 조용히 달라진다.

입력은 모두 `code × date` numpy 패널, `dates` 는 열 라벨 목록(`:7-8`). DataFrame → 패널은 `panels` 또는 `data.daily` 의 `DailyPanel`.

사용처:
- `backtest/__init__.py:13` 재수출.
- `stats/ic.py:42` — `ic_decay`·`rolling_ic` 가 `rank_ic(return_series=True)` 를 부른다(함수 안 지연 import).
- `risk/factor_model.py:12`, `data/daily.py` docstring 이 같은 패널 규약을 참조.
- 테스트 `tests/backtest/test_backtest_crosssectional.py`, `tests/stats/test_stats_ic.py`, `tests/test_vectorize_parity.py:29-34,76-86`.

## 2. 공개 API 표

| 이름 | 시그니처(키워드 기본값) | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `rank_tilt_backtest` | `(close, trade_value, signal, dates, *, horizon=40, adv_floor=5000.0, adv_window=20, cost_one_way=0.0023, min_names=30, start_index=130, fresh_days=0, long_only=False, borrow_cost_annual=0.0, top_n=0, age=None, delisting_exit=False)` | `(periods DataFrame[date, gross, turnover, net], summary dict)` | `IndexError`(패널 열 < `len(dates)`) | |
| `staggered_tranche_backtest` | `(close, trade_value, signal, dates, *, horizon=60, step=20, top_n=40, adv_floor=20000.0, adv_window=20, start_index=130, min_names=20, cap_array=None, cap_rank=None, delisting_exit=False)` | `(periods[date, gross, turnover, net, book, bench, n_universe], summary)` | `ZeroDivisionError`(`step=0`, `horizon // step`) | net == gross |
| `rank_ic` | `(close, trade_value, signal, dates, *, horizon=40, adv_floor=5000.0, adv_window=20, start_index=130, fresh_days=0, n_regimes=4, age=None, return_series=False, delisting_exit=False)` | dict `{ic_mean, ic_nw_t, n_days, frac_positive, regimes[, ic, ic_dates]}` | `ZeroDivisionError`(`n_regimes=0`), `TypeError`(라벨이 문자열 아님 + regimes) | |
| `_ffill_axis1_nb` | njit `(C f64[nC, nD]) -> f64[nC, nD]` | 행 방향 전방채움 | — | 사적 |
| `_trailing_adv` | `(V, nD, adv_window, like) -> ndarray` | 당일 제외 후행 평균 | — | 사적 |

`__all__`(`crosssectional.py:23`) 3개, `backtest` 재수출 O. `summary` 는 `stats.metrics.summarize_periods` 의 dict.

## 3. 함수·클래스별 상세

### `_ffill_axis1_nb(C)` — `crosssectional.py:26-37` (`@njit`)

행마다 마지막 비-nan 값을 들고 가며 채운다. 첫 관측 전은 nan. `pd.DataFrame(C).ffill(axis=1)` 과 같다(`tests/test_vectorize_parity.py:86`).
입력은 float64 여야 한다(호출부가 `np.asarray(C, dtype=np.float64)`, `:191`). O(nC·nD).

### `_trailing_adv(V, nD, adv_window, like)` — `crosssectional.py:40-45`

- `adv[:, j] = nanmean(V[:, j − W : j])`, `j ∈ [W, nD−1]` — **당일 제외** 직전 `W` 일 평균. `j < W` 는 nan.
- 구현: `V[:, :nD−1]` 위 `sliding_window_view(W)` 의 `i` 번째 창(`V[:, i:i+W]`)을 `adv[:, W+i]` 에 둔다(`:43-44`). 이전 루프 구현과 같은 값(`tests/test_vectorize_parity.py:29-34,76-83`).
- 엣지: `adv_window <= 0` 이거나 `nD <= W` 면 전부 nan. 창이 전부 nan 이면 `np.nanmean` 이 nan 을 내며 `RuntimeWarning("Mean of empty slice")` — 억제하지 않는다.
  `like` 는 `np.full_like(like, nan)` 의 dtype 원천이라 `close` 가 정수 배열이면 nan 을 담을 수 없다(패널은 float 이 전제). `V` 의 열 수가 `nD` 보다 크면 앞 `nD−1` 열만 본다.

### `rank_tilt_backtest(...)` — `crosssectional.py:48-140`

- 의미: `horizon` 거래일마다 리밸런스. `t` 시점 신호로 `t+1` 종가 진입(같은 종가 look-ahead 방지), `t+1+horizon` 종가 청산. ADV 는 `t` 직전 `adv_window` 일
  (당일 제외)(`:68-70`).
- 알고리즘:
  1. `age is None` 이면 전부 nan 패널(`:90-91`). `adv = _trailing_adv(...)`(`:94`).
  2. `fwd(t, h) = C[:, t+h]/C[:, t] − 1`(범위 밖이면 nan)(`:96-97`).
  3. `t = start_index` 부터 `t < nD − horizon − 1` 동안 `horizon` 씩(`:101-137`):
     1. `sig = signal[:, t]`; `fresh_days > 0` 이면 `age[:, t] <= fresh_days` 아닌 이름은 nan(`:103-105`).
     2. 적격 `ok = finite(sig) & finite(ret) & (adv_floor > 0 이면 adv[:, t] >= adv_floor)`, `ret = fwd(t+1, horizon)`(`:106-110`).
     3. 적격 수 `< min_names` 면 그 리밸런스를 건너뛴다 — `prev_w` 는 유지(`:111-113`).
     4. `pct = rank(sig[ok], pct=True)`(평균 순위/개수, `:115`).
     5. 롱온리(`:117-127`): `top_n > 0` 이면 신호 상위 `top_n` 동일가중, 아니면 `max(pct − 0.5, 0)` 정규화 틸트(합 0 이면 0). `bench = nanmean(ret[적격])`,
        `gross = Σ w·ret − bench`, `short_gross = 0`.
     6. 달러중립(`:128-131`): `w = (pct − 0.5)/Σ|pct − 0.5|`, `gross = Σ w·ret`, `short_gross = Σ|w<0|`.
     7. `turnover = Σ|w − prev_w|`(첫 기간은 북 구축 비용 = Σ|w|), `borrow = borrow_cost_annual·(horizon/252)·short_gross`(`:132-133`).
     8. `net = gross − turnover·cost_one_way − borrow`, 행 추가, `prev_w = w`(`:134-136`).
  4. `periods`, `summarize_periods(periods, horizon)`(`:139-140`).
- 엣지·특성:
  - **"달러중립"의 순노출**: pandas `pct=True` 순위는 `rank/n`(1/n…1)이라 동점이 없으면 `Σ(pct − 0.5) = 0.5` 로 항상 양수다. `Σ|pct − 0.5| ≈ n/4` 이므로
    순 롱 노출 ≈ `2/n`(n=30 이면 약 6.7%, n=300 이면 약 0.7%). 원본과 같은 수치이지만 docstring 의 "달러중립" 은 근사다(소견 3).
  - `long_only=False` 에서 `top_n` 은 무시된다.
  - `fresh_days > 0` 이고 `age is None` 이면 모든 이름이 nan(`nan <= x` False) → 전 기간 건너뜀(빈 결과). docstring(`:80-81`)의 "None → 신선도 게이트 없음"
    과 반대(소견 2).
  - `adv_floor <= 0` 이면 ADV 게이트 자체를 끈다(nan ADV 이름도 통과).
  - 건너뛴 리밸런스 다음 기간의 회전율은 두 기간 전 북 대비로 계산된다.
  - `dates[t]` 를 그대로 싣는다(라벨 타입 보존).
- 복잡도: 리밸런스당 O(nC log nC)(순위). 패널 열 수가 `len(dates)` 보다 작으면 `C[:, t+h]` `IndexError`.

### `staggered_tranche_backtest(...)` — `crosssectional.py:143-249`

- 의미: `step` 일마다 top-N 새 트랜치를 짜고, 지난 트랜치들(`t − k·step`, `k < n_tranches = max(1, horizon // step)`)을 함께 든다. 구간 수익 =
  트랜치별 북 평균 − 적격 유니버스 평균(벤치)의 평균. 회전율은 `1/n_tranches` 고정 보고, **비용을 떼지 않는다**(`net == gross`)(`:160-164`).
- 알고리즘:
  1. `adv`, `n_tranches`(`:186-187`). `delisting_exit` 면 `C_ff = _ffill_axis1_nb(C)`(`:191`).
  2. `eligible(t)` 메모(`:198-211`): `finite(signal[:, t]) & adv[:, t] >= adv_floor`(**`adv_floor` 0 이어도 nan ADV 는 탈락** — rank_tilt 와 다름). `cap_array` 와
     `cap_rank=(lo, hi)` 가 있으면 시총 내림차순 `[lo:hi]` 등수만(`:203-209`).
  3. `book(t)` 메모(`:213-223`): 적격 `< min_names` 면 None, 아니면 신호 상위 `top_n` 인덱스.
  4. `t = start_index, start_index+step, … < nD − step − 1`(`:226`):
     1. 유니버스 `uni = eligible(t)`, `< min_names` 면 건너뜀(`:227-229`).
     2. `ret = C[:, t+step]/C[:, t] − 1`(`:230`) — **`t` 종가 진입**(아래 참고).
     3. `delisting_exit` 면 `t` 에 가격이 있고 `t+step` 에 없는 이름은 `C_ff[:, t+step]`(마지막 관측가)로 청산(`:231-234`).
     4. `bench = nanmean(ret[uni])`(`:235`).
     5. `k = 0..n_tranches−1` 에 대해 `b = book(t − k·step)`, 있으면 `nanmean(ret[b])` 와 초과수익 기록(`:237-242`).
     6. 트랜치가 하나라도 있으면 행 추가(`:243-247`).
  5. `summarize_periods(periods, step)`(`:249`).
- 엣지·특성:
  - **음수 열 인덱스**: `t − k·step < 0` 이 되면 `signal[:, 음수]`·`adv[:, 음수]` 가 파이썬 음수 인덱싱으로 **패널 끝(미래) 열**을 읽는다. 조건은
    `start_index < (n_tranches − 1)·step` — 예: `horizon=60, step=20, start_index=30` 이면 첫 리밸런스(t=30)의 `k=2` 트랜치가 `t=−10`, 즉 마지막에서 10번째
    날의 신호로 짠 북을 쓴다(소견 1).
  - **진입 시점**: `book(t')` 은 `signal[:, t']` 로 짜고 수익은 `C[:, t']` 부터 센다 — 신호와 같은 종가 진입이다. `rank_tilt_backtest`·`rank_ic` 의
    `t+1` 진입 규약(`:68-69`, `:296`)과 다르다(소견 4).
  - `nanmean` 이 북 안 nan 수익(폐지·정지)을 조용히 빼 낙관 쪽으로 기운다 — `delisting_exit=False` 기본의 알려진 편향(`:171-172`). `delisting_exit=True` 는
    거래정지(나중에 재개)도 폐지처럼 마지막 가격으로 청산한다.
  - 메모 캐시는 `t` 의 순수함수라 숫자를 바꾸지 않는다(`:193-194`).
  - `step <= 0`: `horizon // step` 에서 0 이면 `ZeroDivisionError`, 음수면 `range` 가 비어 빈 결과.
  - `cap_rank` 만 주고 `cap_array` 가 None 이면 조용히 무시.
- 복잡도: 리밸런스당 O(n_tranches · top_n) + 메모된 적격·북 계산 O(nC log nC).

### `rank_ic(...)` — `crosssectional.py:252-325`

- 의미: 신호 vs 선행수익(`t+1` → `t+1+horizon`)의 일별 횡단면 순위 상관(Spearman = 순위의 Pearson), Newey-West t(HAC lag = `horizon`), 국면 분해.
- 알고리즘:
  1. `t = start_index .. nD − horizon − 2` **매일**(`:289`). 신선도·ADV 게이트(`adv_floor > 0` 일 때만)·`ret` 유한성(`:290-297`).
  2. 적격 `< 20` 이면 건너뜀(하드코딩, `:298-299`).
  3. 순위(평균 동점) 상관, 둘 다 분산이 있을 때만(`:300-304`).
  4. `newey_west_t(ic, horizon)`(`:307`) — `len(ic) < horizon + 2` 면 nan.
  5. `len(ic) >= n_regimes` 면 균등 분할(마지막 국면이 나머지 흡수), 국면마다 `newey_west_t` 와 라벨 앞 7자(`YYYY-MM`)(`:309-316`).
  6. `frac_positive`, `return_series` 면 `ic`·`ic_dates` 추가(`:317-324`).
- 엣지: `n_regimes=0` → `len(ic) // 0` `ZeroDivisionError`. 라벨이 Timestamp 면 `[:7]` 에서 `TypeError`. 국면 길이가 `horizon + 2` 미만이면 국면 t 는 nan
  (기본 `horizon=40` → 국면당 42일 이상 필요). 겹치는 선행수익이라 일별 IC 는 강하게 자기상관 — HAC 가 그걸 보정한다.
- 복잡도: 일당 O(nC log nC).

## 4. 데이터 흐름 명세

```
close C f64[nC, nD] (abs 된 종가)   trade_value V f64[nC, nD] (adv_floor 와 같은 단위)
signal f64[nC, nD]   age f64[nC, nD] | None   cap_array f64[nC, nD] | None   dates list[nD]
   └─ _trailing_adv(V) → adv[nC, nD] (당일 제외 W일 평균; j<W 는 nan)
rank_tilt_backtest: t = start, start+h, …
   sig[:,t] (+fresh gate) ∧ finite(ret t+1→t+1+h) ∧ adv[:,t] ≥ floor → pct rank → w (중립 | 롱온리 틸트 | top_n)
   → gross, turnover(Σ|Δw|), borrow → net → periods → summarize_periods(h)
staggered_tranche_backtest: t = start, start+step, …
   eligible(t) (+cap tier) → book(t − k·step), k < horizon//step → ret t→t+step (+delisting C_ff) → 트랜치 초과수익 평균
   → periods(book, bench, n_universe) → summarize_periods(step)
rank_ic: 매일 t → Spearman(sig, ret t+1→t+1+h) → ic[] → NW t(lag=h), 국면별 → dict
하류: stats.ic.ic_decay/rolling_ic (return_series), 소비 레포 연구 보고서
```

## 5. 상태·동시성·I/O

- 모듈 전역 없음. `staggered_tranche_backtest` 의 메모 dict 는 호출 지역 변수.
- numba: `_ffill_axis1_nb` 는 최상위 `_jit.njit`(`cache=True`). 첫 `delisting_exit=True` 호출 때 컴파일·캐시 로드.
- `np.nanmean` 의 빈 창·빈 북 `RuntimeWarning` 이 억제되지 않는다.

## 6. 불변 조건과 계약

- swing-it 원본과 수치 동일(루프·기본값·순위 방식). `_trailing_adv`·`_ffill_axis1_nb` 는 이전 구현과 정확 대조(`test_vectorize_parity`).
- `rank_ic` 의 기본 반환 키·값은 `return_series` 추가 전과 같다(`:272-273`).
- 비용·대차는 `rank_tilt_backtest` 만. `staggered` 는 비용 없음(`net == gross`).

## 7. 리뷰 소견

1. [High] `staggered_tranche_backtest` 의 음수 열 인덱스 → 미래 신호 사용 — `crosssectional.py:226,237-238,202,221`. `start_index < (horizon // step − 1)·step`
   이면 `book(t − k·step)` 이 음수 `t` 로 `signal[:, t]`·`adv[:, t]`·`capm[:, t]` 를 읽어 **패널 끝의 미래 날짜** 신호로 북을 짠다. 예외도 경고도 없다.
   트리거 예: `horizon=60, step=20, start_index=30`(테스트는 `start_index=40` 으로 경계에 딱 걸려 통과), 또는 `horizon=200, step=20` 에 기본 `start_index=130`.
   기본값에서는 발생하지 않지만, 연구자가 `start_index`·`horizon` 을 바꾸면 조용히 look-ahead 가 섞인 수치가 나온다. 제안: `book()` 에서 `t < 0` 이면
   None(그 트랜치 없음) — 기본값·기존 테스트 입력에서는 음수 `t` 가 생기지 않으므로 출력 불변. 최소한 `start_index < (n_tranches − 1)·step` 이면 `ValueError`.
2. [Low] `fresh_days > 0` + `age=None` 이 전체 탈락 — `crosssectional.py:90-91,104-105` (같은 패턴 `:282-283,291-292`). docstring(`:80-81`)은 "None → 전부
   NaN(신선도 게이트 없음)" 이라 하지만, `fresh_days > 0` 이면 게이트가 nan 을 모두 탈락시켜 빈 결과(`summary["n"] == 0`)가 된다. 사용자는 "게이트 없이
   돌았다"고 오해할 수 있다. 제안: `fresh_days > 0 and age is None` 이면 `ValueError` — 지금은 빈 결과인 입력이라 의미 있는 출력이 바뀌지 않는다.
3. [Info] "달러중립" 북의 순 롱 노출 `≈ 2/n` — `crosssectional.py:129`. `pct=True` 순위가 `(0, 1]` 구간이라 `pct − 0.5` 의 합이 0.5 다. 적격 30종목이면
   약 6.7% 순 롱(시장 베타 노출)이 `gross` 에 섞인다. 수치 동일성 계약상 고칠 수 없으니 docstring 에 근사임을 명시하고, 정확한 중립이 필요하면
   `(rank − 0.5)/n` 처럼 중심을 맞춘 새 옵션을 제안.
4. [Low] 진입 규약 불일치 — `crosssectional.py:221,230` vs `:68-69,107`. `staggered` 는 신호일 `t` 종가에 진입(같은 종가 look-ahead), `rank_tilt`·`rank_ic` 는
   `t+1`. 신호가 `t` 종가 정보를 쓰면 `staggered` 수치는 실행 불가능한 체결을 포함한다. 원본 보존이 계약이라 기본은 두고, docstring 에 명시 + `entry_lag=0`
   (기본)·`1` 옵션 추가를 제안.
5. [Info] ADV 게이트 비대칭 — `crosssectional.py:109-110` vs `:202`. `rank_tilt`·`rank_ic` 는 `adv_floor <= 0` 이면 게이트를 끄지만 `staggered` 는 항상
   `adv >= adv_floor` 를 적용해, `adv_floor=0` 이어도 ADV 이력이 없는(nan) 이름·첫 `adv_window` 일을 제외한다.
6. [Info] `rank_ic` 의 적격 하한 20 하드코딩 — `crosssectional.py:298`. 다른 두 함수는 `min_names` 인자. docstring(`:269`)에 적혀 있다.

## 8. 테스트 커버리지

- `tests/backtest/test_backtest_crosssectional.py`
  - `rank_tilt`: `:38` 예측 신호면 net>0, `:48` summary 스키마, `:56` 비용, `:64` 열, `:73` 롱온리 대차 0, `:84` 대차비용, `:93` top_n, `:103-125` 신선도 게이트·
    `age=None`(`fresh_days=0` 만), `:127` ADV 하한, `:136` `min_names`.
  - `staggered`: `:144` 회전율 1/3(`start_index=40` — 음수 인덱스 경계 바로 위), `:155` 시총 등수, `:182` 폐지 청산.
  - `rank_ic`: `:164` 양의 IC·국면 4개, `:174` 얇은 유니버스 → 빈 결과.
- `tests/stats/test_stats_ic.py:36-49` — `stats.ic` 가 `rank_ic` 와 같은 값을 내는지(재사용 동일성; `return_series` 경로를 `stats.ic` 가 소비).
- `tests/test_vectorize_parity.py:76-86` — `_trailing_adv`·`_ffill_axis1_nb` 이전 구현 대조.
- 미검증: 음수 트랜치 인덱스, `fresh_days>0 & age=None`, 달러중립 순노출, `step<=0`, `n_regimes=0`, Timestamp 라벨.
